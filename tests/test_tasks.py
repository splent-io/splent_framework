"""Background tasks in the sync and thread modes, and the commit they wait for.

hubfile ran its tasks with a function of its own: a daemon thread per task,
no bound, no timeout, no record, and an rq mode that imported a class the
framework does not have (FW-1, A09-06, A03-18). The executor is the
framework's now, and flamapy and factlabel can stop importing hubfile to
start a thread.
"""

import logging
import threading
import time

import pytest
from flask import Flask, g
from sqlalchemy import event

from splent_framework.configuration.default_config import TestingConfig
from splent_framework.db import db
from splent_framework.managers.task_manager import TaskManager
from splent_framework.tasks import (
    DROPPED,
    FAILED,
    QUEUED,
    RUNNING,
    SUCCEEDED,
    WAITING,
    TaskRun,
    TaskSpec,
    enqueue,
    get_run,
    resolve,
    task,
    wait,
)
from splent_framework.tasks import worker as tasks_worker
from splent_framework.tasks.dispatch import TaskSettings, state_of

# What the tasks below saw, keyed by test.
SEEN: dict[str, list] = {}
GATE = threading.Event()


class Note(db.Model):
    __tablename__ = "tasks_test_note"
    id = db.Column(db.Integer, primary_key=True)
    text = db.Column(db.String(50))


@task
def remember(label, value=None):
    SEEN.setdefault(label, []).append(value)


@task
def count_notes(label):
    SEEN.setdefault(label, []).append(db.session.query(Note).count())


@task
def note_context(label):
    SEEN.setdefault(label, []).append((id(g._get_current_object()), db.session()))


@task(retries=2, backoff=1)
def flaky(label, failures):
    calls = SEEN.setdefault(label, [])
    calls.append(len(calls) + 1)
    if len(calls) <= failures:
        raise ConnectionError(f"attempt {len(calls)} failed")


@task
def broken(label):
    raise ValueError("the model has no root")


@task
def held(label):
    GATE.wait(5)
    SEEN.setdefault(label, []).append("held")


_running = {"now": 0, "most": 0}
_running_lock = threading.Lock()


@task
def busy(label):
    with _running_lock:
        _running["now"] += 1
        _running["most"] = max(_running["most"], _running["now"])
    time.sleep(0.05)
    with _running_lock:
        _running["now"] -= 1


def plain_function(label):
    SEEN.setdefault(label, []).append("plain")


@pytest.fixture(autouse=True)
def _reset():
    SEEN.clear()
    GATE.clear()
    _running.update(now=0, most=0)
    yield
    GATE.set()


@pytest.fixture
def make_app(tmp_path):
    apps = []

    def _make(mode="sync", **config):
        app = Flask(__name__)
        app.config.update(
            SQLALCHEMY_DATABASE_URI=f"sqlite:///{tmp_path}/tasks{len(apps)}.db",
            TASKS_MODE=mode,
            **config,
        )
        db.init_app(app)
        with app.app_context():
            db.create_all()
        apps.append(app)
        return app

    yield _make
    for app in apps:
        state = app.extensions.get("splent_tasks")
        if state is not None:
            GATE.set()
            state.backend.wait(5)


