"""Who has a role over something, whichever feature keeps the roles.

Somebody coordinates a group and nothing else. The feature that keeps that,
says it for the things it keeps it of::

    register_role_holders(
        "group", lambda group: [(m.user_id, m.role) for m in group.members]
    )

The thing says what it is in (``scope`` of register_target: a task is in a
group, a group in an edition), and any feature asks about the thing::

    who_has("coordinator", task)
    has_role_over(current_user, "coordinator", task)

A role in a scope is a role over everything in it, however deep. Several
features may keep roles of the same kind of thing, and all of them count. A
role of the whole site is not one of these: that is ``has_role``.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable

from splent_framework.targets.registry import target_of

_holders: dict[str, list[Callable]] = {}
_theirs: dict[str, dict[Callable, Callable | None]] = {}


def register_role_holders(
    key: str, holders: Callable, of: Callable | None = None
) -> None:
    """Say who has which role in the things of kind ``key``.

    ``holders(item)`` gives ``(user id, role)`` pairs. Leave out the accounts
    that are not active. The kind may be of another feature, registered
    before or after this, or missing from the product.

    ``of(user id)`` gives the roles somebody has in any of them, for a menu
    that has to know without going through every thing.
    """
    known = _holders.setdefault(key, [])
    if holders not in known:
        known.append(holders)
    _theirs.setdefault(key, {})[holders] = of


def _scopes(item) -> Iterable:
    """``item`` and what it is in, from the inside out."""
    seen = set()
    while item is not None:
        target = target_of(item)
        if (target.key, target.id) in seen:
            return
        seen.add((target.key, target.id))
        yield target
        item = target.scope


def _pairs(item) -> Iterable[tuple[int, str]]:
    for target in _scopes(item):
        for holders in _holders.get(target.key, ()):
            yield from holders(target.item)


def role_pairs(items) -> list[list[tuple[int, str]]]:
    """Who has which role over each of ``items``, as ``(user id, role)``,
    the closest first. A group many of them are in is asked once."""
    known: dict[tuple, list] = {}

    def pairs(target):
        key = target.key, target.id
        if key not in known:
            known[key] = [
                pair
                for has in _holders.get(target.key, ())
                for pair in has(target.item)
            ]
        return known[key]

    return [
        list(dict.fromkeys(pair for target in _scopes(item) for pair in pairs(target)))
        for item in items
    ]


def who_has(role: str, item) -> list[int]:
    """The ids of those who have ``role`` over ``item``, the closest first."""
    return list(dict.fromkeys(user for user, theirs in _pairs(item) if theirs == role))


def roles_over(user, item) -> set[str]:
    """Every role ``user`` has over ``item``."""
    id = getattr(user, "id", None)
    if id is None or not getattr(user, "active", True):
        return set()
    return {role for holder, role in _pairs(item) if holder == id}


def roles_anywhere(user) -> set[str] | None:
    """Every role ``user`` has over something. None when a feature that keeps
    roles does not say it, and then it is not known."""
    id = getattr(user, "id", None)
    if id is None or not getattr(user, "active", True):
        return set()
    asked = [of for kinds in _theirs.values() for of in kinds.values()]
    if None in asked:
        return None
    return {role for of in asked for role in of(id)}


def has_role_over(user, role: str, item) -> bool:
    return role in roles_over(user, item)


def clear_role_holders() -> None:
    """Forget them. For tests and process re-initialisation."""
    _holders.clear()
    _theirs.clear()
