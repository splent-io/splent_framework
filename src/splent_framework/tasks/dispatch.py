"""Enqueueing a task, and holding it until the transaction commits.

Most tasks follow a write: a file was stored, a dataset was published.
Started before the commit, a task reads a database that does not have the
row yet, and if the request then fails it works on something that was
never saved. So a task enqueued while the database session has written
something and not committed waits for the commit, and is dropped if the
transaction is rolled back instead. A task enqueued inside a savepoint
goes with that savepoint: rolled back, it drops the task, and released, it
leaves the task to the transaction around it. A task enqueued with nothing
pending starts right away. ``after_commit=True`` waits for a commit in any
open transaction, and ``after_commit=False`` never waits.

The listeners go on the framework's own session (``splent_framework.db``),
not on every SQLAlchemy session in the process.
"""

import json
import logging
import os
from dataclasses import dataclass, replace

from flask import current_app, has_app_context
from sqlalchemy import event
from sqlalchemy.sql.elements import TextClause

from splent_framework.db import db
from splent_framework.tasks import runs
from splent_framework.tasks.backends import RQBackend, SyncBackend, ThreadBackend
from splent_framework.tasks.registry import resolve

logger = logging.getLogger(__name__)

MODES = ("sync", "thread", "rq")
EXTENSION = "splent_tasks"

DEFAULT_THREAD_WORKERS = 2
DEFAULT_TIMEOUT = 180
DEFAULT_RUN_TTL = 86400

# session.info keys.
_PENDING = "splent_tasks_pending"
_WROTE = "splent_tasks_wrote"
_COMMITTED = "splent_tasks_committed"


def _whole(config, key: str, default: int) -> int:
    raw = config.get(key)
    if raw in (None, ""):
        return default
    try:
        value = int(str(raw).strip())
    except ValueError:
        value = 0
    if value <= 0:
        raise RuntimeError(f"{key} is {raw!r}; it must be a whole number above 0.")
    return value


@dataclass(frozen=True)
class TaskSettings:
    """How this app runs its tasks, read from its config.

    ``TASKS_MODE``
        ``sync``, ``thread`` or ``rq``. Empty means thread, and sync under
        the testing configuration.
    ``TASKS_THREAD_WORKERS``
        Tasks that run at once in thread mode (2).
    ``TASKS_DEFAULT_TIMEOUT``
        Seconds an attempt may take when its task names none (180).
    ``TASKS_REDIS_URL``
        The Redis of the rq queue. Empty takes ``REDIS_TASKS_URL``, the
        logical database a Redis feature keeps for tasks, and then
        ``REDIS_URL``. Not the database of the sessions or of a cache: a
        cache may be flushed, and queued work must not go with it.
    ``TASKS_QUEUE``
        The queue's name. Empty takes the product's name, so two products
        on one Redis keep their work apart.
    ``TASKS_RUN_TTL``
        Seconds the record of an ended run is kept in Redis (a day).
    """

    mode: str
    workers: int
    default_timeout: int
    redis_url: str
    queue: str
    run_ttl: int

    @classmethod
    def of(cls, app) -> "TaskSettings":
        config = app.config
        mode = str(config.get("TASKS_MODE") or "").strip().lower()
        if not mode:
            mode = "sync" if config.get("TESTING") else "thread"
        if mode not in MODES:
            raise RuntimeError(
                f"TASKS_MODE is {config.get('TASKS_MODE')!r}; use sync, thread or rq."
            )
        redis_url = (
            config.get("TASKS_REDIS_URL")
            or config.get("REDIS_TASKS_URL")
            or config.get("REDIS_URL")
            or os.getenv("REDIS_URL")
            or ""
        )
        queue = config.get("TASKS_QUEUE") or os.getenv("SPLENT_APP") or "splent"
        return cls(
            mode=mode,
            workers=_whole(config, "TASKS_THREAD_WORKERS", DEFAULT_THREAD_WORKERS),
            default_timeout=_whole(config, "TASKS_DEFAULT_TIMEOUT", DEFAULT_TIMEOUT),
            redis_url=str(redis_url).strip(),
            queue=str(queue).strip(),
            run_ttl=_whole(config, "TASKS_RUN_TTL", DEFAULT_RUN_TTL),
        )


