"""When a job is due, on the product's clock.

A cron expression names wall-clock minutes. The loop counts real minutes
(in UTC, which never skips nor repeats one) and reads each on the clock of
the product's time zone: ``SCHEDULE_TIMEZONE`` when the product sets one,
otherwise the site's own (``TIMEZONE``, see ``splent_framework.site``).

Where that clock changes for daylight saving, a job at a fixed time (no
``*`` in its minute or hour field) runs once all the same, as cron does:

- when the clock jumps forward, a time it skips (02:30 on the day 02:00
  becomes 03:00) runs at the first minute after the jump;
- when the clock goes back, a time it shows twice runs the first time only.

A job with ``*`` in its minute or hour field follows the real minutes: it
has no run in the skipped hour and runs in both of the repeated one.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone, tzinfo
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

UTC = timezone.utc
MINUTE = timedelta(minutes=1)

#: The variable that names the time zone of the jobs' cron expressions.
VARIABLE = "SCHEDULE_TIMEZONE"


class TimezoneError(ValueError):
    """A time zone name the system does not know."""


def zone_named(name: str) -> tzinfo:
    """The time zone ``name`` (an IANA name such as ``Europe/Madrid``)."""
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        raise TimezoneError(
            f"{name!r} is not a time zone this system knows: write an IANA "
            "name, such as Europe/Madrid, America/New_York or UTC."
        ) from None


def zone_for(app) -> tuple[tzinfo, str]:
    """The zone the product's jobs run on, with its name: SCHEDULE_TIMEZONE,
    else the site's time zone. TimezoneError for a name nobody knows."""
    name = str(app.config.get(VARIABLE) or os.getenv("SCHEDULE_TIMEZONE") or "").strip()
    if name:
        return zone_named(name), name
    from splent_framework.site import site_timezone

    zone = site_timezone(app)
    return zone, getattr(zone, "key", str(zone))


def as_utc(when: datetime, zone: tzinfo) -> datetime:
    """``when`` as an aware UTC time; a naive one is a time on ``zone``."""
    if when.tzinfo is None:
        when = when.replace(tzinfo=zone)
    return when.astimezone(UTC)


def wall(when: datetime, zone: tzinfo) -> datetime:
    """The naive wall-clock time ``zone`` shows at the instant ``when``."""
    return when.astimezone(zone).replace(tzinfo=None)


def skipped_before(minute: datetime, zone: tzinfo) -> list[datetime]:
    """The wall-clock minutes ``zone`` jumped over right before the real
    ``minute``: none, but on the minute a jump forward lands on."""
    previous = wall(minute - MINUTE, zone)
    current = wall(minute, zone)
    skipped = []
    shown = previous + MINUTE
    while shown < current:
        skipped.append(shown)
        shown += MINUTE
    return skipped


def is_due(cron, minute: datetime, zone: tzinfo) -> bool:
    """Whether ``cron`` names the real ``minute`` (aware) on ``zone``."""
    local = minute.astimezone(zone)
    if cron.matches(local.replace(tzinfo=None)):
        # The second time a repeated wall time comes round: a job at a
        # fixed time ran the first time.
        if not (cron.fixed_time and local.fold):
            return True
    if cron.fixed_time:
        return any(cron.matches(shown) for shown in skipped_before(minute, zone))
    return False


def _instant(shown: datetime, zone: tzinfo) -> datetime | None:
    """The first real instant ``zone`` shows the wall time ``shown`` at, or
    None when the clock skips it."""
    instant = shown.replace(tzinfo=zone, fold=0).astimezone(UTC)
    return instant if wall(instant, zone) == shown else None


def _after_the_jump(shown: datetime, zone: tzinfo) -> datetime:
    """The first real minute whose wall time comes after a skipped ``shown``."""
    instant = shown.replace(tzinfo=zone, fold=0).astimezone(UTC)
    while wall(instant - MINUTE, zone) > shown:
        instant -= MINUTE
    return instant


#: Real minutes ``next_run`` walks before it reckons on the wall clock.
SCAN = 2 * 24 * 60


def next_run(cron, after: datetime, zone: tzinfo) -> datetime:
    """The first real minute strictly after ``after`` (aware) that ``cron``
    is due at on ``zone``, as an aware time on ``zone``.

    The next two days are walked minute by minute with ``is_due``, the very
    rule the loop follows, so a skipped or a repeated hour reads as it will
    run. A run further off is reckoned from the wall clock."""
    minute = after.astimezone(UTC).replace(second=0, microsecond=0) + MINUTE
    for _ in range(SCAN):
        if is_due(cron, minute, zone):
            return minute.astimezone(zone)
        minute += MINUTE
    candidate = cron.next_after(wall(minute - MINUTE, zone))
    # Every minute of a skipped hour may be a candidate before one is due.
    for _ in range(2 * 24 * 60):
        instant = _instant(candidate, zone)
        if instant is not None:
            return instant.astimezone(zone)
        if cron.fixed_time:
            return _after_the_jump(candidate, zone).astimezone(zone)
        candidate = cron.next_after(candidate)
    return candidate.replace(tzinfo=zone)
