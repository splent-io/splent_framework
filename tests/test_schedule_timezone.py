"""The jobs' clock: SCHEDULE_TIMEZONE, else the site's time zone, and a
job at a fixed time that runs once when daylight saving skips or repeats
its time (schedule/clock.py).

The cron expressions were read on the container's clock, UTC, so a product
could not say its nightly jobs run at night where it is.
"""

import sys
import textwrap
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from flask import Flask

from splent_framework import schedule
from splent_framework.managers.schedule_manager import ScheduleManager
from splent_framework.schedule import clock, runner
from splent_framework.schedule.cron import parse
from splent_framework.schedule.jobs import build_schedule
from splent_framework.schedule.store import FileStore

UTC = timezone.utc
MADRID = ZoneInfo("Europe/Madrid")
# 2026: clocks go forward on 29 March (02:00 → 03:00) and back on
# 25 October (03:00 → 02:00) in Madrid.
SPRING = datetime(2026, 3, 29, tzinfo=UTC)
AUTUMN = datetime(2026, 10, 25, tzinfo=UTC)


def _due_minutes(cron_text, day_start_utc, zone=MADRID, hours=6):
    """Every real minute of ``hours`` from ``day_start_utc`` the job is due
    at, as wall times on ``zone``."""
    cron = parse(cron_text)
    due = []
    minute = day_start_utc
    for _ in range(hours * 60):
        if clock.is_due(cron, minute, zone):
            local = minute.astimezone(zone)
            due.append((local.strftime("%H:%M"), local.fold))
        minute += timedelta(minutes=1)
    return due


# ── the zone ─────────────────────────────────────────────────────────────


def _app(config=None):
    app = Flask(__name__)
    app.config.update(config or {})
    return app


def test_schedule_timezone_names_the_jobs_clock(monkeypatch):
    monkeypatch.delenv("SCHEDULE_TIMEZONE", raising=False)
    zone, name = clock.zone_for(
        _app({"SCHEDULE_TIMEZONE": "America/New_York", "TIMEZONE": "Asia/Tokyo"})
    )
    assert name == "America/New_York" and zone == ZoneInfo("America/New_York")


def test_the_environment_names_it_too(monkeypatch):
    monkeypatch.setenv("SCHEDULE_TIMEZONE", "UTC")
    assert clock.zone_for(_app({"TIMEZONE": "Asia/Tokyo"}))[1] == "UTC"


def test_without_it_the_jobs_run_on_the_sites_time_zone(monkeypatch):
    monkeypatch.delenv("SCHEDULE_TIMEZONE", raising=False)
    assert clock.zone_for(_app({"TIMEZONE": "Asia/Tokyo"}))[1] == "Asia/Tokyo"


def test_a_name_nobody_knows_is_refused_with_how_to_write_one():
    with pytest.raises(clock.TimezoneError, match="IANA name"):
        clock.zone_named("Madrid")


def test_a_naive_time_is_a_time_on_the_zone():
    assert clock.as_utc(datetime(2026, 1, 1, 5, 10), MADRID) == datetime(
        2026, 1, 1, 4, 10, tzinfo=UTC
    )


def test_a_fixed_time_is_one_and_a_wildcard_is_not():
    assert parse("10 5 * * *").fixed_time
    assert parse("@daily").fixed_time
    assert not parse("0 * * * *").fixed_time
    assert not parse("*/15 3 * * *").fixed_time


# ── when a job is due ────────────────────────────────────────────────────


def test_a_nightly_job_runs_at_night_on_the_zone():
    # 05:10 in Madrid is 04:10 UTC in winter and 03:10 UTC in summer.
    cron = parse("10 5 * * *")
    assert clock.is_due(cron, datetime(2026, 1, 15, 4, 10, tzinfo=UTC), MADRID)
    assert not clock.is_due(cron, datetime(2026, 1, 15, 5, 10, tzinfo=UTC), MADRID)
    assert clock.is_due(cron, datetime(2026, 7, 15, 3, 10, tzinfo=UTC), MADRID)


def test_a_time_the_clock_skips_runs_once_right_after_the_jump():
    assert _due_minutes("30 2 * * *", SPRING) == [("03:00", 0)]


def test_a_time_the_clock_shows_twice_runs_the_first_time_only():
    assert _due_minutes("30 2 * * *", AUTUMN) == [("02:30", 0)]


def test_a_job_on_every_hour_follows_the_real_hours():
    # No 02:30 on the spring day; both 02:30 on the autumn one.
    assert _due_minutes("30 * * * *", SPRING, hours=3) == [
        ("01:30", 0),
        ("03:30", 0),
        ("04:30", 0),
    ]
    assert _due_minutes("30 * * * *", AUTUMN, hours=3) == [
        ("02:30", 0),
        ("02:30", 1),
        ("03:30", 0),
    ]