@dataclass
class _State:
    settings: TaskSettings
    store: runs.RunStore
    backend: object


def state_of(app) -> _State:
    """This app's settings, runs and backend, made on first use."""
    state = app.extensions.get(EXTENSION)
    if state is None:
        settings = TaskSettings.of(app)
        store = runs.RunStore()
        if settings.mode == "sync":
            backend = SyncBackend(app, store)
        elif settings.mode == "thread":
            backend = ThreadBackend(app, store, settings.workers)
        else:
            if app.config.get("SPLENT_INSTANCE"):
                raise RuntimeError(
                    "TASKS_MODE is rq, whose worker is of one product, and this "
                    "one has instances (SPLENT_INSTANCES). Use thread."
                )
            if not settings.redis_url:
                raise RuntimeError(
                    "TASKS_MODE is rq, but there is no Redis to queue in. Add a "
                    "Redis feature to the product (one that sets REDIS_TASKS_URL "
                    "or REDIS_URL), or set TASKS_REDIS_URL."
                )
            backend = RQBackend(
                app, store, settings.redis_url, settings.queue, settings.run_ttl
            )
        state = _State(settings, store, backend)
        app.extensions[EXTENSION] = state
    return state


def _app(app):
    return app if app is not None else current_app._get_current_object()


def _check_arguments(name: str, kwargs: dict) -> None:
    # The same rule in every mode, so a test in sync mode fails on what a
    # queue would refuse. Ids, not objects: the task reads what it needs.
    try:
        json.dumps(kwargs)
    except (TypeError, ValueError) as exc:
        raise TypeError(
            f"The arguments of {name} must be JSON values, such as ids and "
            f"names, not objects: {exc}"
        ) from exc


def _session(app):
    if "sqlalchemy" not in app.extensions or not has_app_context():
        return None
    if current_app._get_current_object() is not app:
        return None
    return db.session()


def _waits(session, after_commit) -> bool:
    if session is None or after_commit is False:
        return False
    if session.info.get(_COMMITTED) or not session.in_transaction():
        return False
    if after_commit:
        return True
    return bool(
        session.info.get(_WROTE) or session.new or session.dirty or session.deleted
    )


def enqueue(
    target,
    kwargs: dict | None = None,
    *,
    key=None,
    after_commit: bool | None = None,
    timeout: int | None = None,
    app=None,
) -> runs.TaskRun:
    """Run the task ``target`` with ``kwargs`` in the background.

    ``target`` is a function marked with ``@task`` or its dotted name.
    ``key`` merges this run into a run of the same task with the same key
    that has not started yet, which is returned instead: two uploads of
    the same file in a row compute its formats once. ``timeout`` replaces
    the task's for this run. Returns the run, whose ``id`` ``get_run``
    answers for later.

    In rq mode a run that starts at once raises when Redis cannot be
    reached, so the caller knows the work was not queued. A run that waited
    for the commit cannot undo it: it is logged and recorded as failed.
    """
    app = _app(app)
    spec = resolve(target)
    kwargs = dict(kwargs or {})
    _check_arguments(spec.name, kwargs)
    if timeout is not None and (
        isinstance(timeout, bool) or not isinstance(timeout, int) or timeout <= 0
    ):
        raise ValueError("timeout must be a whole number of seconds above 0")
    state = state_of(app)
    run = runs.TaskRun(
        id=runs.new_id(),
        task=spec.name,
        kwargs=kwargs,
        key=None if key is None else str(key),
        status=runs.WAITING,
        timeout=timeout or spec.timeout or state.settings.default_timeout,
        max_attempts=spec.attempts,
    )
    session = _session(app)
    if not _waits(session, after_commit):
        return state.backend.dispatch(spec, run)

    pending = session.info.setdefault(_PENDING, [])
    if run.key is not None:
        for _, _, other, _ in pending:
            if other.task == run.task and other.key == run.key:
                return state.store.get(other.id) or replace(other)
    state.store.add(run)
    # The savepoint it was enqueued in, if any: rolling that back drops it.
    owner = session.get_nested_transaction() or session.get_transaction()
    pending.append((app, spec, run, owner))
    logger.debug("Task %s (%s) waits for the commit.", spec.name, run.id)
    return replace(run)