class TestRegistry:
    def test_a_task_is_named_by_its_path(self):
        assert remember.splent_task.name == f"{__name__}.remember"
        assert resolve(f"{__name__}.remember") is remember.splent_task
        assert resolve(remember) is remember.splent_task

    def test_it_stays_a_plain_function(self):
        remember("direct", 1)
        assert SEEN["direct"] == [1]

    def test_a_nested_function_cannot_be_a_task(self):
        with pytest.raises(ValueError, match="top level"):

            @task
            def inner():
                pass

    @pytest.mark.parametrize("retries", [-1, 11, True, "2"])
    def test_retries_are_bounded(self, retries):
        with pytest.raises(ValueError, match="retries"):
            task(retries=retries)

    def test_a_timeout_is_a_positive_number_of_seconds(self):
        with pytest.raises(ValueError, match="timeout"):
            task(timeout=0)(plain_function)

    def test_a_plain_function_by_path_runs_with_the_defaults(self):
        spec = resolve(f"{__name__}.plain_function")
        assert spec == TaskSpec(name=f"{__name__}.plain_function", func=plain_function)

    def test_a_function_that_is_not_a_task(self):
        with pytest.raises(TypeError, match="not a task"):
            resolve(plain_function)

    def test_an_unknown_name(self):
        with pytest.raises(LookupError):
            resolve("no_such_module_for_tasks.nothing")
        with pytest.raises(LookupError):
            resolve(f"{__name__}.nothing_here")

    def test_backoff_doubles_and_stops_growing(self):
        spec = TaskSpec(name="x", func=plain_function, retries=10, backoff=10)
        assert spec.delays()[:4] == [10, 20, 40, 80]
        assert spec.delays()[-1] == 3600


class TestSettings:
    def test_testing_runs_in_sync_and_otherwise_in_threads(self):
        app = Flask(__name__)
        app.config["TESTING"] = True
        assert state_of(app).settings.mode == "sync"
        assert state_of(Flask(__name__)).settings.mode == "thread"

    def test_a_typo_stops_the_app(self):
        app = Flask(__name__)
        app.config["TASKS_MODE"] = "rqq"
        with pytest.raises(RuntimeError, match="TASKS_MODE"):
            TaskManager.init_app(app)

    def test_rq_needs_a_redis(self, monkeypatch):
        pytest.importorskip("rq")
        monkeypatch.delenv("REDIS_URL", raising=False)
        app = Flask(__name__)
        app.config["TASKS_MODE"] = "rq"
        with pytest.raises(RuntimeError, match="Redis"):
            TaskManager.init_app(app)

    def test_the_queue_goes_to_the_tasks_database_of_the_redis_feature(
        self, monkeypatch
    ):
        # splent_feature_redis keeps a logical database for tasks, apart
        # from the sessions (0) and a cache that may be flushed.
        monkeypatch.setenv("REDIS_URL", "redis://redis:6379")
        app = Flask(__name__)
        app.config.update(
            REDIS_URL="redis://:pw@redis:6379",
            REDIS_TASKS_URL="redis://:pw@redis:6379/1",
        )
        assert TaskSettings.of(app).redis_url == "redis://:pw@redis:6379/1"
        app.config["TASKS_REDIS_URL"] = "redis://elsewhere:6379/5"
        assert TaskSettings.of(app).redis_url == "redis://elsewhere:6379/5"
        del app.config["TASKS_REDIS_URL"], app.config["REDIS_TASKS_URL"]
        assert TaskSettings.of(app).redis_url == "redis://:pw@redis:6379"

    def test_a_number_that_is_not_one(self):
        app = Flask(__name__)
        app.config["TASKS_THREAD_WORKERS"] = "two"
        with pytest.raises(RuntimeError, match="TASKS_THREAD_WORKERS"):
            state_of(app)

    def test_the_environment_chooses_and_tests_stay_sync(self, monkeypatch):
        from splent_framework.configuration.default_config import DevelopmentConfig

        monkeypatch.setenv("TASKS_MODE", "rq")
        monkeypatch.setenv("TASKS_DEFAULT_TIMEOUT", "30")
        assert DevelopmentConfig().TASKS_MODE == "rq"
        assert DevelopmentConfig().TASKS_DEFAULT_TIMEOUT == "30"
        assert TestingConfig().TASKS_MODE == "sync"


