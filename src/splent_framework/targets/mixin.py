"""The two columns of a row that points at anything, and what happens to it
when that goes."""

from __future__ import annotations

from collections.abc import Iterable
from contextlib import contextmanager

from sqlalchemy import and_, event, select
from sqlalchemy.orm import Session, object_session

from splent_framework.db import db
from splent_framework.locks import lock
from splent_framework.targets import registry

_GONE = "splent_targets_gone"


class TargetMixin:
    """``target_type`` and ``target_id``, for a model of a feature that hangs
    something from things it does not know."""

    #: What a thing has to offer to be pointed at, None for anything.
    target_offer: str | None = None
    #: Whether a row outlives what it points at, as a count or a log does.
    target_outlived: bool = False

    target_type = db.Column(db.String(64), nullable=False)
    target_id = db.Column(db.Integer, nullable=False, index=True)

    def point_at(self, item):
        """Make this row be about ``item``. Returns the row."""
        target = registry.target_of(item)
        if target.id is None:
            raise ValueError(f"{type(item).__name__} has no id yet: flush it first")
        if self.target_offer and not target.offers(self.target_offer):
            raise ValueError(f"A {target.key} does not offer {self.target_offer}")
        self.target_type, self.target_id = target.key, target.id
        return self

    def carried_to(self, item) -> TargetMixin | None:
        """The row ``item`` gets when it takes the place of what this one is
        about, in the same transaction. None, the default, leaves it out."""
        return None

    def fingerprint(self) -> str | None:
        """What this row says, for a seal of the thing it is about. None, the
        default, is not part of it."""
        return None

    @property
    def target(self) -> registry.Target | None:
        """What it is about, None when it is gone. For a list of rows, ask
        resolve_targets once."""
        return registry.resolve_target(self.target_type, self.target_id)

    @classmethod
    def about(cls, item):
        """The condition of a query for the rows about ``item``."""
        target = registry.target_of(item)
        return _about(cls, target.key, [target.id])


def _about(model, key: str, ids: Iterable[int]):
    return and_(model.target_type == key, model.target_id.in_(list(ids)))


def _pointing_models() -> list[type]:
    """Every mapped model with the mixin, once per table."""
    found, seen, pending = [], set(), [TargetMixin]
    while pending:
        for cls in pending.pop().__subclasses__():
            pending.append(cls)
            table = cls.__dict__.get("__table__")
            if table is not None and table not in seen:
                seen.add(table)
                found.append(cls)
    return found


def forget_targets(key: str, ids: Iterable[int], session=None) -> None:
    """Delete what points at the things ``ids`` of kind ``key``.

    Deleting a thing with ``session.delete`` does it already. Call this after
    a delete the ORM does not see: a bulk one, or the database's own cascade.
    """
    ids = list(ids)
    if not ids:
        return
    session = session or db.session
    for model in _pointing_models():
        if not model.target_outlived:
            for row in session.scalars(select(model).where(_about(model, key, ids))):
                session.delete(row)


def _rows_about(item) -> Iterable:
    """Every row about ``item``, of any feature, in a fixed order."""
    target = registry.target_of(item)
    for model in sorted(_pointing_models(), key=lambda m: m.__tablename__):
        yield from db.session.scalars(
            select(model)
            .where(_about(model, target.key, [target.id]))
            .order_by(*model.__table__.primary_key)
        ).all()


def carry_targets(old, new) -> None:
    """Give ``new``, the next version of ``old``, what hangs from ``old`` and
    can be carried (``carried_to``). ``old`` keeps its own."""
    for row in _rows_about(old):
        carried = row.carried_to(new)
        if carried is not None:
            db.session.add(carried)


def fingerprints(item) -> list[str]:
    """What hangs from ``item`` and a seal of it has to cover."""
    found = []
    for row in _rows_about(item):
        said = row.fingerprint()
        if said is not None:
            found.append(f"{row.__tablename__}:{said}")
    return sorted(found)


@contextmanager
def changing(key: str, id: int):
    """One at a time over a thing, whoever changes it: its owner, or what
    hangs from it. Yields the target as it is now, None when it is gone.

    A lock as any other (splent_framework.locks): it commits what was
    pending, and the change is committed inside.
    """
    with lock(f"target:{key}:{id}"):
        yield registry.resolve_target(key, id)


def note_deletion(mapper, connection, item) -> None:
    """``after_delete`` of every registered model. The session cannot be used
    in the middle of a flush, so this only remembers it."""
    session, kind = object_session(item), registry.kind_of(item)
    if session is not None and kind is not None:
        gone = session.info.setdefault(_GONE, {})
        gone.setdefault(kind.key, []).append(registry.Target(kind, item).id)


@event.listens_for(Session, "after_flush_postexec")
def _delete_what_pointed(session, flush_context) -> None:
    """In the same transaction. A row may be pointed at too, and commit goes
    on flushing until nothing is left."""
    for key, ids in session.info.pop(_GONE, {}).items():
        forget_targets(key, ids, session)


@event.listens_for(Session, "after_soft_rollback")
def _nothing_went(session, previous_transaction) -> None:
    session.info.pop(_GONE, None)
