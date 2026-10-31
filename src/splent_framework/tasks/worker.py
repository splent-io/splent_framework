"""The worker of the rq mode.

::

    python -m splent_framework.tasks.worker           # drain the queue
    python -m splent_framework.tasks.worker --burst   # until it is empty
    python -m splent_framework.tasks.worker --check   # exit 0 while the
                                                      # worker here beats

It builds the product's app once, from ``create_app`` of the package
SPLENT_APP names, in the profile SPLENT_ENV names, with every feature
loaded. Then it runs RQ's worker with its scheduler, which moves a retry
back to the queue when its wait is over. RQ forks a process for each job:
the job inherits the app, opens database connections of its own, and is
killed when it outlives its timeout.

``--check`` is for the container's healthcheck, which runs it every few
seconds, so it builds no app and opens no connection. At each heartbeat,
when RQ tells Redis how long to wait for the next one, the worker also
writes that moment to a file (``TASKS_WORKER_HEARTBEAT_FILE``, by default
``splent-tasks-worker.heartbeat`` in the temporary directory), and the
check exits 0 while it has not passed: the same answer RQ gives, since it
forgets a worker whose heartbeat is late.
"""

import argparse
import importlib
import logging
import os
import sys
import tempfile
import time

from flask import current_app, has_app_context

from splent_framework.tasks import runs
from splent_framework.tasks.backends import RQBackend
from splent_framework.tasks.dispatch import state_of
from splent_framework.tasks.registry import resolve

logger = logging.getLogger(__name__)

# The app the worker built, which every job it forks inherits.
_app = None
_parent_pid = None


def build_app():
    """The product's app, as the web builds it."""
    name = os.getenv("SPLENT_APP")
    if not name:
        raise RuntimeError(
            "SPLENT_APP is not set, so the worker does not know which product to run."
        )
    return importlib.import_module(name).create_app()


def _job_app():
    if _app is not None:
        return _app
    if has_app_context():
        return current_app._get_current_object()
    return build_app()


def _fresh_connections(app) -> None:
    # A forked job must not use the connections its parent opened: two
    # processes on one socket mix up their answers. dispose(close=False)
    # forgets them without closing the parent's.
    if "sqlalchemy" not in app.extensions:
        return
    from splent_framework.db import db

    for engine in db.engines.values():
        engine.dispose(close=False)


def _record(job, exc, timed_out=False) -> None:
    if job is None:
        return
    job.meta["error"] = runs.describe(exc)
    if timed_out:
        job.meta["timed_out"] = True
    job.save_meta()


def perform(task, kwargs, key=None):
    """What every job runs: the task, in an app context, with each attempt
    counted in the job's meta. The task's return value is not kept."""
    from rq import get_current_job
    from rq.timeouts import JobTimeoutException

    app = _job_app()
    job = get_current_job()
    with app.app_context():
        if _parent_pid is not None and os.getpid() != _parent_pid:
            _fresh_connections(app)
        backend = state_of(app).backend
        if job is not None:
            if isinstance(backend, RQBackend):
                backend.release_key(task, key, job.id)
            job.meta["attempts"] = job.meta.get("attempts", 0) + 1
            job.meta.pop("error", None)
            job.meta.pop("timed_out", None)
            job.save_meta()
        run_id = job.id if job is not None else "-"
        spec = resolve(task)

        def keep(done, total, note):
            if job is not None:
                job.meta["progress"] = [done, total, note]
                job.save_meta()

        try:
            # Into the job's meta at most twice a second: a task that says
            # where it is after every file must not write Redis that often.
            with runs.reporting(keep, every=0.5):
                spec.func(**kwargs)
        except JobTimeoutException as exc:
            _record(job, exc, timed_out=True)
            logger.error(
                "Task %s (%s) outlived its timeout of %ss and was stopped.",
                task,
                run_id,
                job.timeout if job is not None else "?",
            )
            raise
        except Exception as exc:
            _record(job, exc)
            # One line: RQ logs the traceback itself.
            logger.error("Task %s (%s) failed: %s", task, run_id, exc)
            raise
    return None


def _backend(app) -> RQBackend:
    backend = state_of(app).backend
    if not isinstance(backend, RQBackend):
        raise RuntimeError(
            f"TASKS_MODE is {backend.mode}; the worker only drains the rq queue."
        )
    return backend


HEARTBEAT_FILE_KEY = "TASKS_WORKER_HEARTBEAT_FILE"


def heartbeat_file() -> str:
    """Where the worker writes when its next heartbeat is due."""
    return (os.getenv(HEARTBEAT_FILE_KEY) or "").strip() or os.path.join(
        tempfile.gettempdir(), "splent-tasks-worker.heartbeat"
    )


def note_heartbeat(seconds: float, path: str | None = None) -> None:
    """Write that the next heartbeat is due within ``seconds``. In one
    step, so a check never reads half a file."""
    path = path or heartbeat_file()
    partial = f"{path}.{os.getpid()}"
    try:
        with open(partial, "w") as handle:
            handle.write(f"{time.time() + seconds:.0f}\n")
        os.replace(partial, path)
    except OSError:
        logger.warning("Could not write the heartbeat file %s.", path, exc_info=True)


def beating(path: str | None = None) -> bool:
    """Whether the worker's last heartbeat still holds."""
    try:
        with open(path or heartbeat_file()) as handle:
            due = float(handle.read().strip())
    except (OSError, ValueError):
        return False
    return time.time() <= due


def _noting_heartbeats(worker_class):
    class Worker(worker_class):
        def heartbeat(self, timeout=None, pipeline=None):
            result = super().heartbeat(timeout, pipeline)
            # What RQ itself waits for: the heartbeat's timeout, or the
            # worker's ttl and a minute (rq.worker.BaseWorker.heartbeat).
            note_heartbeat(timeout or self.worker_ttl + 60)
            return result

    Worker.__name__ = Worker.__qualname__ = worker_class.__name__
    return Worker


def run_worker(app, *, burst=False, simple=False, connection=None) -> bool:
    """Drain the app's queue. ``simple`` runs each job in this process,
    without the fork, for tests: the timeout still interrupts the job, but
    there is no work horse to kill when the task swallows the interrupt."""
    global _app, _parent_pid
    from redis import Redis
    from rq import Queue, SimpleWorker, Worker

    backend = _backend(app)
    if connection is None:
        # Not the web side's connection: a worker blocks reading the queue
        # far longer than that connection's timeout allows.
        connection = Redis.from_url(backend.url)
    _app, _parent_pid = app, os.getpid()
    worker_class = _noting_heartbeats(SimpleWorker if simple else Worker)
    worker = worker_class(
        [Queue(backend.queue_name, connection=connection)], connection=connection
    )
    logger.info("Draining the task queue %r.", backend.queue_name)
    try:
        return worker.work(burst=burst, with_scheduler=True)
    finally:
        # Stopped: the check says so at once instead of at the deadline.
        try:
            os.remove(heartbeat_file())
        except OSError:
            pass


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m splent_framework.tasks.worker")
    parser.add_argument(
        "--burst", action="store_true", help="stop when the queue is empty"
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="exit 0 while the worker in this container beats, 1 if not",
    )
    args = parser.parse_args(argv)
    if args.check:
        return 0 if beating() else 1
    run_worker(build_app(), burst=args.burst)
    return 0


if __name__ == "__main__":
    sys.exit(main())
