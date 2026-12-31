"""Start one thing from another, without either knowing the other.

Work that is finished becomes something to hand in, and so does the time
somebody measured. The feature that makes things says what can be made::

    register_start(
        "submission",
        label=_l("New submission"),
        url=lambda: url_for("submissions.new"),
        may=lambda user: is_open("submissions.send"),
    )

The one that has something to make it from says what it brings::

    register_start_source("work_session", values=brings, used=note_it)

    brings(items, user) -> {"title": "...", "text": "...", "minutes": 90}
    note_it(items, made, user)

``values`` may have ``title``, ``text``, ``place`` (``"group:3"``), ``people``
(the ids of whoever else did it) and ``minutes``. None is that there is
nothing to make from them: they are not theirs, or were used before.

It puts a button for each of ``start_links(user, item)``, and the page behind
it asks what comes along, both to fill its form in and to make the thing::

    start = started_from(request.args, current_user)
    start.values
    start.finish(submission, version)      # before its commit

Whoever keeps a part of it, as what it is worth, takes it then::

    register_start_taker(lambda made, values, user: ...)

It is all one transaction. ``used`` raises StartRefused when somebody else was
first, and then nothing is made.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass

from werkzeug.datastructures import MultiDict

from splent_framework.targets.registry import resolve_target, target_of

#: The parameter that says what it starts from, once for each thing.
PARAM = "from"
#: More than anybody picks by hand.
MOST = 50


class StartRefused(ValueError):
    """Why it cannot be made from that, in words for whoever tried."""


@dataclass(frozen=True)
class StartKind:
    """Something that can be made."""

    key: str
    label: object
    #: Of its form, without parameters.
    url: Callable
    may: Callable | None = None


@dataclass(frozen=True)
class StartLink:
    label: object
    #: Of the form alone, for a page that lets one choose among several.
    page: str
    url: str


@dataclass(frozen=True)
class _Source:
    values: Callable
    used: Callable | None


@dataclass(frozen=True)
class Start:
    """What comes along from the things it starts from."""

    items: list
    values: dict
    user: object
    source: _Source

    def finish(self, made, *parts) -> None:
        """``made`` is there, flushed and not committed. ``parts`` are what
        else of it others may keep something of, as its first version."""
        if self.source.used is not None:
            self.source.used(self.items, made, self.user)
        for item in (made, *parts):
            for take in _takers:
                take(item, self.values, self.user)


_starts: dict[str, StartKind] = {}
_sources: dict[str, _Source] = {}
_takers: list[Callable] = []


def register_start(key: str, label, url: Callable, may: Callable | None = None) -> None:
    """``may(user)`` is whether somebody can make one now."""
    _starts[key] = StartKind(key, label, url, may)


def register_start_source(
    key: str, values: Callable, used: Callable | None = None
) -> None:
    """The things of kind ``key``, a target, have something to start from."""
    _sources[key] = _Source(values, used)


def register_start_taker(take: Callable) -> None:
    """``take(made, values, user)`` is asked about things of every kind."""
    if take not in _takers:
        _takers.append(take)


def start_value(item) -> str:
    """What says in the address that it starts from ``item``."""
    target = target_of(item)
    return f"{target.key}:{target.id}"


def start_links(user, *items) -> list[StartLink]:
    """What ``user`` can make, from ``items`` when there are any."""
    query = "&".join(f"{PARAM}={start_value(item)}" for item in items)
    found = []
    for kind in _starts.values():
        if kind.may is None or kind.may(user):
            page = kind.url()
            url = f"{page}?{query}" if query else page
            found.append(StartLink(kind.label, page, url))
    return found


def asks_to_start(args: MultiDict) -> bool:
    return bool(args.getlist(PARAM))


def started_from(args: MultiDict, user) -> Start | None:
    """What comes along, None when it starts from nothing, or from something
    that is gone, is not theirs or was used."""
    pairs = list(dict.fromkeys(args.getlist(PARAM)))
    if not pairs or len(pairs) > MOST:
        return None
    items, keys = _items(pairs)
    if items is None or len(keys) != 1:
        return None
    source = _sources.get(keys.pop())
    values = source.values(items, user) if source else None
    return Start(items, values, user, source) if values is not None else None


def _items(pairs: Iterable[str]) -> tuple[list | None, set[str]]:
    items, keys = [], set()
    for pair in pairs:
        key, _, id = pair.partition(":")
        # The database has no larger id, and refuses to be asked for one.
        if not (id.isascii() and id.isdigit() and len(id) < 10):
            return None, keys
        target = resolve_target(key, int(id))
        if target is None:
            return None, keys
        items.append(target.item)
        keys.add(key)
    return items, keys


def clear_starts() -> None:
    """Forget them. For tests and process re-initialisation."""
    _starts.clear()
    _sources.clear()
    _takers.clear()