class TestSync:
    def test_the_work_is_done_when_enqueue_returns(self, make_app):
        app = make_app()
        with app.app_context():
            run = enqueue(remember, {"label": "sync", "value": 7})

        assert SEEN["sync"] == [7]
        assert run.status == SUCCEEDED
        assert run.attempts == 1
        assert run.started_at and run.finished_at

    def test_a_task_gets_a_context_and_a_session_of_its_own(self, make_app):
        app = make_app()
        with app.app_context():
            mine = (id(g._get_current_object()), db.session())
            enqueue(note_context, {"label": "ctx"}, after_commit=False)

        theirs = SEEN["ctx"][0]
        assert theirs[0] != mine[0]
        assert theirs[1] is not mine[1]

    def test_retries_until_it_works(self, make_app):
        app = make_app()
        with app.app_context():
            run = enqueue(flaky, {"label": "flaky", "failures": 2})

        assert SEEN["flaky"] == [1, 2, 3]
        assert run.status == SUCCEEDED
        assert run.attempts == 3
        assert run.error is None

    def test_gives_up_after_its_retries(self, make_app, caplog):
        app = make_app()
        with app.app_context():
            run = enqueue(flaky, {"label": "flaky", "failures": 5})

        assert run.status == FAILED
        assert run.attempts == 3
        assert run.error == "ConnectionError: attempt 3 failed"
        assert "failed after 3 attempt(s)" in caplog.text

    def test_a_failing_task_does_not_fail_the_caller(self, make_app):
        app = make_app()
        with app.app_context():
            run = enqueue(broken, {"label": "x"})
            assert get_run(run.id).error == "ValueError: the model has no root"

    def test_arguments_must_be_json(self, make_app):
        app = make_app()
        with app.app_context():
            with pytest.raises(TypeError, match="JSON"):
                enqueue(remember, {"label": "x", "value": object()})

    def test_a_task_by_its_dotted_name(self, make_app):
        app = make_app()
        with app.app_context():
            enqueue(f"{__name__}.plain_function", {"label": "plain"})
        assert SEEN["plain"] == ["plain"]

    def test_the_timeout_is_the_task_s_or_the_default(self, make_app):
        app = make_app(TASKS_DEFAULT_TIMEOUT=45)
        with app.app_context():
            assert enqueue(remember, {"label": "t"}).timeout == 45
            assert enqueue(remember, {"label": "t"}, timeout=5).timeout == 5
            with pytest.raises(ValueError):
                enqueue(remember, {"label": "t"}, timeout=-1)

    def test_an_unknown_run(self, make_app):
        app = make_app()
        with app.app_context():
            assert get_run("nope") is None


