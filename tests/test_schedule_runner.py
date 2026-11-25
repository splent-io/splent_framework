"""Running the jobs: one run, the leader's loop, and the app's step
(schedule/runner.py, schedule/store.py, managers/schedule_manager.py)."""

import sys
import textwrap
import threading
from datetime import datetime

import pytest
from flask import Flask

from splent_framework import schedule
from splent_framework.managers.schedule_manager import ScheduleManager
from splent_framework.schedule import runner
from splent_framework.schedule.jobs import build_schedule
from splent_framework.schedule.store import FileStore


@pytest.fixture
def fake_splent(tmp_path, monkeypatch):
    """A `splent` that prints its arguments and exits as told: `fail` exits
    3, `sleep` outlives any short timeout."""
    script = tmp_path / "splent.py"
    script.write_text(
        textwrap.dedent(
            """
            import sys, time
            print("ran", " ".join(sys.argv[1:]), flush=True)
            if "sleep" in sys.argv:
                time.sleep(60)
            sys.exit(3 if "fail" in sys.argv else 0)
            """
        )
    )
    monkeypatch.setattr(runner, "splent_command", lambda: [sys.executable, str(script)])
    return script


def _job(command, cron="* * * * *", timeout=30):
    schedule_ = build_schedule(
        {
            "splent_feature_notes": {
                "j": {"command": command, "cron": cron, "timeout": timeout}
            }
        }
    )
    return schedule_.jobs[0]


def at(text):
    return datetime.fromisoformat(text)


def test_a_run_records_its_outcome_and_output(fake_splent, tmp_path):
    store = FileStore(str(tmp_path / "state"))
    lines = []

    outcome = runner.run_job(_job("purge --all"), store, echo=lines.append)

    assert outcome["status"] == "ok" and outcome["exit"] == 0
    assert lines == ["ran feature:notes purge --all"]
    assert store.read()["jobs"]["notes.j"]["last"]["tail"] == lines


def test_a_failed_run_is_reported(fake_splent, tmp_path):
    store = FileStore(str(tmp_path / "state"))
    reported = []

    outcome = runner.run_job(
        _job("fail"), store, report=lambda job, out: reported.append((job.id, out))
    )

    assert outcome["status"] == "failed" and outcome["exit"] == 3
    assert [job_id for job_id, _ in reported] == ["notes.j"]


def test_a_run_past_its_timeout_is_stopped_and_reported(
    fake_splent, tmp_path, monkeypatch
):
    monkeypatch.setattr(runner, "GRACE", 1)
    store = FileStore(str(tmp_path / "state"))
    reported = []

    outcome = runner.run_job(
        _job("sleep", timeout=1), store, report=lambda job, out: reported.append(out)
    )

    assert outcome["status"] == "timeout" and outcome["exit"] is None
    assert reported and not store.running("notes.j")


def test_a_job_never_runs_twice_for_one_minute_nor_over_itself(fake_splent, tmp_path):
    store = FileStore(str(tmp_path / "state"))
    minute = at("2026-01-01T10:00")
    job = _job("purge")

    assert runner.run_job(job, store, minute=minute) is not None
    assert runner.run_job(job, store, minute=minute) is None

    claim = store.claim(job.id, "2026-01-01T10:01", 60)  # a run going on
    assert runner.run_job(job, store, minute=at("2026-01-01T10:01")) is None
    store.release(claim)


def test_one_leader_per_store(tmp_path):
    first = FileStore(str(tmp_path / "state"))
    second = FileStore(str(tmp_path / "state"))

    assert first.lead("a", 90)
    assert not second.lead("b", 90)
    first.resign()
    assert second.lead("b", 90)
    assert second.read()["leader"]["id"] == "b"


def test_the_leader_starts_what_came_due_since_its_last_look(fake_splent, tmp_path):
    jobs = build_schedule(
        {
            "splent_feature_notes": {
                "often": {"command": "purge", "cron": "*/5 * * * *"},
                "daily": {"command": "digest", "cron": "0 4 * * *"},
            }
        }
    )
    now = {"t": at("2026-01-01T09:59:30")}
    loop = runner.Scheduler(
        jobs, FileStore(str(tmp_path / "state")), clock=lambda: now["t"]
    )

    assert loop.tick() == []  # leads; 09:59 names neither
    now["t"] = at("2026-01-01T10:01:10")  # a look was missed: 10:00 is due
    assert [job.id for job in loop.tick()] == ["notes.often"]
    loop.wait_for_runs()
    now["t"] = at("2026-01-01T10:02:00")
    assert loop.tick() == []


def test_a_follower_starts_nothing(fake_splent, tmp_path):
    jobs = build_schedule(
        {"splent_feature_notes": {"often": {"command": "purge", "cron": "* * * * *"}}}
    )
    folder = str(tmp_path / "state")
    leader = runner.Scheduler(jobs, FileStore(folder))
    follower = runner.Scheduler(jobs, FileStore(folder))

    assert leader.store.lead(leader.identity, 90)
    assert follower.tick() == []


