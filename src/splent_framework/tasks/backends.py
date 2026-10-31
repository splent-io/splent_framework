"""Where a task runs: in the caller, in a thread of the web process, or in
an RQ worker.

All three take a run that is ready to go, record what happens to it and
answer for it later. A run with a key is merged into the run of the same
task and key that has not started yet, if there is one, and the caller
gets that one back.
"""

import logging
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timezone

from splent_framework.tasks import runs
from splent_framework.tasks.registry import TaskSpec

logger = logging.getLogger(__name__)

#: The function every RQ job runs. A string, so the web process never
#: imports the worker.
PERFORM = "splent_framework.tasks.worker.perform"


class LocalBackend:
    """What the sync and thread modes share: runs kept in the process."""

    mode = ""

    def __init__(self, app, store: runs.RunStore):
        self.app = app
        self.store = store

    def dispatch(self, spec: TaskSpec, run: runs.TaskRun) -> runs.TaskRun:
        queued = replace(run, status=runs.QUEUED)
        existing = self.store.claim_key(queued)
        if existing is not None:
            if self.store.get(run.id) is not None:
                self.store.alias(run.id, existing.id)
            return existing
        self.store.add(queued)
        self._start(spec, queued.id)
        return self.store.get(queued.id)

    def get(self, run_id: str) -> runs.TaskRun | None:
        return self.store.get(run_id)

    def wait(self, timeout: float | None = None) -> bool:
        return True

    def ping(self) -> bool:
        return True

    def _start(self, spec, run_id):
        raise NotImplementedError

    def _attempt(self, spec: TaskSpec, run_id: str) -> bool:
        """One attempt, in an app context of its own. True when it is over,
        False when another attempt should follow."""
        run = self.store.get(run_id)
        attempt = run.attempts + 1
        self.store.update(
            run_id,
            status=runs.RUNNING,
            attempts=attempt,
            started_at=runs.now(),
            finished_at=None,
        )
        stop_watching = self._watch(spec, run_id, attempt, run.timeout)
        try:
            return self._perform(spec, run, run_id, attempt)
        finally:
            stop_watching()

    def _perform(self, spec: TaskSpec, run: runs.TaskRun, run_id: str, attempt):
        """Run the task once and record how it went. As _attempt."""
        try:
            # Its own context, hence its own database session: a task never
            # sees, or commits, what the code that enqueued it left pending.
            with self.app.app_context():
                with runs.reporting(
                    lambda done, total, note: self.store.update(
                        run_id,
                        progress_done=done,
                        progress_total=total,
                        progress_note=note,
                    )
                ):
                    spec.func(**run.kwargs)
        except Exception as exc:
            ended = runs.now()
            if attempt < run.max_attempts:
                logger.warning(
                    "Task %s (%s) failed on attempt %s of %s, retrying in %ss.",
                    spec.name,
                    run_id,
                    attempt,
                    run.max_attempts,
                    self._delay(spec, attempt + 1),
                    exc_info=True,
                )
                self.store.update(
                    run_id,
                    status=runs.QUEUED,
                    finished_at=ended,
                    error=runs.describe(exc),
                )
                return False
            logger.exception(
                "Task %s (%s) failed after %s attempt(s).", spec.name, run_id, attempt
            )
            self.store.update(
                run_id,
                status=runs.FAILED,
                finished_at=ended,
                error=runs.describe(exc),
            )
            return True
        done = self.store.update(
            run_id, status=runs.SUCCEEDED, finished_at=runs.now(), error=None
        )
        if done.overdue:
            logger.warning(
                "Task %s (%s) took longer than its timeout of %ss. Only an RQ "
                "worker can stop a task, so here it ran to the end.",
                spec.name,
                run_id,
                done.timeout,
            )
        return True

    def _delay(self, spec: TaskSpec, attempt: int) -> int:
        return spec.delay(attempt)

    def _watch(self, spec: TaskSpec, run_id: str, attempt: int, timeout: int):
        """Start watching an attempt; returns what stops watching it."""
        return _nothing


def _nothing():
    pass


class SyncBackend(LocalBackend):
    """Runs the task in the caller, retries included, without waiting
    between attempts. For tests: when enqueue returns, the work is done."""

    mode = "sync"

    def _start(self, spec, run_id):
        while not self._attempt(spec, run_id):
            pass

    def _delay(self, spec, attempt):
        return 0