class TestAfterCommit:
    def test_a_task_after_a_write_waits_for_the_commit(self, make_app):
        app = make_app()
        with app.app_context():
            db.session.add(Note(text="new"))
            run = enqueue(count_notes, {"label": "commit"})
            assert run.status == WAITING
            assert "commit" not in SEEN

            db.session.commit()

            assert SEEN["commit"] == [1]
            assert get_run(run.id).status == SUCCEEDED

    def test_a_rollback_drops_it(self, make_app, caplog):
        app = make_app()
        with app.app_context():
            db.session.add(Note(text="never"))
            db.session.flush()
            run = enqueue(count_notes, {"label": "rollback"})
            db.session.rollback()

            assert "rollback" not in SEEN
            assert get_run(run.id).status == DROPPED
        assert "rolled back" in caplog.text

    def test_closing_without_a_commit_drops_it_too(self, make_app):
        app = make_app()
        with app.app_context():
            db.session.add(Note(text="never"))
            run = enqueue(count_notes, {"label": "closed"})
        # The context ended and removed the session.
        with app.app_context():
            assert get_run(run.id).status == DROPPED
        assert "closed" not in SEEN

    def test_nothing_written_means_no_wait(self, make_app):
        app = make_app()
        with app.app_context():
            db.session.query(Note).count()
            assert db.session().in_transaction()
            run = enqueue(remember, {"label": "read"})
            assert run.status == SUCCEEDED

    def test_after_commit_false_never_waits(self, make_app):
        app = make_app()
        with app.app_context():
            db.session.add(Note(text="pending"))
            enqueue(count_notes, {"label": "now"}, after_commit=False)
            # Its own session does not see the uncommitted row.
            assert SEEN["now"] == [0]
            db.session.rollback()

    def test_after_commit_true_waits_in_any_transaction(self, make_app):
        app = make_app()
        with app.app_context():
            db.session.query(Note).count()
            run = enqueue(remember, {"label": "any"}, after_commit=True)
            assert run.status == WAITING
            db.session.commit()
            assert SEEN["any"] == [None]

    def test_a_task_enqueued_inside_the_flush_waits(self, make_app):
        app = make_app()
        runs = []

        def on_insert(mapper, connection, target):
            runs.append(enqueue(count_notes, {"label": "flush"}))

        event.listen(Note, "after_insert", on_insert)
        try:
            with app.app_context():
                db.session.add(Note(text="signal"))
                db.session.flush()
                assert runs[0].status == WAITING
                db.session.commit()
        finally:
            event.remove(Note, "after_insert", on_insert)
        assert SEEN["flush"] == [1]

    def test_a_savepoint_is_not_the_commit(self, make_app):
        app = make_app()
        with app.app_context():
            with db.session.begin_nested():
                db.session.add(Note(text="inner"))
                enqueue(count_notes, {"label": "nested"})
            assert "nested" not in SEEN
            db.session.commit()
        assert SEEN["nested"] == [1]

    def test_a_savepoint_rolled_back_drops_what_it_enqueued(self, make_app):
        app = make_app()
        with app.app_context():
            db.session.add(Note(text="kept"))
            kept = enqueue(remember, {"label": "outer", "value": "kept"})
            savepoint = db.session.begin_nested()
            db.session.add(Note(text="undone"))
            undone = enqueue(remember, {"label": "outer", "value": "undone"})
            savepoint.rollback()

            assert get_run(undone.id).status == DROPPED
            db.session.commit()
            assert get_run(kept.id).status == SUCCEEDED
        assert SEEN["outer"] == ["kept"]

    def test_the_outer_rollback_drops_a_released_savepoint_s_task(self, make_app):
        app = make_app()
        with app.app_context():
            with db.session.begin_nested():
                db.session.add(Note(text="inner"))
                run = enqueue(remember, {"label": "released"})
            db.session.rollback()
            assert get_run(run.id).status == DROPPED
        assert "released" not in SEEN

    def test_a_raw_write_counts_as_a_write(self, make_app):
        from sqlalchemy import text

        app = make_app()
        with app.app_context():
            db.session.execute(text("INSERT INTO tasks_test_note (text) VALUES ('x')"))
            assert enqueue(count_notes, {"label": "raw"}).status == WAITING
            db.session.commit()
        assert SEEN["raw"] == [1]

    def test_one_key_once_per_transaction(self, make_app):
        app = make_app()
        with app.app_context():
            db.session.add(Note(text="twice"))
            first = enqueue(remember, {"label": "key", "value": 1}, key=3)
            second = enqueue(remember, {"label": "key", "value": 2}, key=3)
            assert second.id == first.id
            db.session.commit()
        assert SEEN["key"] == [1]

    def test_a_task_that_enqueues_after_the_commit(self, make_app):
        app = make_app()

        with app.app_context():
            db.session.add(Note(text="chain"))
            enqueue(chain, {"label": "chain"})
            db.session.commit()
        assert SEEN["chain"] == ["first", None]


@task
def chain(label):
    SEEN.setdefault(label, []).append("first")
    db.session.add(Note(text="from the task"))
    db.session.commit()
    enqueue(remember, {"label": label})


