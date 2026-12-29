"""What happened to each task that was enqueued.

A run is one enqueue of one task, followed through its attempts. In the
sync and thread modes the runs live in the process, the last
:data:`KEEP_RUNS` of them; in rq mode the job in Redis is the record and
lives for TASKS_RUN_TTL seconds after it ends.
"""

import contextvars
import threading
import time
import uuid
from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone

WAITING = "waiting"  # for the transaction that enqueued it to commit
QUEUED = "queued"  # also between two attempts
RUNNING = "running"
SUCCEEDED = "succeeded"
FAILED = "failed"
TIMED_OUT = "timed_out"
DROPPED = "dropped"  # the transaction was rolled back

ENDED = frozenset({SUCCEEDED, FAILED, TIMED_OUT, DROPPED})

KEEP_RUNS = 500
_MAX_ERROR = 500


def now() -> datetime:
    return datetime.now(timezone.utc)


def new_id() -> str:
    return uuid.uuid4().hex


def describe(exc: BaseException) -> str:
    """The exception's type and message, without the traceback, which goes
    to the log."""
    text = f"{type(exc).__name__}: {exc}".strip()
    return text if len(text) <= _MAX_ERROR else text[: _MAX_ERROR - 1] + "…"


@dataclass
class TaskRun:
    id: str
    task: str
    kwargs: dict
    key: str | None
    status: str
    timeout: int
    max_attempts: int = 1
    attempts: int = 0
    enqueued_at: datetime = field(default_factory=now)
    started_at: datetime | None = None
    finished_at: datetime | None = None
    error: str | None = None
    #: How far the task says it is (report_progress): how much is done, of
    #: how much, and a word about what it is doing. None until it says.
    progress_done: int | None = None
    progress_total: int | None = None
    progress_note: str | None = None

    @property
    def progress(self) -> float | None:
        """The share done, from 0 to 1, when the task said a total."""
        if self.progress_done is None or not self.progress_total:
            return None
        return min(1.0, self.progress_done / self.progress_total)

    @property
    def ended(self) -> bool:
        return self.status in ENDED

    @property
    def overdue(self) -> bool:
        """Whether the last attempt took, or is taking, longer than its
        timeout. In thread mode a thread cannot be stopped, so this is how
        a slow task shows."""
        if self.started_at is None or not self.timeout:
            return False
        end = self.finished_at if self.status != RUNNING else now()
        return (end - self.started_at).total_seconds() > self.timeout

    def as_dict(self) -> dict:
        data = {
            name: getattr(self, name)
            for name in self.__dataclass_fields__
            if name != "kwargs"
        }
        for name in ("enqueued_at", "started_at", "finished_at"):
            if data[name] is not None:
                data[name] = data[name].isoformat()
        data["overdue"] = self.overdue
        data["progress"] = self.progress
        return data


class RunStore:
    """The runs of one app in this process, newest last, bounded."""

    def __init__(self, keep: int = KEEP_RUNS):
        self._keep = keep
        self._runs: OrderedDict[str, TaskRun] = OrderedDict()
        self._aliases: dict[str, str] = {}
        # (task, key) -> id of the run that has not started yet.
        self._waiting_keys: dict[tuple[str, str], str] = {}
        self._lock = threading.RLock()

    def add(self, run: TaskRun) -> TaskRun:
        with self._lock:
            self._runs[run.id] = run
            self._runs.move_to_end(run.id)
            while len(self._runs) > self._keep:
                # The oldest that has ended. A run still waiting or queued
                # is what its thread reads its arguments from, so a backlog
                # longer than the bound stays until it is worked off.
                old_id = next((i for i, r in self._runs.items() if r.ended), None)
                if old_id is None:
                    break
                self._runs.pop(old_id)
                self._aliases = {a: t for a, t in self._aliases.items() if t != old_id}
            return replace(run)

    def get(self, run_id: str) -> TaskRun | None:
        with self._lock:
            run = self._runs.get(self._aliases.get(run_id, run_id))
            return replace(run) if run is not None else None

    def count(self, status: str) -> int:
        """How many of the runs kept here are in ``status``."""
        with self._lock:
            return sum(1 for run in self._runs.values() if run.status == status)

    def target(self, run_id: str) -> str:
        """The id that answers for ``run_id``: its own, or the run it was
        merged into."""
        with self._lock:
            return self._aliases.get(run_id, run_id)

    def update(self, run_id: str, **fields) -> TaskRun | None:
        with self._lock:
            run = self._runs.get(run_id)
            if run is None:
                return None
            for name, value in fields.items():
                setattr(run, name, value)
            if run.status not in (WAITING, QUEUED) or run.attempts:
                self._forget_key(run)
            return replace(run)

    def remove(self, run_id: str) -> None:
        with self._lock:
            run = self._runs.pop(run_id, None)
            if run is not None:
                self._forget_key(run)

    def alias(self, run_id: str, target_id: str) -> None:
        """Answer for ``run_id`` with the run ``target_id``."""
        with self._lock:
            self._runs.pop(run_id, None)
            self._aliases[run_id] = target_id

    def claim_key(self, run: TaskRun) -> TaskRun | None:
        """The run of the same task and key that has not started yet, or
        None after making ``run`` that run."""
        if run.key is None:
            return None
        with self._lock:
            waiting = self._waiting_keys.get((run.task, run.key))
            if waiting is not None and waiting in self._runs:
                return replace(self._runs[waiting])
            self._waiting_keys[(run.task, run.key)] = run.id
            return None

    def _forget_key(self, run: TaskRun) -> None:
        if run.key is not None and self._waiting_keys.get((run.task, run.key)) == (
            run.id
        ):
            del self._waiting_keys[(run.task, run.key)]


# ── How far a task is ────────────────────────────────────────────────────

_reporter = contextvars.ContextVar("splent_task_progress", default=None)


def report_progress(done, total=None, note: str | None = None) -> None:
    """Say, from inside a task, how far it is: ``done`` of ``total`` (the
    files of a dataset ingested so far, say), with a short ``note``. Whoever
    follows the run reads it from get_run (progress_done, progress_total,
    progress_note, progress). Outside a task it does nothing, so the same
    code runs as a task and in a request."""
    reporter = _reporter.get()
    if reporter is None:
        return
    reporter(
        int(done),
        None if total is None else int(total),
        None if note is None else str(note)[:200],
    )


@contextmanager
def reporting(reporter, every: float = 0.0):
    """Let report_progress reach ``reporter(done, total, note)`` while the
    block runs, at most once each ``every`` seconds, and always the last
    word when the block ends."""
    last = {"at": None, "pending": None}

    def throttled(done, total, note):
        now = time.monotonic()
        # The clock starts at 0 with the machine, so 0 is no "long ago".
        soon = last["at"] is not None and now - last["at"] < every
        if soon and (total is None or done < total):
            last["pending"] = (done, total, note)
            return
        last["at"], last["pending"] = now, None
        reporter(done, total, note)

    token = _reporter.set(throttled)
    try:
        yield
    finally:
        _reporter.reset(token)
        if last["pending"] is not None:
            reporter(*last["pending"])
