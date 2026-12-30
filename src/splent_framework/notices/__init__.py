"""Telling people what happened, whoever carries it to them.

A feature names what it tells, from its ``init_feature``, and tells it before
it commits, so that the notice and what it is about are kept together::

    register_notice(
        "essays.marked",
        _l("One of my essays is marked"),
        text=lambda data: _("%(title)s is marked", title=data["title"]),
        url=lambda data: url_for("essays.show", id=data["id"]),
    )
    notify("essays.marked", [essay.author_id], by=user, id=essay.id, title=essay.title)

``data`` is kept as JSON and put into words when it is read, in the language
of whoever reads it. The feature that keeps the notices registers itself with
``keep_notices``. Without one, ``notify`` does nothing.

A feature that takes them somewhere else (mail, a chat) is a
``NoticeChannel``. What is told because time goes by, such as a date that
comes near, goes in a ``register_reminder``, which runs once a day.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from flask import current_app

__all__ = [
    "Notice",
    "NoticeChannel",
    "clear_notices",
    "get_channels",
    "get_notice",
    "get_notices",
    "keep_notices",
    "notify",
    "register_notice",
    "register_notice_channel",
    "register_reminder",
    "run_reminders",
]

logger = logging.getLogger(__name__)

_KEEPER = "splent_notices"
_KEY = re.compile(r"[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*")


@dataclass(frozen=True)
class Notice:
    key: str
    #: What it is about, where each person chooses how to hear of it.
    label: object
    text: Callable[[dict], str]
    url: Callable[[dict], str | None]
    order: int = 100
    #: Whether somebody may ever be told it, to choose how.
    concerns: Callable[[object], bool] = lambda user: True


@dataclass(frozen=True)
class NoticeChannel:
    """``send(user, subject, items)`` takes ``(text, url)`` pairs to somebody,
    and raises when it cannot. ``reaches(user)`` says whether it can at all."""

    key: str
    label: object
    send: Callable
    reaches: Callable[[object], bool] = lambda user: True
    order: int = 100


_notices: dict[str, Notice] = {}
_channels: dict[str, NoticeChannel] = {}
_reminders: dict[str, Callable] = {}


def register_notice(
    key: str,
    label,
    text: Callable,
    url: Callable | None = None,
    order: int = 100,
    concerns: Callable | None = None,
) -> None:
    """Name something people are told. ``key`` is ``feature.what``.
    ``concerns(user)`` leaves it out of what the others choose about."""
    if not _KEY.fullmatch(key):
        raise ValueError(f"{key!r} is not the key of a notice: feature.what")
    _notices[key] = Notice(
        key,
        label,
        text,
        url or (lambda data: None),
        order,
        concerns or (lambda user: True),
    )


def get_notices() -> list[Notice]:
    return sorted(_notices.values(), key=lambda n: (n.order, n.key))


def get_notice(key: str) -> Notice | None:
    """None for one of a feature the product no longer has."""
    return _notices.get(key)


def register_notice_channel(channel: NoticeChannel) -> None:
    _channels[channel.key] = channel


def get_channels() -> list[NoticeChannel]:
    return sorted(_channels.values(), key=lambda c: (c.order, c.key))


def keep_notices(take: Callable, app=None) -> None:
    """``take(key, user_ids, data, once)`` keeps them in the session of the
    caller, who commits. One per app."""
    (app or current_app).extensions[_KEEPER] = take


def notify(
    key: str, user_ids: Iterable[int], *, by=None, once: str | None = None, **data
) -> None:
    """Tell some accounts, but never ``by``, who did it. Call it before the
    commit. With ``once``, whoever was told with the same word is not told
    again. LookupError when nobody named ``key``."""
    if key not in _notices:
        raise LookupError(f"{key!r} is no notice: register_notice it")
    take = current_app.extensions.get(_KEEPER)
    whose = set(user_ids) - {getattr(by, "id", by), None}
    if take is not None and whose:
        take(key, whose, data, once)


def register_reminder(key: str, run: Callable[[], None]) -> None:
    """``run()`` looks at the day and tells what is due, with ``notify`` and
    its ``once``."""
    _reminders[key] = run


def run_reminders() -> int:
    """Run every one, for the feature that keeps the notices. One that fails
    is logged and leaves the rest. How many failed."""
    from splent_framework.db import db

    failed = 0
    for key, run in sorted(_reminders.items()):
        try:
            run()
            db.session.commit()
        except Exception:
            db.session.rollback()
            logger.exception("the reminder %r failed", key)
            failed += 1
    return failed


def clear_notices() -> None:
    """Forget them. For tests and process re-initialisation."""
    _notices.clear()
    _channels.clear()
    _reminders.clear()