def test_utc_has_no_jump_nor_repeat():
    assert _due_minutes("30 2 * * *", SPRING, zone=UTC) == [("02:30", 0)]


def test_the_repeated_hour_has_keys_of_its_own():
    first = datetime(2026, 10, 25, 0, 30, tzinfo=UTC)  # 02:30 CEST
    second = datetime(2026, 10, 25, 1, 30, tzinfo=UTC)  # 02:30 CET
    assert runner.minute_key(first) != runner.minute_key(second)


# ── the next run ─────────────────────────────────────────────────────────


def test_the_next_run_of_a_skipped_time_is_right_after_the_jump():
    shown = clock.next_run(
        parse("30 2 * * *"), datetime(2026, 3, 28, 23, 0, tzinfo=UTC), MADRID
    )
    assert shown.replace(tzinfo=None) == datetime(2026, 3, 29, 3, 0)


def test_the_next_run_after_the_first_pass_of_a_repeated_time_is_tomorrow():
    after_first = datetime(2026, 10, 25, 0, 45, tzinfo=UTC)  # 02:45 CEST
    shown = clock.next_run(parse("30 2 * * *"), after_first, MADRID)
    assert shown.replace(tzinfo=None) == datetime(2026, 10, 26, 2, 30)


def test_an_hourly_job_has_its_second_pass_in_the_repeated_hour():
    after_first = datetime(2026, 10, 25, 0, 45, tzinfo=UTC)  # 02:45 CEST
    shown = clock.next_run(parse("30 * * * *"), after_first, MADRID)
    assert shown.astimezone(UTC) == datetime(2026, 10, 25, 1, 30, tzinfo=UTC)
    assert shown.fold == 1


# ── the loop and the app ─────────────────────────────────────────────────


@pytest.fixture
def fake_splent(tmp_path, monkeypatch):
    script = tmp_path / "splent.py"
    script.write_text(textwrap.dedent("import sys\nsys.exit(0)\n"))
    monkeypatch.setattr(runner, "splent_command", lambda: [sys.executable, str(script)])


def test_the_loop_reads_the_cron_on_its_zone(fake_splent, tmp_path):
    jobs = build_schedule(
        {"splent_feature_notes": {"night": {"command": "digest", "cron": "10 5 * * *"}}}
    )
    now = {"t": datetime(2026, 1, 15, 4, 9, 30, tzinfo=UTC)}
    loop = runner.Scheduler(
        jobs, FileStore(str(tmp_path / "s")), clock=lambda: now["t"], zone=MADRID
    )

    assert loop.tick() == []
    now["t"] = datetime(2026, 1, 15, 4, 10, 5, tzinfo=UTC)  # 05:10 in Madrid
    assert [job.id for job in loop.tick()] == ["notes.night"]
    loop.wait_for_runs()


class _Command:
    def __init__(self, name):
        self.name = name


def _schedule_app(config):
    app = Flask(__name__)
    app.config["TESTING"] = True
    app.config.update(config)
    app.extensions[schedule.DECLARED] = {
        "splent_feature_notes": {"purge": {"command": "purge", "cron": "30 2 * * *"}}
    }
    app.extensions[schedule.DECLARED_BY_PRODUCT] = None
    app.extensions["splent_feature_commands"] = {"notes": [_Command("purge")]}
    return app


def test_list_shows_the_zone_and_the_next_run_on_it(tmp_path, monkeypatch):
    monkeypatch.delenv("SCHEDULE_TIMEZONE", raising=False)
    app = _schedule_app(
        {"SCHEDULE_TIMEZONE": "Europe/Madrid", "SCHEDULE_DIR": str(tmp_path)}
    )
    ScheduleManager.init_app(app, "testing")

    shown = schedule.describe(app, now=datetime(2026, 3, 28, 23, 0, tzinfo=UTC))

    assert shown["timezone"] == "Europe/Madrid"
    assert shown["jobs"][0]["next"] == "2026-03-29T03:00"


def test_an_unknown_zone_is_logged_and_the_jobs_run_on_utc(
    tmp_path, monkeypatch, caplog
):
    monkeypatch.delenv("SCHEDULE_TIMEZONE", raising=False)
    app = _schedule_app({"SCHEDULE_TIMEZONE": "Madrid", "SCHEDULE_DIR": str(tmp_path)})

    state = ScheduleManager.init_app(app, "testing")

    assert state.zone_name == "UTC" and state.zone is clock.UTC
    assert "SCHEDULE_TIMEZONE" in caplog.text and "IANA name" in caplog.text


def test_a_next_run_days_away_is_reckoned_on_the_wall_clock():
    # Monthly, on the 1st at 05:10 Madrid: 04:10 UTC in November (CET).
    shown = clock.next_run(
        parse("10 5 1 * *"), datetime(2026, 10, 2, 12, 0, tzinfo=UTC), MADRID
    )
    assert shown.astimezone(UTC) == datetime(2026, 11, 1, 4, 10, tzinfo=UTC)