class TestThread:
    def test_runs_in_the_background_and_wait_waits(self, make_app):
        app = make_app("thread")
        with app.app_context():
            run = enqueue(remember, {"label": "thread", "value": 1})
        assert wait(5, app=app)
        assert SEEN["thread"] == [1]
        with app.app_context():
            assert get_run(run.id).status == SUCCEEDED

    def test_no_more_at_once_than_the_pool_allows(self, make_app):
        app = make_app("thread", TASKS_THREAD_WORKERS=2)
        with app.app_context():
            for _ in range(6):
                enqueue(busy, {"label": "busy"})
        assert wait(5, app=app)
        assert _running["most"] == 2

    def test_a_key_merges_into_the_run_that_has_not_started(self, make_app):
        app = make_app("thread", TASKS_THREAD_WORKERS=1)
        with app.app_context():
            enqueue(held, {"label": "gate"})
            first = enqueue(remember, {"label": "merged", "value": 1}, key="m")
            second = enqueue(remember, {"label": "merged", "value": 2}, key="m")
            assert second.id == first.id
            assert second.status == QUEUED
            GATE.set()
            assert wait(5)
            # Once it ran, the same key makes a new run.
            third = enqueue(remember, {"label": "merged", "value": 3}, key="m")
            assert third.id != first.id
            assert wait(5)
        assert SEEN["merged"] == [1, 3]

    def test_retries_wait_and_go_back_to_the_pool(self, make_app, monkeypatch):
        monkeypatch.setattr(TaskSpec, "delay", lambda self, attempt: 0)
        app = make_app("thread")
        with app.app_context():
            run = enqueue(flaky, {"label": "flaky", "failures": 1})
        assert wait(5, app=app)
        with app.app_context():
            done = get_run(run.id)
        assert done.status == SUCCEEDED
        assert done.attempts == 2

    def test_a_task_past_its_timeout_is_logged_while_it_holds_its_thread(
        self, make_app, caplog
    ):
        # A thread cannot be stopped, so a hung task holds one of the few
        # threads for good and what comes after waits behind it. Nothing
        # said so until the task ended, if it ever did.
        app = make_app("thread", TASKS_THREAD_WORKERS=1)
        with caplog.at_level(logging.WARNING), app.app_context():
            hung = enqueue(held, {"label": "hung"}, timeout=1)
            enqueue(remember, {"label": "behind", "value": 1})
            deadline = time.monotonic() + 4
            while "has run past its timeout" not in caplog.text:
                assert time.monotonic() < deadline, "no warning at the timeout"
                time.sleep(0.05)
            assert get_run(hung.id).status == RUNNING
            GATE.set()
            assert wait(5)
        assert f"Task {held.splent_task.name} ({hung.id})" in caplog.text
        assert "with 1 run(s) waiting for one" in caplog.text
        assert SEEN["behind"] == [1]

    def test_the_watchdog_says_nothing_of_a_task_that_ends_in_time(
        self, make_app, caplog
    ):
        app = make_app("thread")
        with caplog.at_level(logging.WARNING), app.app_context():
            enqueue(remember, {"label": "quick", "value": 1}, timeout=1)
            assert wait(5)
            time.sleep(1.2)
        assert "has run past its timeout" not in caplog.text

    def test_a_merged_deferred_run_answers_with_the_one_that_runs(self, make_app):
        app = make_app("thread", TASKS_THREAD_WORKERS=1)
        with app.app_context():
            enqueue(held, {"label": "gate"})
            queued = enqueue(remember, {"label": "late", "value": 1}, key="k")
            db.session.add(Note(text="write"))
            waiting = enqueue(remember, {"label": "late", "value": 2}, key="k")
            assert waiting.status == WAITING
            db.session.commit()
            assert get_run(waiting.id).id == queued.id
            GATE.set()
            assert wait(5)
        assert SEEN["late"] == [1]


