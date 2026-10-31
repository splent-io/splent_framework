"""Background tasks, run after the commit, in the caller, a thread or a worker.

A feature marks a function at the top level of a module as a task and
enqueues it with the ids it needs::

    from splent_framework.tasks import enqueue, task

    @task(timeout=60, retries=2)
    def transform_uvl(hubfile_id):
        ...

    enqueue(transform_uvl, {"hubfile_id": hubfile.id}, key=hubfile.id)

``TASKS_MODE`` decides where it runs, and the code that enqueues does not
change with it:

``sync``
    In the caller, before ``enqueue`` returns, retries included and
    without waiting between them. What the testing configuration uses.
``thread``
    In a pool of ``TASKS_THREAD_WORKERS`` threads of the web process, the
    default. Bounded, but lost if the process stops, and a thread cannot be
    stopped at its timeout: a run that takes longer is reported as
    ``overdue`` and logged while it runs. A task that hangs keeps its
    thread, and the runs behind it wait, until the process stops.
``rq``
    In an RQ queue on Redis (``TASKS_REDIS_URL``, or the
    ``REDIS_TASKS_URL`` a Redis feature sets), drained by ``python -m
    splent_framework.tasks.worker`` in a container of its own. The worker
    stops an attempt at its timeout and survives a restart of the web.
    Needs ``splent_framework[rq]``.

Every mode:

- runs the task in an app context of its own, so with its own database
  session;
- holds a task enqueued after an uncommitted write until the commit, and
  drops it if the transaction is rolled back (``tasks/dispatch.py``);
- merges a run into a run of the same task and ``key`` that has not
  started yet;
- retries a failed attempt up to the task's ``retries`` (at most 10),
  waiting ``backoff`` seconds and twice as long each time after;
- records each run: :func:`get_run` answers its status, attempts, times
  and the last error, without the traceback, which goes to the log;
- lets a task say how far it is with :func:`report_progress` (done, total,
  note), which the run carries (``progress`` from 0 to 1), so a page can
  show a long task's progress.

Arguments must be JSON values in every mode, so that a test in sync mode
fails on what a queue would refuse. Pass ids and read the rows in the task:
a task that runs twice, after a retry or a second enqueue, must do no harm.
"""

from splent_framework.tasks.dispatch import (
    MODES,
    TaskSettings,
    enqueue,
    get_run,
    wait,
)
from splent_framework.tasks.registry import TaskSpec, resolve, task
from splent_framework.tasks.runs import (
    DROPPED,
    FAILED,
    QUEUED,
    RUNNING,
    SUCCEEDED,
    TIMED_OUT,
    WAITING,
    TaskRun,
    report_progress,
)

__all__ = [
    "DROPPED",
    "FAILED",
    "MODES",
    "QUEUED",
    "RUNNING",
    "SUCCEEDED",
    "TIMED_OUT",
    "WAITING",
    "TaskRun",
    "TaskSettings",
    "TaskSpec",
    "enqueue",
    "get_run",
    "report_progress",
    "resolve",
    "task",
    "wait",
]
