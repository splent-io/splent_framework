"""The rq mode: a queue on Redis, drained by the framework's worker.

Run against an in-memory Redis (fakeredis, with lupa for the scripts RQ
runs) and RQ's SimpleWorker, which runs each job in the test's process. All
of them come with splent_framework[dev].
hubfile's rq mode imported splent_framework.managers.task_queue_manager,
which does not exist, so choosing it broke every upload (A03-18).
"""

import time

import pytest
from flask import Flask

fakeredis = pytest.importorskip("fakeredis")
pytest.importorskip("rq")

from splent_framework.db import db  # noqa: E402
from splent_framework.health import run_readiness_checks  # noqa: E402
from splent_framework.managers.task_manager import TaskManager  # noqa: E402
from splent_framework.tasks import (  # noqa: E402
    FAILED,
    QUEUED,
    SUCCEEDED,
    TIMED_OUT,
    TaskSpec,
    enqueue,
    get_run,
    task,
)
from splent_framework.tasks import worker  # noqa: E402
from splent_framework.tasks.dispatch import state_of  # noqa: E402

SEEN: dict[str, list] = {}


@task
def record(label, value=None):
    SEEN.setdefault(label, []).append(value)


@task(retries=1)
def fails_once(label):
    calls = SEEN.setdefault(label, [])
    calls.append(len(calls) + 1)
    if len(calls) == 1:
        raise ConnectionError("Zenodo is down")


@task
def always_fails(label):
    raise ValueError("no root feature")


@task(timeout=1)
def too_slow(label):
    time.sleep(3)
    SEEN.setdefault(label, []).append("finished")


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    SEEN.clear()
    monkeypatch.setattr(worker, "_app", None)
    monkeypatch.setattr(worker, "_parent_pid", None)


@pytest.fixture
def server():
    return fakeredis.FakeServer()


@pytest.fixture
def redis(server):
    return fakeredis.FakeRedis(server=server)


@pytest.fixture
def app(tmp_path, redis):
    app = Flask(__name__)
    app.config.update(
        SQLALCHEMY_DATABASE_URI=f"sqlite:///{tmp_path}/rq.db",
        TASKS_MODE="rq",
        TASKS_REDIS_URL="redis://tasks-test:6379/0",
        TASKS_QUEUE="tasks_test",
    )
    db.init_app(app)
    TaskManager.init_app(app)
    state_of(app).backend.connection = redis
    return app


def _drain(app, redis):
    worker.run_worker(app, burst=True, simple=True, connection=redis)


def test_a_job_waits_in_the_queue_until_the_worker_runs_it(app, redis):
    with app.app_context():
        run = enqueue(record, {"label": "rq", "value": 5})
        assert get_run(run.id).status == QUEUED
        assert "rq" not in SEEN

    _drain(app, redis)

    assert SEEN["rq"] == [5]
    with app.app_context():
        done = get_run(run.id)
    assert done.status == SUCCEEDED
    assert done.attempts == 1
    assert done.task == f"{__name__}.record"
    assert done.kwargs == {"label": "rq", "value": 5}
    assert done.started_at and done.finished_at


def test_a_retry_runs_again(app, redis, monkeypatch):
    # No wait between attempts, so the burst finds the retry in the queue.
    monkeypatch.setattr(TaskSpec, "delays", lambda self: [0] * self.retries)
    with app.app_context():
        run = enqueue(fails_once, {"label": "retry"})

    _drain(app, redis)

    assert SEEN["retry"] == [1, 2]
    with app.app_context():
        done = get_run(run.id)
    assert done.status == SUCCEEDED
    assert done.attempts == 2
    assert done.error is None


def test_a_failure_is_recorded_without_the_traceback(app, redis):
    with app.app_context():
        run = enqueue(always_fails, {"label": "x"})

    _drain(app, redis)

    with app.app_context():
        done = get_run(run.id)
    assert done.status == FAILED
    assert done.error == "ValueError: no root feature"


def test_the_worker_stops_an_attempt_at_its_timeout(app, redis):
    with app.app_context():
        run = enqueue(too_slow, {"label": "slow"})

    _drain(app, redis)

    assert "slow" not in SEEN
    with app.app_context():
        done = get_run(run.id)
    assert done.status == TIMED_OUT
    assert done.timeout == 1


def test_a_key_merges_until_the_worker_takes_the_run(app, redis):
    with app.app_context():
        first = enqueue(record, {"label": "key", "value": 1}, key=9)
        second = enqueue(record, {"label": "key", "value": 2}, key=9)
        assert second.id == first.id

    _drain(app, redis)

    with app.app_context():
        third = enqueue(record, {"label": "key", "value": 3}, key=9)
    assert third.id != first.id
    _drain(app, redis)
    assert SEEN["key"] == [1, 3]


def test_the_job_is_queued_after_the_commit(app, redis):
    from sqlalchemy import text

    with app.app_context():
        db.session.execute(text("CREATE TABLE IF NOT EXISTS t (id INTEGER)"))
        db.session.execute(text("INSERT INTO t VALUES (1)"))
        run = enqueue(record, {"label": "commit"})
        assert get_run(run.id).status == "waiting"
        assert state_of(app).backend.queue.count == 0
        db.session.commit()
        assert state_of(app).backend.queue.count == 1
        assert get_run(run.id).status == QUEUED


def test_readyz_depends_on_the_redis(app, server):
    assert run_readiness_checks(app) == []
    server.connected = False
    assert run_readiness_checks(app) == ["tasks"]


def test_the_worker_notes_its_heartbeats_and_forgets_them_when_it_stops(
    app, redis, tmp_path, monkeypatch
):
    path = tmp_path / "worker.heartbeat"
    monkeypatch.setenv(worker.HEARTBEAT_FILE_KEY, str(path))
    noted = []
    real = worker.note_heartbeat

    def spy(seconds, path=None):
        real(seconds, path)
        noted.append(worker.beating())

    monkeypatch.setattr(worker, "note_heartbeat", spy)
    _drain(app, redis)

    assert noted and all(noted)
    assert not path.exists()
    assert not worker.beating()


def test_the_worker_refuses_an_app_that_is_not_in_rq_mode():
    app = Flask(__name__)
    app.config["TASKS_MODE"] = "thread"
    with pytest.raises(RuntimeError, match="only drains the rq queue"):
        worker.run_worker(app, burst=True)
