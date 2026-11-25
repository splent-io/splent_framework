"""The cron expressions of the jobs features declare (schedule/cron.py)."""

from datetime import datetime

import pytest

from splent_framework.schedule.cron import CronError, parse


def at(text):
    return datetime.fromisoformat(text)


@pytest.mark.parametrize(
    "expression, now, expected",
    [
        ("*/15 * * * *", "2026-01-01T10:07", "2026-01-01T10:15"),
        ("*/15 * * * *", "2026-01-01T10:45", "2026-01-01T11:00"),
        ("15 3 * * *", "2026-01-01T03:15", "2026-01-02T03:15"),
        ("15 3 * * *", "2026-01-01T03:14", "2026-01-01T03:15"),
        ("0 * * * *", "2026-12-31T23:59", "2027-01-01T00:00"),
        ("50 3 * * 0", "2026-11-25T12:00", "2026-11-29T03:50"),  # a Sunday
        ("50 3 * * 7", "2026-11-25T12:00", "2026-11-29T03:50"),  # 7 is Sunday too
        ("0 9 * * mon-fri", "2026-11-28T10:00", "2026-11-30T09:00"),
        ("0 0 29 feb *", "2026-03-01T00:00", "2028-02-29T00:00"),
        ("0 0 1 jan,jul *", "2026-02-01T00:00", "2026-07-01T00:00"),
        ("@daily", "2026-01-01T00:00", "2026-01-02T00:00"),
        ("5-10/5 1 * * *", "2026-01-01T01:05", "2026-01-01T01:10"),
    ],
)
def test_the_next_run(expression, now, expected):
    assert parse(expression).next_after(at(now)) == at(expected)


def test_both_day_fields_restricted_run_on_either():
    # The 1st of the month or any Monday, as cron reads it.
    cron = parse("0 0 1 * mon")
    assert cron.matches(at("2026-12-01T00:00"))  # a Tuesday, the 1st
    assert cron.matches(at("2026-12-07T00:00"))  # a Monday
    assert not cron.matches(at("2026-12-08T00:00"))


@pytest.mark.parametrize(
    "expression, says",
    [
        ("* * * *", "has 4 field"),
        ("60 * * * *", "goes from 0 to 59"),
        ("* * * 13 *", "goes from 1 to 12"),
        ("*/0 * * * *", "1 or more"),
        ("10-5 * * * *", "backwards"),
        ("x * * * *", "is not a value"),
        ("0 0 31 feb *", "no month"),
        ("", "five fields"),
    ],
)
def test_an_expression_that_cannot_be_used_says_why(expression, says):
    with pytest.raises(CronError, match=says):
        parse(expression)
