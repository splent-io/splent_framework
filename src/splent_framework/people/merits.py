"""What may be certified of somebody without being a thing they were at: the
hours they add up to, the projects they led.

The feature that knows says it, and the one that certifies asks::

    register_merits("credits.total", lambda user: [Merit("7:40", "40 hours", ...)])
    merits_of(user)
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass


@dataclass(frozen=True)
class Merit:
    #: What tells it from the others of the person, at most 64 characters.
    #: Another one is another certificate, so it has what may change.
    ref: str
    #: What goes after their name and "has": ``40 hours in 2026``.
    title: str
    details: str = ""


_merits: dict[str, Callable] = {}


def register_merits(key: str, merits: Callable) -> None:
    """``merits(user)`` gives the ones somebody has now. ``key`` is
    ``feature.what``, at most 64 characters."""
    _merits[key] = merits


def merits_of(user) -> list[tuple[str, Merit]]:
    """``(key, merit)`` of somebody."""
    return [(key, m) for key in sorted(_merits) for m in _merits[key](user)]


def clear_merits() -> None:
    _merits.clear()
