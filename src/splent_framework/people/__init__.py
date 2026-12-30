"""The people of the product, without knowing which feature says what.

What somebody is called. A product without profiles shows the address::

    register_person_names(lambda ids: {id: "Ada Lovelace", ...})
    person_name(user), person_names(users)

And who did something with a thing. The feature that keeps it answers by
kind, for everybody or for one::

    register_people("attended", lambda key, user_id: [(user id, item id), ...])
    people_pairs("attended", "meeting", user.id)
"""

from __future__ import annotations

from collections.abc import Callable, Iterable

_names: list[Callable] = []
_people: dict[str, list[Callable]] = {}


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


def people_pairs(word: str, key: str, user_id: int | None = None) -> set[tuple]:
    """Who did ``word`` with which things of kind ``key``. Empty when no
    feature of the product keeps that."""
    return {
        (user, item)
        for pairs in _people.get(word, ())
        for user, item in pairs(key, user_id)
    }


def clear_people() -> None:
    """Forget it all. For tests and process re-initialisation."""
    _names.clear()
    _people.clear()