def test_the_store_forgets_only_runs_that_ended():
    from splent_framework.tasks import runs

    store = runs.RunStore(keep=2)

    def run(run_id, status):
        return TaskRun(
            id=run_id, task="t", kwargs={}, key=None, status=status, timeout=1
        )

    store.add(run("queued", QUEUED))
    store.add(run("done", SUCCEEDED))
    store.add(run("waiting", WAITING))
    # Over the bound: the run that ended goes, the queued one stays,
    # because its thread still reads its arguments from here.
    assert store.get("done") is None
    assert store.get("queued").status == QUEUED
    store.add(run("more", QUEUED))
    assert store.get("queued") and store.get("waiting") and store.get("more")


def test_a_run_over_its_timeout_is_overdue():
    from datetime import timedelta

    from splent_framework.tasks import runs

    started = runs.now() - timedelta(seconds=10)
    run = TaskRun(
        id="r",
        task="t",
        kwargs={},
        key=None,
        status=runs.RUNNING,
        timeout=5,
        started_at=started,
    )
    assert run.overdue
    run.status, run.finished_at = SUCCEEDED, started + timedelta(seconds=2)
    assert not run.overdue
    assert run.as_dict()["overdue"] is False
    assert "kwargs" not in run.as_dict()


def test_the_factory_checks_the_mode_once_every_layer_is_in():
    from splent_framework import app_factory

    labels = [label for label, _ in app_factory._PIPELINE]
    assert labels.index("tasks") > labels.index("operator_settings")


def test_the_healthcheck_builds_no_app_and_reads_the_deadline(tmp_path, monkeypatch):
    # It ran create_app, every feature included, at each healthcheck.
    path = tmp_path / "worker.heartbeat"
    monkeypatch.setenv(tasks_worker.HEARTBEAT_FILE_KEY, str(path))
    monkeypatch.setattr(
        tasks_worker, "build_app", lambda: pytest.fail("the check built the app")
    )

    assert tasks_worker.main(["--check"]) == 1
    tasks_worker.note_heartbeat(60)
    assert tasks_worker.main(["--check"]) == 0
    path.write_text(f"{time.time() - 1:.0f}\n")
    assert tasks_worker.main(["--check"]) == 1
    path.write_text("not a time\n")
    assert tasks_worker.main(["--check"]) == 1


@task
def ingest(label, files):
    """A long task that says how far it is after each file."""
    from splent_framework.tasks import report_progress

    for n in range(1, files + 1):
        report_progress(n, files, f"file {n}")
    SEEN.setdefault(label, []).append("done")


@pytest.mark.parametrize("mode", ["sync", "thread"])
def test_a_task_says_how_far_it_is(make_app, mode):
    """report_progress reaches the run: how much is done, of how much, and
    the share, which a page that follows a long task shows."""
    from splent_framework.tasks import report_progress

    app = make_app(mode)
    with app.app_context():
        run = enqueue(ingest, {"label": "files", "files": 4})
        wait(5)
        done = get_run(run.id)

    assert SEEN["files"] == ["done"]
    assert (done.progress_done, done.progress_total, done.progress_note) == (
        4,
        4,
        "file 4",
    )
    assert done.progress == 1.0 and done.as_dict()["progress"] == 1.0
    report_progress(1, 2)  # outside a task: nothing, and no error


def test_reporting_is_throttled_but_keeps_the_last_word():
    from splent_framework.tasks.runs import report_progress, reporting

    said = []
    with reporting(lambda *word: said.append(word), every=60):
        for n in range(1, 6):
            report_progress(n, 10)
    assert said == [(1, 10, None), (5, 10, None)]


def test_the_first_report_is_told_on_a_machine_that_just_started(monkeypatch):
    from splent_framework.tasks import runs

    monkeypatch.setattr(runs.time, "monotonic", lambda: 5.0)
    said = []
    with runs.reporting(lambda *word: said.append(word), every=60):
        runs.report_progress(1, 10)
        runs.report_progress(2, 10)
    assert said == [(1, 10, None), (2, 10, None)]