@pytest.mark.parametrize(
    "switch, profile, expected",
    [
        (None, "production", True),
        (None, "development", False),
        (None, "testing", False),
        ("on", "development", True),
        ("off", "production", False),
    ],
)
def test_the_scheduler_runs_in_production_unless_told(switch, profile, expected):
    environ = {} if switch is None else {"SPLENT_SCHEDULER": switch}
    assert schedule.enabled_for(profile, environ) is expected


def test_never_in_a_jobs_own_process():
    environ = {"SPLENT_SCHEDULER": "on", "SPLENT_SCHEDULED_JOB": "notes.purge"}
    assert schedule.enabled_for("production", environ) is False


def _app(declared, product=None, commands=None):
    app = Flask(__name__)
    app.config["TESTING"] = True
    app.extensions[schedule.DECLARED] = declared
    app.extensions[schedule.DECLARED_BY_PRODUCT] = product
    app.extensions["splent_feature_commands"] = commands or {}
    return app


class _Command:
    def __init__(self, name):
        self.name = name


def test_the_app_keeps_the_jobs_and_starts_with_its_first_request(monkeypatch):
    started = []
    monkeypatch.setenv("SPLENT_SCHEDULER", "on")
    monkeypatch.setattr(
        "splent_framework.managers.schedule_manager.start_once",
        lambda app: started.append(app),
    )
    app = _app(
        {"splent_feature_notes": {"purge": {"command": "purge", "cron": "@daily"}}},
        commands={"notes": [_Command("purge")]},
    )

    state = ScheduleManager.init_app(app, "production")

    assert [job.id for job in state.schedule.jobs] == ["notes.purge"]
    assert started == []
    app.test_client().get("/")
    assert started == [app]
    # The readiness probe, answered before any request hook, starts it too.
    from splent_framework.managers.health_manager import tell_readiness_listeners

    tell_readiness_listeners(app, [])
    assert started == [app, app]


def test_a_job_whose_command_is_missing_is_left_out_and_logged(caplog, monkeypatch):
    monkeypatch.delenv("SPLENT_SCHEDULER", raising=False)
    app = _app(
        {"splent_feature_notes": {"purge": {"command": "purge", "cron": "@daily"}}},
        commands={"notes": [_Command("digest")]},
    )

    state = ScheduleManager.init_app(app, "development")

    assert state.schedule.jobs == [] and state.enabled is False
    assert "not one of the feature's commands" in caplog.text


def test_describe_lists_next_and_last_runs(fake_splent, tmp_path, monkeypatch):
    monkeypatch.delenv("SPLENT_SCHEDULER", raising=False)
    app = _app(
        {"splent_feature_notes": {"purge": {"command": "purge", "cron": "0 4 * * *"}}},
        product={"notes.purge": "0 5 * * *"},
        commands={"notes": [_Command("purge")]},
    )
    app.config["SCHEDULE_DIR"] = str(tmp_path / "state")
    state = ScheduleManager.init_app(app, "testing")
    runner.run_job(state.schedule.jobs[0], state.store)

    shown = schedule.describe(app, now=at("2026-01-01T04:30"))

    (row,) = shown["jobs"]
    assert row["next"] == "2026-01-01T05:00"
    assert row["declared_cron"] == "0 4 * * *"
    assert row["last"]["status"] == "ok"
    assert shown["store"] == "file"


def test_the_redis_store_leads_and_claims_like_the_files():
    fakeredis = pytest.importorskip("fakeredis")
    pytest.importorskip("lupa")
    from splent_framework.schedule.store import RedisStore

    client = fakeredis.FakeRedis()
    first = RedisStore(client, "splent:schedule:hub")
    second = RedisStore(client, "splent:schedule:hub")

    assert first.lead("a", 90) and not second.lead("b", 90)
    claim = first.claim("notes.purge", "2026-01-01T10:00", 60)
    assert claim is not None and first.running("notes.purge")
    assert second.claim("notes.purge", "2026-01-01T10:01", 60) is None
    first.release(claim)
    assert second.claim("notes.purge", "2026-01-01T10:00", 60) is None  # same minute
    first.record("notes.purge", {"status": "ok"})
    assert second.read()["jobs"]["notes.purge"]["last"] == {"status": "ok"}
    assert second.read()["leader"]["id"] == "a"


def test_a_scheduler_thread_is_a_daemon(tmp_path):
    loop = runner.Scheduler(
        build_schedule({}), FileStore(str(tmp_path / "s")), tick=0.05
    )
    loop.start()
    assert loop._thread.daemon
    loop.stop()
    loop._thread.join(timeout=2)
    assert not loop._thread.is_alive()
    assert threading.active_count() >= 1