class ThreadBackend(LocalBackend):
    """A pool of TASKS_THREAD_WORKERS threads in the web process.

    The pool bounds how many tasks run at once: a ZIP of a hundred models
    used to start two hundred threads. What waits for a thread waits in
    memory and is lost if the process stops, so this is for development
    and for a product without a worker. A retry waits in a timer and goes
    back to the pool. The pool is made on first use in each process, so a
    server that forks its workers gives each one its own.

    A thread cannot be stopped, so a task that hangs holds its thread for
    good and what comes after it waits behind. Nothing here can end it; a
    watchdog logs it at its timeout, and again every minute or timeout,
    whichever is longer, with how many runs are waiting for a thread.
    """

    #: Seconds between two warnings about the same attempt, at the least.
    REPEAT = 60

    mode = "thread"

    def __init__(self, app, store, workers: int):
        super().__init__(app, store)
        self.workers = workers
        self._pool = None
        self._pid = None
        self._lock = threading.Lock()
        self._idle = threading.Condition(self._lock)
        self._in_flight = 0

    def _executor(self) -> ThreadPoolExecutor:
        with self._lock:
            if self._pool is None or self._pid != os.getpid():
                self._pool = ThreadPoolExecutor(
                    max_workers=self.workers, thread_name_prefix="splent-task"
                )
                self._pid = os.getpid()
                self._in_flight = 0
            return self._pool

    def _start(self, spec, run_id):
        # The pool first: in a new process it starts the count again.
        self._executor()
        with self._lock:
            self._in_flight += 1
        self._submit(spec, run_id)

    def _submit(self, spec, run_id):
        try:
            self._executor().submit(self._run, spec, run_id)
        except RuntimeError:
            # The interpreter is shutting the pool down.
            self.store.update(
                run_id,
                status=runs.FAILED,
                finished_at=runs.now(),
                error="RuntimeError: the process stopped before the task ran",
            )
            self._finished()

    def _run(self, spec, run_id):
        try:
            over = self._attempt(spec, run_id)
        except BaseException:
            self._finished()
            raise
        if over:
            self._finished()
            return
        attempt = self.store.get(run_id).attempts + 1
        timer = threading.Timer(spec.delay(attempt), self._submit, args=(spec, run_id))
        timer.daemon = True
        timer.start()

    def _watch(self, spec, run_id, attempt, timeout):
        if not timeout:
            return _nothing
        state = {"timer": None, "stopped": False}
        lock = threading.Lock()

        def schedule(delay):
            timer = threading.Timer(delay, overdue)
            timer.daemon = True
            with lock:
                if state["stopped"]:
                    return
                state["timer"] = timer
            timer.start()

        def overdue():
            run = self.store.get(run_id)
            if run is None or run.status != runs.RUNNING or run.attempts != attempt:
                return
            logger.warning(
                "Task %s (%s) has run past its timeout of %ss and still holds "
                "one of the %s task threads, with %s run(s) waiting for one. "
                "A thread cannot be stopped: only an RQ worker (TASKS_MODE=rq) "
                "ends a task at its timeout.",
                spec.name,
                run_id,
                timeout,
                self.workers,
                self.store.count(runs.QUEUED),
            )
            schedule(max(timeout, self.REPEAT))

        def stop():
            with lock:
                state["stopped"] = True
                timer = state["timer"]
            if timer is not None:
                timer.cancel()

        schedule(timeout)
        return stop

    def _finished(self):
        with self._lock:
            self._in_flight = max(self._in_flight - 1, 0)
            if not self._in_flight:
                self._idle.notify_all()

    def wait(self, timeout: float | None = None) -> bool:
        """Block until every task started here is over. False on timeout."""
        with self._lock:
            return self._idle.wait_for(lambda: not self._in_flight, timeout)


