"""Cron expressions of five fields, the times of a scheduled job.

::

    minute  hour  day-of-month  month  day-of-week

A field is ``*``, a number, a range ``a-b``, a step ``*/n`` or ``a-b/n``,
or a list of those separated by commas. Months and days of the week may
also be written by their English three-letter names (``jan``, ``mon``), and
day of week 0 and 7 are both Sunday. When both day fields are restricted, a
day that matches either one runs, as cron does. ``@hourly``, ``@daily``
(``@midnight``), ``@weekly``, ``@monthly`` and ``@yearly`` (``@annually``)
stand for their usual expressions.

The expression names wall-clock times; ``clock.py`` reads them on the
product's time zone (SCHEDULE_TIMEZONE, else the site's).
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import datetime, timedelta

ALIASES = {
    "@hourly": "0 * * * *",
    "@daily": "0 0 * * *",
    "@midnight": "0 0 * * *",
    "@weekly": "0 0 * * 0",
    "@monthly": "0 0 1 * *",
    "@yearly": "0 0 1 1 *",
    "@annually": "0 0 1 1 *",
}

MONTHS = {
    name: number
    for number, name in enumerate(
        ("jan", "feb", "mar", "apr", "may", "jun")
        + ("jul", "aug", "sep", "oct", "nov", "dec"),
        start=1,
    )
}
WEEKDAYS = {
    name: number
    for number, name in enumerate(("sun", "mon", "tue", "wed", "thu", "fri", "sat"))
}

# name, lowest, highest, names
_FIELDS = (
    ("minute", 0, 59, {}),
    ("hour", 0, 23, {}),
    ("day of month", 1, 31, {}),
    ("month", 1, 12, MONTHS),
    ("day of week", 0, 7, WEEKDAYS),
)

# A year and a day, leap years included: an expression that matches no
# minute in that span never matches (parse refuses those up front).
_HORIZON = timedelta(days=366 * 4 + 1)


class CronError(ValueError):
    """A cron expression that cannot be used, with the reason."""


@dataclass(frozen=True)
class Cron:
    """A parsed expression. ``text`` is what was written."""

    text: str
    minutes: frozenset
    hours: frozenset
    days: frozenset
    months: frozenset
    weekdays: frozenset  # 0 is Sunday; 7 is folded into 0
    days_restricted: bool
    weekdays_restricted: bool
    #: Neither the minute nor the hour field starts with ``*``: a time of
    #: day, which runs once when daylight saving skips or repeats it.
    fixed_time: bool = False

    def matches(self, when: datetime) -> bool:
        """Whether the minute of ``when`` is one the expression names."""
        return (
            when.minute in self.minutes
            and when.hour in self.hours
            and when.month in self.months
            and self._day_matches(when)
        )

    def _day_matches(self, when: datetime) -> bool:
        day = when.day in self.days
        weekday = (when.isoweekday() % 7) in self.weekdays
        if self.days_restricted and self.weekdays_restricted:
            return day or weekday
        return day and weekday

    def next_after(self, when: datetime) -> datetime:
        """The first minute strictly after ``when`` the expression names."""
        current = when.replace(second=0, microsecond=0) + timedelta(minutes=1)
        limit = current + _HORIZON
        while current < limit:
            if current.month not in self.months:
                year = current.year + (current.month == 12)
                month = current.month % 12 + 1
                current = current.replace(
                    year=year, month=month, day=1, hour=0, minute=0
                )
                continue
            if not self._day_matches(current):
                current = (current + timedelta(days=1)).replace(hour=0, minute=0)
                continue
            if current.hour not in self.hours:
                current = (current + timedelta(hours=1)).replace(minute=0)
                continue
            if current.minute not in self.minutes:
                current += timedelta(minutes=1)
                continue
            return current
        raise CronError(f"{self.text!r} names no minute in four years.")


def parse(text: str) -> Cron:
    """The expression ``text``, or CronError saying what is wrong with it."""
    if not isinstance(text, str) or not text.strip():
        raise CronError("A cron expression is a string of five fields.")
    written = text.strip()
    expanded = ALIASES.get(written.lower(), written)
    parts = expanded.split()
    if len(parts) != 5:
        raise CronError(
            f"{written!r} has {len(parts)} field(s); a cron expression has five: "
            "minute, hour, day of month, month and day of week."
        )
    values = [
        _field(part, name, low, high, names)
        for part, (name, low, high, names) in zip(parts, _FIELDS)
    ]
    weekdays = frozenset(0 if day == 7 else day for day in values[4])
    cron = Cron(
        text=written,
        minutes=values[0],
        hours=values[1],
        days=values[2],
        months=values[3],
        weekdays=weekdays,
        days_restricted=parts[2] != "*",
        weekdays_restricted=parts[4] != "*",
        fixed_time=not parts[0].startswith("*") and not parts[1].startswith("*"),
    )
    if not cron.weekdays_restricted and not _some_day_exists(cron):
        raise CronError(f"{written!r} names a day no month of those has.")
    return cron


def _field(part: str, name: str, low: int, high: int, names: dict) -> frozenset:
    found: set[int] = set()
    for item in part.split(","):
        if not item:
            raise CronError(f"The {name} field {part!r} has an empty item.")
        found.update(_item(item, name, low, high, names))
    return frozenset(found)


def _item(item: str, name: str, low: int, high: int, names: dict) -> range:
    span, _, step_text = item.partition("/")
    step = 1
    if step_text:
        step = _number(step_text, name)
        if step < 1:
            raise CronError(
                f"The step of the {name} field ({item!r}) must be 1 or more."
            )
    if span == "*":
        start, end = low, high
    elif "-" in span:
        first, _, last = span.partition("-")
        start, end = _value(first, name, names), _value(last, name, names)
    else:
        start = _value(span, name, names)
        end = high if step_text else start
    for value in (start, end):
        if not low <= value <= high:
            raise CronError(f"The {name} field ({item!r}) goes from {low} to {high}.")
    if start > end:
        raise CronError(f"The range of the {name} field ({item!r}) runs backwards.")
    return range(start, end + 1, step)


def _value(text: str, name: str, names: dict) -> int:
    key = text.strip().lower()
    if key in names:
        return names[key]
    return _number(text, name)


def _number(text: str, name: str) -> int:
    if not text.strip().isdigit():
        raise CronError(f"{text!r} is not a value of the {name} field.")
    return int(text)


def _some_day_exists(cron: Cron) -> bool:
    """Whether some month the expression names has some day it names."""
    for month in cron.months:
        longest = calendar.monthrange(2024, month)[1]  # a leap year
        if any(day <= longest for day in cron.days):
            return True
    return False
