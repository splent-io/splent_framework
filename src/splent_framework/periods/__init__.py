"""The period things happen in, and until when each one can be done.

A feature names what it closes, from its ``init_feature``, and asks::

    register_deadline("submissions.send", _l("Handing in"))
    if not is_open("submissions.send"): ...

It does not know who sets the dates. The feature that keeps the periods of
the product (a course, an edition) registers itself with ``keep_periods``.
Without one nothing ever closes, and there is no period.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime

from flask import current_app
from flask_babel import gettext as _

from splent_framework.dates import format_datetime, utcnow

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
    """``keeper.current_id()`` is the period of today, None without one, and
    ``keeper.closes_at(key)`` when something closes in it, in UTC, None when
    it does not. One per app."""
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


def is_open(key: str) -> bool:
    """The closing moment itself is still open."""
    closes = closes_at(key)
    return closes is None or utcnow() <= closes


def deadline_text(key: str) -> str:
    """``Until 30 Nov 2026, 20:00`` for a page, empty when it never closes."""
    closes = closes_at(key)
    if closes is None:
        return ""
    if is_open(key):
        return _("Until %(date)s", date=format_datetime(closes))
    return _("Closed since %(date)s", date=format_datetime(closes))
