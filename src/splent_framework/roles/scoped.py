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


def register_role_holders(key: str, holders: Callable) -> None:
    """Say who has which role in the things of kind ``key``.

    ``holders(item)`` gives ``(user id, role)`` pairs. Leave out the accounts
    that are not active. The kind may be of another feature, registered
    before or after this, or missing from the product.
    """
    known = _holders.setdefault(key, [])
    if holders not in known:
        known.append(holders)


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


def who_has(role: str, item) -> list[int]:
    """The ids of those who have ``role`` over ``item``, the closest first."""
    return list(dict.fromkeys(user for user, theirs in _pairs(item) if theirs == role))


def roles_over(user, item) -> set[str]:
    """Every role ``user`` has over ``item``."""
    id = getattr(user, "id", None)
    if id is None or not getattr(user, "active", True):
        return set()
    return {role for holder, role in _pairs(item) if holder == id}


def has_role_over(user, role: str, item) -> bool:
    return role in roles_over(user, item)


def clear_role_holders() -> None:
    """Forget them. For tests and process re-initialisation."""
    _holders.clear()