def get_run(run_id: str, app=None) -> runs.TaskRun | None:
    """The run ``run_id`` as it stands now, or None once it is forgotten."""
    state = state_of(_app(app))
    run = state.store.get(run_id)
    if run is not None:
        return run
    return state.backend.get(state.store.target(run_id))


def wait(timeout: float | None = None, app=None) -> bool:
    """Block until the tasks this process started are over (thread mode).

    For tests and commands that need the work done before they go on.
    Sync mode has nothing to wait for, and rq mode does not wait for a
    worker. False when the timeout passed first.
    """
    return state_of(_app(app)).backend.wait(timeout)


# ── The transaction ──────────────────────────────────────────────────────


@event.listens_for(db.session, "before_flush")
def _flushing(session, flush_context, instances):
    # Before, not after: a mapper event inside the flush (a model's
    # after_insert that sends a signal) may enqueue while it runs.
    session.info[_WROTE] = True


_READS = ("select", "show", "explain")


@event.listens_for(db.session, "do_orm_execute")
def _executing(state):
    statement = state.statement
    if state.is_insert or state.is_update or state.is_delete:
        state.session.info[_WROTE] = True
    elif isinstance(statement, TextClause):
        if not statement.text.lstrip().lower().startswith(_READS):
            state.session.info[_WROTE] = True


@event.listens_for(db.session, "after_commit")
def _committed(session):
    if session.in_nested_transaction():
        # A savepoint: the transaction around it can still be undone.
        return
    pending = session.info.pop(_PENDING, [])
    session.info.pop(_WROTE, None)
    # A task enqueued from here on (a handler of something the commit
    # triggered) starts at once; the session cannot write any more.
    session.info[_COMMITTED] = True
    for app, spec, run, _ in pending:
        try:
            state_of(app).backend.dispatch(spec, run)
        except Exception as exc:
            # The commit happened; undoing it is not an option.
            logger.exception("Task %s (%s) could not be queued.", spec.name, run.id)
            state_of(app).store.update(
                run.id,
                status=runs.FAILED,
                finished_at=runs.now(),
                error=runs.describe(exc),
            )


def _drop(pending) -> None:
    for app, spec, run, _ in pending:
        logger.warning(
            "Task %s (%s) dropped: the transaction that enqueued it was rolled back.",
            spec.name,
            run.id,
        )
        state_of(app).store.update(run.id, status=runs.DROPPED, finished_at=runs.now())


def _inside(owner, transaction) -> bool:
    while owner is not None:
        if owner is transaction:
            return True
        owner = owner.parent
    return False


@event.listens_for(db.session, "after_soft_rollback")
def _savepoint_rolled_back(session, previous_transaction):
    # The whole transaction is _ended's: closing a session without a
    # rollback ends it too, and fires no rollback event.
    if previous_transaction.parent is None:
        return
    pending = session.info.get(_PENDING)
    if not pending:
        return
    undone = [entry for entry in pending if _inside(entry[3], previous_transaction)]
    if undone:
        pending[:] = [
            entry for entry in pending if not _inside(entry[3], previous_transaction)
        ]
        _drop(undone)


@event.listens_for(db.session, "after_transaction_end")
def _ended(session, transaction):
    if transaction.parent is not None:
        return
    session.info.pop(_COMMITTED, None)
    session.info.pop(_WROTE, None)
    _drop(session.info.pop(_PENDING, []))
