"""The period things happen in, and until when each one can be done.

A feature names what it closes, from its ``init_feature``, and asks::

    register_deadline("submissions.send", _l("Handing in"))
    if not is_open("submissions.send"): ...

It does not know who sets the dates. The feature that keeps the periods of
the product (a course, an edition) registers itself with ``keep_periods``.
Without one nothing ever closes, and there is no period.

What belongs to a period keeps its id in ``period_id``, from
``current_period()``. With it, ``is_open(key, item)`` is also false for what is
of an earlier one, and a list shows ``period_shown()`` with a
``period_picker()`` in its page.

What a feature says of a period, its figures and its files, is in ``kept``:
``register_period_figure`` and ``register_period_content``.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime

from flask import current_app, request, url_for
from flask_babel import gettext as _

from markupsafe import Markup

from sqlalchemy import or_
from splent_framework.dates import format_datetime, utcnow
from splent_framework.periods.kept import (  # noqa: F401 - what a feature imports
    clear_period_kept,
    period_contents,
    period_figures,
    register_period_content,
    register_period_figure,
)
from splent_framework.site import local_today, site_timezone

_KEEPER = "splent_periods"
_KEY = re.compile(r"[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*")
_deadlines: dict[str, Deadline] = {}


@dataclass(frozen=True)
class Deadline:
    key: str
    label: object
    order: int = 100


def register_deadline(key: str, label, order: int = 100) -> None:
    """Name something that may close. ``key`` is ``feature.what``."""
    if not _KEY.fullmatch(key):
        raise ValueError(f"{key!r} is not the key of a deadline: feature.what")
    _deadlines[key] = Deadline(key, label, order)


def get_deadlines() -> list[Deadline]:
    return sorted(_deadlines.values(), key=lambda d: (d.order, d.key))


def clear_deadlines() -> None:
    """Forget them. For tests and process re-initialisation."""
    _deadlines.clear()


def keep_periods(keeper, app=None) -> None:
    """``keeper.current_id()`` is the period of today, None without one,
    ``keeper.closes_at(key)`` when something closes in it, in UTC, None when
    it does not, and ``keeper.names()`` every ``(id, name)``, the latest
    first. One per app."""
    (app or current_app).extensions[_KEEPER] = keeper


def current_period() -> int | None:
    keeper = current_app.extensions.get(_KEEPER)
    return keeper.current_id() if keeper else None


def closes_at(key: str) -> datetime | None:
    """When ``key`` closes, or closed. LookupError when nobody named it."""
    if key not in _deadlines:
        raise LookupError(f"{key!r} is no deadline: register_deadline it")
    keeper = current_app.extensions.get(_KEEPER)
    return keeper.closes_at(key) if keeper else None


def is_open(key: str, item=None) -> bool:
    """The closing moment itself is still open. For an ``item`` of another
    period it is closed, whatever its deadline says today."""
    closes = closes_at(key)
    if item is not None and item.period_id != current_period():
        return False
    return closes is None or utcnow() <= closes


def due_reminder(key: str, days: Iterable[int]) -> str | None:
    """Whether to remind today that ``key`` closes, some ``days`` before. It
    answers a word for the ``once`` of ``notify``, another one for each of the
    days and when the date changes."""
    closes = closes_at(key)
    if closes is None or closes < utcnow():
        return None
    day = closes.replace(tzinfo=UTC).astimezone(site_timezone()).date()
    left = (day - local_today()).days
    reached = [day for day in days if left <= day]
    return f"{key} {closes:%Y%m%d%H%M} {min(reached)}" if reached else None


def get_periods() -> list[tuple[int, str]]:
    """Every period as ``(id, name)``, the latest first."""
    keeper = current_app.extensions.get(_KEEPER)
    return list(keeper.names()) if keeper else []


def period_shown() -> int | None:
    """The period a list shows: the one asked for in ``?period=``, or the
    current one."""
    asked = request.args.get("period", type=int)
    return asked if asked in dict(get_periods()) else current_period()


def of_period(query, model, period_id: int | None):
    """``query`` with the ones of that period, and the ones of none, from
    before the product had periods. Every one in a product without them."""
    if not get_periods():
        return query
    return query.filter(or_(model.period_id == period_id, model.period_id.is_(None)))


def period_picker() -> Markup:
    """The menu to see another period of the same page. Empty while there is
    only one."""
    periods = get_periods()
    if len(periods) < 2:
        return Markup("")
    shown = period_shown()
    args = {**(request.view_args or {}), **request.args.to_dict(flat=False)}
    args.pop("page", None)
    items = Markup("").join(
        Markup('<li><a class="dropdown-item{}"{} href="{}">{}</a></li>').format(
            " active" if id == shown else "",
            Markup(' aria-current="true"') if id == shown else "",
            url_for(request.endpoint, **{**args, "period": id}),
            name,
        )
        for id, name in periods
    )
    return Markup(
        '<div class="dropdown"><button class="btn btn-outline-secondary '
        'dropdown-toggle" type="button" data-bs-toggle="dropdown" '
        'aria-expanded="false">{}</button><ul class="dropdown-menu">{}</ul></div>'
    ).format(dict(periods).get(shown, _("Period")), items)


def deadline_text(key: str) -> str:
    """``Until 30 Nov 2026, 20:00`` for a page, empty when it never closes."""
    closes = closes_at(key)
    if closes is None:
        return ""
    if is_open(key):
        return _("Until %(date)s", date=format_datetime(closes))
    return _("Closed since %(date)s", date=format_datetime(closes))
