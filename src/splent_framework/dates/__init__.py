"""Dates as a person reads them, the same way on every page.

Three Jinja filters, in the language of the page and the product's time
zone (BABEL_DEFAULT_TIMEZONE, which is TIMEZONE unless the product sets it
apart; a naive datetime is read as UTC):

    {{ dataset.created_at | date }}        Oct 21, 2026     (es: 21 oct 2026)
    {{ event.starts_at | datetime }}       Oct 21, 2026, 10:47 AM
    {{ dataset.updated_at | time_tag }}    <time datetime="2026-10-21T10:47:00Z"
                                                 title="...">Oct 21, 2026</time>

time_tag writes the machine-readable instant in datetime and the full date
and time in title, which shows on hover; with_time=True shows the time too.
A form asks for a moment with ``<input type="datetime-local">``, which sends
the time on the reader's wall and no zone. ``from_field`` turns what it sent
into the naive UTC a column keeps, and the ``datetime_field`` filter writes
the column back into the field:

    <input type="datetime-local" name="closes_at"
           value="{{ survey.closes_at | datetime_field }}">

    survey.closes_at = from_field(request.form.get("closes_at"))

``utcnow`` is now as those columns keep it, naive UTC:

    created_at = db.Column(db.DateTime, default=utcnow)

An empty value gives "". Outside an app with Babel (a script, a test without
the locale manager) the same patterns are written in English.
"""

from __future__ import annotations

from datetime import date, datetime, timezone

from flask import current_app, has_app_context
from markupsafe import Markup, escape

from splent_framework.site import site_timezone

#: The skeleton of the day (CLDR), which Babel orders and spells for each
#: language; the time is the language's short one, 12 or 24 hours.
DATE_SKELETON = "yMMMd"
DATETIME_SKELETON = "yMMMd, short time"

_FALLBACK = {DATE_SKELETON: "%d %b %Y", DATETIME_SKELETON: "%d %b %Y, %H:%M"}


def utcnow() -> datetime:
    """Now, in UTC and without the zone, the way a DateTime column gives it
    back, so the two compare."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _babel_ready() -> bool:
    return has_app_context() and "babel" in current_app.extensions


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def _format(value, skeleton: str) -> str:
    if not value:
        return ""
    if not _babel_ready():
        return value.strftime(_FALLBACK[skeleton])
    from babel.dates import format_skeleton, format_time
    from flask_babel import get_locale, to_user_timezone

    if isinstance(value, datetime):
        value = to_user_timezone(_as_utc(value))
    elif not isinstance(value, date):
        return str(value)
    locale = get_locale()
    day = format_skeleton(DATE_SKELETON, value, locale=locale)
    if skeleton == DATE_SKELETON:
        return day
    # The language's way of joining a day and a time ("{1}, {0}").
    time = format_time(value, "short", locale=locale)
    return locale.datetime_formats["medium"].format(time, day)


def format_date(value) -> str:
    """The day of ``value``, a date or a datetime: "Oct 21, 2026"."""
    return _format(value, DATE_SKELETON)


def format_datetime(value) -> str:
    """The day and the time of ``value``: "Oct 21, 2026, 10:47 AM"."""
    return _format(value, DATETIME_SKELETON)


def _full(value) -> str:
    if not _babel_ready():
        return value.strftime(
            "%d %B %Y, %H:%M UTC" if isinstance(value, datetime) else "%d %B %Y"
        )
    from flask_babel import format_date as babel_date
    from flask_babel import format_datetime as babel_datetime

    if isinstance(value, datetime):
        return babel_datetime(_as_utc(value), "long")
    return babel_date(value, "long")


def time_tag(value, with_time: bool = False) -> Markup:
    """``value`` in a <time> element: the day (and the time, with_time) as
    text, the instant for machines, the full date and time on hover."""
    if not value:
        return Markup("")
    if isinstance(value, datetime):
        machine = _as_utc(value).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    else:
        machine = value.isoformat()
    text = format_datetime(value) if with_time else format_date(value)
    return Markup('<time datetime="{}" title="{}">{}</time>').format(
        machine, escape(_full(value)), text
    )


def from_field(text: str | None) -> datetime | None:
    """What a datetime-local field sent, the site's wall clock, as naive UTC.

    None for a field left empty, and ValueError for what is not a moment: a
    browser sends none, and taking it for "now" would publish at once what
    was to wait.
    """
    text = (text or "").strip()
    if not text:
        return None
    moment = datetime.fromisoformat(text)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=site_timezone())
    try:
        return moment.astimezone(timezone.utc).replace(tzinfo=None)
    except OverflowError as exc:
        raise ValueError(f"{text!r} is out of the calendar") from exc


def to_field(value: datetime | None) -> str:
    """``value``, naive UTC, as a datetime-local field takes it."""
    if not value:
        return ""
    return _as_utc(value).astimezone(site_timezone()).strftime("%Y-%m-%dT%H:%M")
