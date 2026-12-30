"""The two columns of a row that points at anything, and what happens to it
when that goes."""

from __future__ import annotations

from collections.abc import Iterable

from sqlalchemy import and_, event, select
from sqlalchemy.orm import Session, object_session

from splent_framework.db import db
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
