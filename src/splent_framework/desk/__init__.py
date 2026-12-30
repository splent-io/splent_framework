"""What whoever runs the product sees first: what waits for them and how it
goes.

Each feature says its own, and the panel draws them without knowing any::

    register_desk_item(
        "review",
        _l("To review"),
        lambda: len(service.waiting_for(current_user)),
        "review.index",
        pending=True,
    )

A pending one shows while its number is not 0. The others are figures, a
number or a few words, and always show. One whose value is None does not, and
neither does one whose screen the account cannot open.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass

from flask import current_app, url_for

from splent_framework.decorators.decorators import has_role, required_roles

__all__ = ["DeskItem", "clear_desk", "desk_items", "register_desk_item"]

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class DeskItem:
    key: str
    label: object
    #: Asked each time the desk is drawn.
    value: Callable
    #: The screen it leads to, one without arguments.
    endpoint: str
    pending: bool = False
    order: int = 100


_items: dict[str, DeskItem] = {}


def register_desk_item(
    key: str,
    label,
    value: Callable,
    endpoint: str,
    *,
    pending: bool = False,
    order: int = 100,
) -> None:
    """Another one with the same ``key`` takes its place."""
    _items[key] = DeskItem(key, label, value, endpoint, pending, order)


def desk_items(pending: bool) -> list[dict]:
    """The ones the signed-in account sees, as ``label``, ``value`` and
    ``url``."""
    items = [item for item in _items.values() if item.pending is pending]
    drawn = []
    for item in sorted(items, key=lambda item: (item.order, item.key)):
        if not _opens(item.endpoint):
            continue
        value = _value(item)
        if value is None or (pending and not value):
            continue
        drawn.append(
            {
                "label": str(item.label),
                "value": value,
                "url": url_for(item.endpoint),
            }
        )
    return drawn


def clear_desk() -> None:
    """Forget them. For tests and process re-initialisation."""
    _items.clear()


def _opens(endpoint: str) -> bool:
    view = current_app.view_functions.get(endpoint)
    if view is None:
        return False
    roles = required_roles(view)
    return roles is None or has_role(*roles, endpoint=endpoint)


def _value(item: DeskItem):
    try:
        return item.value()
    except Exception:
        # One feature that fails must not take the whole desk down.
        logger.exception("the value of desk item %r failed", item.key)
        return None