class RQBackend:
    """Jobs in a Redis queue, run by ``python -m splent_framework.tasks.worker``.

    The worker kills an attempt that outlives its timeout, retries with
    the task's backoff (its scheduler moves a waiting retry back to the
    queue) and survives a restart of the web. The job is the run's record:
    its id is the run's id.
    """

    mode = "rq"

    def __init__(self, app, store: runs.RunStore, url: str, queue: str, ttl: int):
        try:
            import rq  # noqa: F401
            from redis import Redis
        except ImportError as exc:
            raise RuntimeError(
                "TASKS_MODE is rq, but rq is not installed. Install "
                "splent_framework[rq] in the product's image."
            ) from exc
        self.app = app
        self.store = store
        self.url = url
        self.queue_name = queue
        self.ttl = ttl
        # Short timeouts on the web side: a request that enqueues must not
        # hang on a Redis that went away. The worker opens its own
        # connection, because its blocking reads wait far longer than this.
        self.connection = Redis.from_url(
            url, socket_connect_timeout=2, socket_timeout=5
        )

    @property
    def queue(self):
        from rq import Queue

        return Queue(self.queue_name, connection=self.connection)

    def key_name(self, task: str, key: str) -> str:
        return f"splent:tasks:{self.queue_name}:key:{task}:{key}"

    def dispatch(self, spec: TaskSpec, run: runs.TaskRun) -> runs.TaskRun:
        from rq import Retry

        if run.key is not None:
            name = self.key_name(run.task, run.key)
            if not self.connection.set(name, run.id, nx=True, ex=self.ttl):
                existing = self._waiting(name)
                if existing is not None:
                    if self.store.get(run.id) is not None:
                        self.store.alias(run.id, existing.id)
                    return existing
                # The run that held the key has started or is gone.
                self.connection.set(name, run.id, ex=self.ttl)
        self.queue.enqueue_call(
            func=PERFORM,
            kwargs={"task": run.task, "kwargs": run.kwargs, "key": run.key},
            timeout=run.timeout,
            job_id=run.id,
            retry=(
                Retry(max=spec.retries, interval=spec.delays())
                if spec.retries
                else None
            ),
            result_ttl=self.ttl,
            failure_ttl=self.ttl,
            description=run.task,
            meta={"attempts": 0, "max_attempts": run.max_attempts},
        )
        # The job is the record from now on.
        self.store.remove(run.id)
        return self.get(run.id) or replace(run, status=runs.QUEUED)

    def _waiting(self, name: str) -> runs.TaskRun | None:
        held = self.connection.get(name)
        if held is None:
            return None
        run = self.get(held.decode() if isinstance(held, bytes) else held)
        return run if run is not None and run.status == runs.QUEUED else None

    def release_key(self, task: str, key: str | None, run_id: str) -> None:
        """Let the next enqueue with this key make a new run: this one has
        started. Only if the key is still this run's."""
        from redis.exceptions import WatchError

        if key is None:
            return
        name = self.key_name(task, key)
        with self.connection.pipeline() as pipe:
            try:
                pipe.watch(name)
                held = pipe.get(name)
                held = held.decode() if isinstance(held, bytes) else held
                if held != run_id:
                    pipe.unwatch()
                    return
                pipe.multi()
                pipe.delete(name)
                pipe.execute()
            except WatchError:
                pass

    def get(self, run_id: str) -> runs.TaskRun | None:
        from rq.exceptions import NoSuchJobError
        from rq.job import Job

        try:
            job = Job.fetch(run_id, connection=self.connection)
        except NoSuchJobError:
            return None
        return run_from_job(job)

    def wait(self, timeout: float | None = None) -> bool:
        return True

    def ping(self) -> bool:
        return bool(self.connection.ping())


_JOB_STATUS = {
    "queued": runs.QUEUED,
    "scheduled": runs.QUEUED,
    "deferred": runs.QUEUED,
    "started": runs.RUNNING,
    "finished": runs.SUCCEEDED,
    "failed": runs.FAILED,
    "stopped": runs.FAILED,
    "canceled": runs.FAILED,
}


def _aware(moment):
    if moment is not None and moment.tzinfo is None:
        return moment.replace(tzinfo=timezone.utc)
    return moment


def run_from_job(job) -> runs.TaskRun:
    meta = job.meta or {}
    status = job.get_status(refresh=False)
    status = getattr(status, "value", status)
    mapped = _JOB_STATUS.get(status, runs.QUEUED)
    if mapped == runs.FAILED and meta.get("timed_out"):
        mapped = runs.TIMED_OUT
    if status == "scheduled" and meta.get("attempts"):
        # Waiting for its next attempt.
        mapped = runs.QUEUED
    kwargs = job.kwargs or {}
    error = meta.get("error")
    if mapped == runs.FAILED and not error and status in ("stopped", "canceled"):
        error = f"the job was {status}"
    return runs.TaskRun(
        id=job.id,
        task=kwargs.get("task", job.description or ""),
        kwargs=kwargs.get("kwargs", {}),
        key=kwargs.get("key"),
        status=mapped,
        timeout=job.timeout,
        max_attempts=meta.get("max_attempts", 1),
        attempts=meta.get("attempts", 0),
        enqueued_at=_aware(job.enqueued_at or job.created_at),
        started_at=_aware(job.started_at),
        finished_at=_aware(job.ended_at),
        error=error if mapped != runs.SUCCEEDED else None,
        progress_done=(meta.get("progress") or [None, None, None])[0],
        progress_total=(meta.get("progress") or [None, None, None])[1],
        progress_note=(meta.get("progress") or [None, None, None])[2],
    )
