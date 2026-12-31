"""Running the jobs: one run of one job, and the loop that starts them.

A run is ``splent feature:<name> <command>`` in a process of its own,
with the environment of the one that starts it (the app's user, the
deployment's settings). Its output goes to the log, line by line, under
the job's id. A run that outlives its timeout is stopped, its whole
process group with it. A run that ends with another exit code than 0, or
is stopped, is reported with ``report_degraded``, which observability
turns into an alert where the product has it.

The loop leads or waits: every ``tick`` seconds it asks the store to lead,
and the one that leads starts each job whose minute came since its last
look, unless that job is still running. A leader that goes away stops
renewing, and another process takes over within the store's ttl.
"""

from __future__ import annotations

import collections
import logging
import os
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta

from splent_framework.schedule.clock import UTC, as_utc, is_due

logger = logging.getLogger(__name__)

#: Lines of a run's output kept with its outcome.
TAIL = 40

#: Seconds a stopped run gets between SIGTERM and SIGKILL.
GRACE = 10

#: The minutes a leader looks back on, at most, after a pause.
LOOK_BACK = 10


def splent_command() -> list[str]:
    """How to call the CLI from the process that runs the app."""
    found = shutil.which("splent")
    return [found] if found else [sys.executable, "-m", "splent_cli"]


def minute_key(when: datetime) -> str:
    """The key of a real minute: in UTC, so the hour a clock repeats when
    daylight saving ends has keys of its own."""
    if when.tzinfo is not None:
        when = when.astimezone(UTC)
    return when.strftime("%Y-%m-%dT%H:%M")


def run_job(
    job,
    store,
    *,
    minute: datetime | None = None,
    echo=None,
    report=None,
    manual=False,
    environ=None,
):
    """Run ``job`` once, now, unless it is running already or already ran
    for ``minute``. Returns its outcome, or None when it did not start.

    ``echo(line)`` gets every line of its output too; ``report(job,
    outcome)`` is called when it did not end well. A ``manual`` run (asked
    for by someone) is not one of the job's minutes: only a run going on
    holds it back.
    """
    minute = (minute or datetime.now(UTC)).replace(second=0, microsecond=0)
    key = f"manual-{time.time()}" if manual else minute_key(minute)
    claim = store.claim(job.id, key, job.timeout + GRACE + 60)
    if claim is None:
        logger.info("[schedule] %s is running already, or ran for %s.", job.id, key)
        return None
    command = splent_command() + job.argv()
    env = dict(os.environ, SPLENT_SCHEDULED_JOB=job.id, **(environ or {}))
    started = time.time()
    tail: collections.deque = collections.deque(maxlen=TAIL)
    logger.info("[schedule] %s starts: splent %s", job.id, " ".join(job.argv()))
    try:
        process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
            pass_fds=claim.fds,
            env=env,
            text=True,
            errors="replace",
        )
    except OSError as exc:
        store.release(claim)
        outcome = _outcome("failed", None, started, [f"could not start: {exc}"])
        store.record(job.id, outcome)
        if report:
            report(job, outcome)
        return outcome

    reader = threading.Thread(
        target=_read, args=(process, job.id, tail, echo), daemon=True
    )
    reader.start()
    try:
        code = process.wait(timeout=job.timeout)
        status = "ok" if code == 0 else "failed"
    except subprocess.TimeoutExpired:
        _stop(process)
        code, status = None, "timeout"
    finally:
        store.release(claim)
    reader.join(timeout=5)
    outcome = _outcome(status, code, started, list(tail))
    store.record(job.id, outcome)
    logger.log(
        logging.INFO if status == "ok" else logging.WARNING,
        "[schedule] %s ended: %s%s in %.0f s",
        job.id,
        status,
        "" if code is None else f" ({code})",
        outcome["seconds"],
    )
    if status != "ok" and report:
        report(job, outcome)
    return outcome


