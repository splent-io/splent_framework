"""The kinds of thing a row may point at, each answered by its owner.

Like the other registries, it is filled once as the features start and only
read afterwards. The same key twice overrides, so a feature that refines
another can answer for its model.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field

from sqlalchemy import Integer, event, select

from splent_framework.db import db

logger = logging.getLogger(__name__)

#: ``dataset``, ``api_token``. Stored in every row that points at one, so it
#: must not change once there are any.
KEY = re.compile(r"^[a-z][a-z0-9_]{0,63}$")

_kinds: dict[str, TargetKind] = {}


@dataclass(frozen=True)
class TargetKind:
    """One kind of thing, as its owner declared it."""

    key: str
    model: type
    label: object
    title: Callable
    url: Callable | None = None
    allows: Mapping[str, Callable] = field(default_factory=dict)
    offers: Mapping[str, object] = field(default_factory=dict)
    scope: Callable | None = None

    @property
    def id_column(self):
        return next(iter(self.model.__table__.primary_key))


@dataclass(frozen=True)
class Target:
    """One thing, with what its owner says of it."""

    kind: TargetKind
    item: object

    @property
    def key(self) -> str:
        return self.kind.key

    @property
    def id(self) -> int:
        return getattr(self.item, _id_name(self.kind))

    @property
    def label(self):
        """What it is, for a person: ``Note``."""
        return self.kind.label

    @property
    def title(self) -> str:
        return str(self.kind.title(self.item) or "")

    @property
    def url(self) -> str | None:
        """Its page, None when it has none."""
        return self.kind.url(self.item) if self.kind.url else None

    @property
    def scope(self):
        """What it is in, another thing, None when it is in nothing."""
        return self.kind.scope(self.item) if self.kind.scope else None

    def offers(self, what: str) -> bool:
        return what in self.kind.offers

    def terms(self, what: str) -> dict:
        """On what terms it takes ``what``, as its owner set them for this
        one: ``{"extensions": ["pdf"], "max_files": 5}``. Empty when it set
        none. LookupError when it does not offer it."""
        if not self.offers(what):
            raise LookupError(f"A {self.key} does not offer {what}")
        terms = self.kind.offers[what]
        return dict((terms(self.item) if callable(terms) else terms) or {})

    def allows(self, action: str, user) -> bool:
        """Whether ``user`` may do ``action`` to it. An action its owner says
        nothing of is refused, and so is one whose answer fails. An account
        that is not active may do nothing."""
        rule = self.kind.allows.get(action)
        if rule is None or not getattr(user, "active", True):
            return False
        try:
            return bool(rule(self.item, user))
        except Exception:
            logger.exception("Whether %s %s allows %s", self.key, self.id, action)
            return False


def _id_name(kind: TargetKind) -> str:
    return kind.model.__mapper__.get_property_by_column(kind.id_column).key


def register_target(
    key: str,
    model: type,
    *,
    label,
    title: Callable,
    url: Callable | None = None,
    allows: Mapping[str, Callable] | None = None,
    offers: Iterable[str] | Mapping[str, object] = (),
    scope: Callable | None = None,
) -> TargetKind:
    """Let rows of other features point at the rows of ``model``.

    Args:
        key: stable name of the kind, ``note``. Rows store it.
        model: the mapped class, with one integer primary key.
        label: what one is called, translated when shown.
        title: ``(item) -> str``, the name of this one.
        url: ``(item) -> str | None``, its page.
        allows: ``{action: (item, user) -> bool}``. ``view`` and ``edit``
            are the ones every feature asks; an action left out is refused.
        offers: what may hang from it, ``comments`` or ``review``, in the
            words of the features that hang it. With a dict, each one's
            terms: a dict, or ``(item) -> dict`` when they depend on the
            item, ``{"files": lambda note: {"max_files": 5}}``. The feature
            that hangs it says which terms it knows.
        scope: ``(item) -> object | None``, what it is in: the group of a
            task. Whoever has a role there has it over the item
            (splent_framework.roles.who_has).
    """
    if not KEY.match(key):
        raise ValueError(
            f"{key!r} is not the key of a target: small letters, numbers and _"
        )
    columns = list(model.__table__.primary_key)
    if len(columns) != 1 or not isinstance(columns[0].type, Integer):
        raise ValueError(f"{model.__name__} needs one integer primary key")
    if isinstance(offers, str):
        raise ValueError(f"offers is a set of words, not {offers!r}")
    if not isinstance(offers, Mapping):
        offers = dict.fromkeys(offers)
    for word, terms in offers.items():
        if not (terms is None or callable(terms) or isinstance(terms, Mapping)):
            raise ValueError(f"The terms of {word} are a dict, not {terms!r}")
    for other in _kinds.values():
        if other.model is model and other.key != key:
            raise ValueError(f"{model.__name__} is the target {other.key!r} already")

    kind = TargetKind(
        key, model, label, title, url, dict(allows or {}), dict(offers), scope
    )
    _kinds[key] = kind

    from splent_framework.targets.mixin import note_deletion

    if not event.contains(model, "after_delete", note_deletion):
        event.listen(model, "after_delete", note_deletion, propagate=True)
    return kind


def get_target_kind(key: str) -> TargetKind | None:
    return _kinds.get(key)


def get_target_kinds(offering: str | None = None) -> list[TargetKind]:
    """Every kind, or those that offer ``offering``, by key."""
    return [
        kind
        for _, kind in sorted(_kinds.items())
        if offering is None or offering in kind.offers
    ]


def kind_of(item) -> TargetKind | None:
    """The kind of ``item``, the closest one when its class inherits."""
    for cls in type(item).__mro__:
        for kind in _kinds.values():
            if kind.model is cls:
                return kind
    return None


def target_of(item) -> Target:
    """``item`` as a target. LookupError when no feature declared its kind."""
    kind = kind_of(item)
    if kind is None:
        raise LookupError(f"{type(item).__name__} is not a target: register_target it")
    return Target(kind, item)


def resolve_target(key: str, id: int) -> Target | None:
    """The thing a row points at, None when it is gone or the product no
    longer has the feature that owns it."""
    return resolve_targets([(key, id)]).get((key, id))


def resolve_targets(pairs: Iterable[tuple[str, int]]) -> dict[tuple, Target]:
    """Many at once, by pair, with a query per kind. A pair that points at
    nothing is left out."""
    wanted: dict[str, set[int]] = {}
    for key, id in pairs:
        wanted.setdefault(key, set()).add(id)
    found = {}
    for key, ids in wanted.items():
        kind = _kinds.get(key)
        if kind is None:
            continue
        for item in db.session.scalars(
            select(kind.model).where(kind.id_column.in_(ids))
        ):
            target = Target(kind, item)
            found[key, target.id] = target
    return found


def every_target(keys: Iterable[str]) -> list[Target]:
    """Everything there is of some kinds, by title: what a product lets
    choose among, as the groups something is handed in to. For the ones that
    are few."""
    found = []
    for key in keys:
        kind = get_target_kind(key)
        if kind is None:
            raise LookupError(f"{key!r} is no target: no feature registers it")
        found += [target_of(item) for item in db.session.scalars(select(kind.model))]
    return sorted(found, key=lambda target: str(target.title).casefold())


def clear_targets() -> None:
    """Forget every kind. For tests and process re-initialisation."""
    _kinds.clear()
