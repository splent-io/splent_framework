"""The worker of the rq mode.

::

    python -m splent_framework.tasks.worker           # drain the queue
    python -m splent_framework.tasks.worker --burst   # until it is empty
    python -m splent_framework.tasks.worker --check   # exit 0 if a worker
                                                      # on this host is alive

It builds the product's app once, from ``create_app`` of the package
SPLENT_APP names, in the profile SPLENT_ENV names, with every feature
loaded. Then it runs RQ's worker with its scheduler, which moves a retry
back to the queue when its wait is over. RQ forks a process for each job:
the job inherits the app, opens database connections of its own, and is
killed when it outlives its timeout. ``--check`` is for the container's
healthcheck: RQ forgets a worker that stops sending its heartbeat.
"""

import argparse
import importlib
import logging
import os
import socket
import sys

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
        try:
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
    worker_class = SimpleWorker if simple else Worker
    worker = worker_class(
        [Queue(backend.queue_name, connection=connection)], connection=connection
    )
    logger.info("Draining the task queue %r.", backend.queue_name)
    return worker.work(burst=burst, with_scheduler=True)


def alive(app, host: str | None = None, connection=None) -> bool:
    """Whether a worker on ``host`` (this one) drains the app's queue."""
    from rq import Queue, Worker

    backend = _backend(app)
    connection = connection or backend.connection
    host = host or socket.gethostname()
    queue = Queue(backend.queue_name, connection=connection)
    return any(
        worker.hostname == host
        for worker in Worker.all(connection=connection, queue=queue)
    )


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m splent_framework.tasks.worker")
    parser.add_argument(
        "--burst", action="store_true", help="stop when the queue is empty"
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="exit 0 if a worker on this host is alive, 1 if not",
    )
    args = parser.parse_args(argv)
    app = build_app()
    if args.check:
        return 0 if alive(app) else 1
    run_worker(app, burst=args.burst)
    return 0


if __name__ == "__main__":
    sys.exit(main())
