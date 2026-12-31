"""The dates of somebody, without knowing which feature has them.

A feature gives those that a person may see, from a moment on::

    register_moments("meetings", lambda user, since: [
        Moment("meeting-3", "Kick-off", starts_at, location="Room 2", url=url),
    ])

and ``moments_of(user, since)`` gives everybody's, the soonest first.
``as_calendar`` writes them as an iCalendar file, which a calendar opens or
follows.

Times are UTC and naive, as ``utcnow()`` gives them. One kept on the wall of
the site goes through ``from_wall``.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, timezone
from urllib.parse import urlsplit

from splent_framework.dates import from_field, utcnow

#: How often a calendar should look again.
REFRESH = "PT1H"

_moments: dict[str, Callable] = {}


@dataclass(frozen=True)
class Moment:
    #: The same each time, and of no other: a calendar tells it by this.
    ref: str
    title: str
    starts_at: datetime
    ends_at: datetime | None = None
    location: str = ""
    #: Whole, with the site's address: ``external_url_for``.
    url: str | None = None


def register_moments(key: str, moments: Callable) -> None:
    """``moments(user, since)`` gives those of a person that are not over
    at ``since``."""
    _moments[key] = moments


def clear_moments() -> None:
    _moments.clear()


def moments_of(user, since: datetime) -> list[Moment]:
    found = [m for moments in _moments.values() for m in moments(user, since)]
    return sorted(found, key=lambda m: (m.starts_at, m.title.casefold()))


def from_wall(value: datetime | None) -> datetime | None:
    """The time on the wall of the site, in UTC."""
    return value and from_field(value.isoformat(timespec="minutes"))


def as_calendar(name: str, moments: Iterable[Moment], address: str) -> str:
    """The iCalendar file. ``address`` is the site's, which tells its dates
    from those of another."""
    host = urlsplit(address).hostname or "localhost"
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//SPLENT//Calendar//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{_text(name)}",
        f"REFRESH-INTERVAL;VALUE=DURATION:{REFRESH}",
        f"X-PUBLISHED-TTL:{REFRESH}",
    ]
    for moment in moments:
        lines += [
            "BEGIN:VEVENT",
            f"UID:{_text(moment.ref)}@{host}",
            f"DTSTAMP:{_instant(utcnow())}",
            f"DTSTART:{_instant(moment.starts_at)}",
        ]
        if moment.ends_at and moment.ends_at > moment.starts_at:
            lines.append(f"DTEND:{_instant(moment.ends_at)}")
        lines.append(f"SUMMARY:{_text(moment.title)}")
        if moment.location:
            lines.append(f"LOCATION:{_text(moment.location)}")
        if moment.url:
            lines.append(f"URL:{_one_line(moment.url)}")
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    return "".join(f"{_folded(line)}\r\n" for line in lines)


def _instant(value: datetime) -> str:
    if value.tzinfo:
        value = value.astimezone(timezone.utc)
    return value.strftime("%Y%m%dT%H%M%SZ")


def _one_line(value) -> str:
    """Nothing of what somebody wrote starts a line of its own."""
    return re.sub(r"[\x00-\x1f\x7f]+", " ", str(value))


def _text(value) -> str:
    value = str(value).replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
    return _one_line(re.sub(r"\r\n?|\n", r"\\n", value))


def _folded(line: str) -> str:
    """At most 75 bytes in each line, without cutting a letter."""
    parts, size = [""], 0
    for letter in line:
        weight = len(letter.encode())
        if size + weight > 74:
            parts.append("")
            size = 0
        parts[-1] += letter
        size += weight
    return "\r\n ".join(parts)
