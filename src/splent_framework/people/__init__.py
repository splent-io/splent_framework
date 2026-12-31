"""The people of the product, without knowing which feature says what.

What somebody is called. A product without profiles shows the address::

    register_person_names(lambda ids: {id: "Ada Lovelace", ...})
    person_name(user), person_names(users)

And who did something with a thing. The feature that keeps it answers by
kind, for everybody or for one::

    register_people("attended", lambda key, user_id: [(user id, item id), ...])
    people_pairs("attended", "meeting", user.id)

Another place may know who did it, as a ticket shop. It says so, and the
feature that keeps the list brings them::

    register_people_source("attended", PeopleSource("shop", "Shop", has, people))
    people_sources("attended", item)

The page of a person, for whoever runs the product, is of one feature. The
rest link to it, and add to it with the ``person.page`` template hook, which
gets the account::

    register_person_page(lambda user: url_for("people.show", id=user.id), may)
    person_url(user)

What may be certified of somebody is in ``merits``.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from flask_login import current_user

from splent_framework.people.merits import (  # noqa: F401 - what a feature imports
    Merit,
    clear_merits,
    merits_of,
    register_merits,
)

_names: list[Callable] = []
_people: dict[str, list[Callable]] = {}
_sources: dict[str, dict[str, PeopleSource]] = {}
_page: list[tuple[Callable, Callable]] = []


class PeopleSourceError(ValueError):
    """Why another place did not say who, as a user can read it."""


@dataclass(frozen=True)
class Brought:
    """What another place said: the accounts, and whom it knows by a name or
    an address without an account here."""

    user_ids: set[int]
    unknown: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class PeopleSource:
    """Another place that knows who did something with a thing."""

    #: At most 16 characters, not to change.
    key: str
    label: object
    #: ``has(item)`` is whether it knows of that thing.
    has: Callable
    #: ``people(item)`` gives a Brought, or raises PeopleSourceError.
    people: Callable


def register_person_names(names: Callable) -> None:
    """``names(ids)`` gives ``{id: name}``. Leave out who has none. The last
    one registered decides."""
    if names not in _names:
        _names.append(names)


def person_names(users: Iterable) -> dict[int, str]:
    """What each account is called, by its id, with one question for all."""
    users = {user.id: user for user in users if user is not None}
    found = {id: user.email for id, user in users.items()}
    for names in _names:
        said = names(list(users)) if users else {}
        found.update({id: name for id, name in said.items() if name and id in found})
    return found


def person_name(user) -> str:
    """What one account is called. For a list, ask person_names once."""
    return person_names([user]).get(getattr(user, "id", None), "")


def register_people(word: str, pairs: Callable) -> None:
    """``pairs(key, user_id)`` gives ``(user id, item id)`` for the things of
    kind ``key``, of everybody when ``user_id`` is None."""
    known = _people.setdefault(word, [])
    if pairs not in known:
        known.append(pairs)


def keeps_people(word: str) -> bool:
    """Whether a feature of the product keeps who did ``word``."""
    return bool(_people.get(word))


def people_pairs(word: str, key: str, user_id: int | None = None) -> set[tuple]:
    """Who did ``word`` with which things of kind ``key``. Empty when no
    feature of the product keeps that."""
    return {
        (user, item)
        for pairs in _people.get(word, ())
        for user, item in pairs(key, user_id)
    }


def register_people_source(word: str, source: PeopleSource) -> None:
    _sources.setdefault(word, {})[source.key] = source


def people_sources(word: str, item) -> list[PeopleSource]:
    """The other places that know who did ``word`` with that thing."""
    return [s for s in _sources.get(word, {}).values() if s.has(item)]


def register_person_page(url: Callable, may: Callable) -> None:
    """``url(user)`` is the page of an account and ``may(viewer)`` whether
    somebody opens them. The last one registered decides."""
    _page[:] = [(url, may)]


def person_url(user) -> str | None:
    """The page of an account, for whoever is signed in. None when there is
    none or they do not open it."""
    if user is None or not _page:
        return None
    url, may = _page[0]
    return url(user) if may(current_user) else None


def clear_people() -> None:
    """Forget it all. For tests and process re-initialisation."""
    clear_merits()
    _page.clear()
    _names.clear()
    _people.clear()
    _sources.clear()