def _read(process, job_id, tail, echo):
    for line in process.stdout:
        line = line.rstrip("\n")
        tail.append(line)
        logger.info("[schedule] %s | %s", job_id, line)
        if echo:
            echo(line)


def _stop(process) -> None:
    for sig, wait in ((signal.SIGTERM, GRACE), (signal.SIGKILL, 5)):
        try:
            os.killpg(process.pid, sig)
        except (ProcessLookupError, PermissionError):
            return
        try:
            process.wait(timeout=wait)
            return
        except subprocess.TimeoutExpired:
            continue


def _outcome(status, code, started, tail) -> dict:
    return {
        "status": status,
        "exit": code,
        "started": started,
        "seconds": round(time.time() - started, 1),
        "tail": tail,
    }


class Scheduler:
    """The loop of one process. ``start`` runs it in a daemon thread."""

    def __init__(
        self,
        schedule,
        store,
        *,
        report=None,
        tick=30.0,
        ttl=90.0,
        clock=None,
        zone=UTC,
        environ=None,
    ):
        self.schedule = schedule
        self.store = store
        self.report = report
        self.tick_seconds = tick
        self.ttl = ttl
        # Real minutes are counted in UTC; ``zone`` is the clock the cron
        # expressions are read on (clock.py). A naive time from ``clock``
        # is a time on ``zone``.
        self.clock = clock or (lambda: datetime.now(UTC))
        self.zone = zone
        #: What its jobs find in their environment besides this process's.
        self.environ = environ
        self.identity = f"{socket.gethostname()}:{os.getpid()}"
        self._last: datetime | None = None
        self._running: set[str] = set()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._stopped = threading.Event()

    def start(self) -> None:
        self._thread = threading.Thread(
            target=self.run_forever, name="splent-scheduler", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stopped.set()

    def run_forever(self) -> None:
        logger.info(
            "[schedule] %d job(s); %s waits to lead.",
            len(self.schedule.jobs),
            self.identity,
        )
        while not self._stopped.is_set():
            try:
                self.tick()
            except Exception:  # noqa: BLE001 - the loop outlives any one look
                logger.exception("[schedule] The scheduler's look failed.")
            self._stopped.wait(self.tick_seconds)

    def tick(self) -> list:
        """One look. Returns the jobs it started."""
        if not self.store.lead(self.identity, self.ttl):
            self._last = None
            return []
        now = as_utc(self.clock(), self.zone).replace(second=0, microsecond=0)
        if self._last is None or self._last >= now:
            # Leading anew (or the clock went back): only this minute.
            self._last = now - timedelta(minutes=1)
        first = max(
            self._last + timedelta(minutes=1), now - timedelta(minutes=LOOK_BACK - 1)
        )
        minutes = []
        current = first
        while current <= now:
            minutes.append(current)
            current += timedelta(minutes=1)
        self._last = now
        started = []
        for job in self.schedule.jobs:
            due = [m for m in minutes if is_due(job.cron, m, self.zone)]
            if not due:
                continue
            with self._lock:
                if job.id in self._running:
                    logger.info(
                        "[schedule] %s is still running; this run is skipped.", job.id
                    )
                    continue
                self._running.add(job.id)
            thread = threading.Thread(
                target=self._run,
                args=(job, due[-1]),
                name=f"splent-job-{job.id}",
                daemon=True,
            )
            thread.start()
            started.append(job)
        return started

    def _run(self, job, minute) -> None:
        try:
            run_job(
                job,
                self.store,
                minute=minute,
                report=self.report,
                environ=self.environ,
            )
        except Exception:  # noqa: BLE001 - one job never stops the loop
            logger.exception("[schedule] %s could not run.", job.id)
        finally:
            with self._lock:
                self._running.discard(job.id)

    def wait_for_runs(self, timeout: float = 30.0) -> None:
        """For tests: until no run of this scheduler is going on."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            with self._lock:
                if not self._running:
                    return
            time.sleep(0.05)
