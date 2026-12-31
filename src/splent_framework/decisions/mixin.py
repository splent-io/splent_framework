"""The columns of a request somebody decides on, and its life."""

from __future__ import annotations

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError, OperationalError

from splent_framework.audit import record_event
from splent_framework.dates import utcnow
from splent_framework.db import db

PENDING = "pending"
APPROVED = "approved"
REJECTED = "rejected"
#: It no longer applies, or whoever asked took it back.
CANCELLED = "cancelled"
#: Nobody decided in time.
EXPIRED = "expired"
STATUSES = (PENDING, APPROVED, REJECTED, CANCELLED, EXPIRED)


class DecisionError(Exception):
    """What cannot be done with ``request``. The feature says it in its own
    words, by the class."""

    def __init__(self, request, message: str):
        super().__init__(message)
        self.request = request


class AlreadyPending(DecisionError):
    """One about the same thing waits already: ``request``, None when it was
    asked for at the same time and is not committed yet."""


class AlreadyDecided(DecisionError):
    """It does not wait any more. Its status says why."""


class OwnRequest(DecisionError):
    """Whoever asked cannot decide."""


class DecisionMixin:
    """For the model of a feature with something to decide on."""

    #: What the audit trail calls it: ``<area>.approved``.
    decision_area: str | None = None

    status = db.Column(
        db.String(16),
        nullable=False,
        default=PENDING,
        server_default=PENDING,
        index=True,
    )
    # Ids and not foreign keys: a decision outlives the accounts of both.
    requested_by_id = db.Column(db.Integer, nullable=True, index=True)
    requested_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    # None in an approved one that nobody had to decide on.
    decided_by_id = db.Column(db.Integer, nullable=True)
    decided_at = db.Column(db.DateTime, nullable=True)
    decision_note = db.Column(db.Text, nullable=True)
    # UTC. None waits for ever.
    expires_at = db.Column(db.DateTime, nullable=True)
    # The subject while it waits and empty afterwards. Being unique is what
    # keeps two from waiting when both are asked for at once.
    pending_key = db.Column(db.String(128), nullable=True, unique=True)

    def decision_subject(self) -> str | None:
        """What it is about, in the words of the feature. Only one request
        with the same subject waits at a time; None sets no limit. A model
        that is a TargetMixin too has what it points at."""
        if getattr(self, "target_type", None):
            return f"{self.target_type}:{self.target_id}"
        return None

    # ── Asking ───────────────────────────────────────────────────────────

    def ask(self, by=None):
        """Leave it waiting for a decision. ``by`` is an account, or its id.

        Raises AlreadyPending when one about the same thing waits.
        """
        self.requested_by_id = _id_of(by)
        self.requested_at = utcnow()
        self._wait()
        return self

    def reopen(self):
        """Put one that was not approved back to wait."""
        self._lock()
        if self.status in (PENDING, APPROVED):
            raise AlreadyDecided(self, f"It is {self.status}")
        self.decided_by_id = self.decided_at = self.decision_note = None
        self.expires_at = None
        self._wait()
        self._record("reopened")
        return self

    def _wait(self) -> None:
        key, cls, session = self.decision_subject(), type(self), db.session
        with session.no_autoflush:
            # Not locked: two that lock a key nobody has yet block each other.
            waiting = key and session.scalar(select(cls).where(cls.pending_key == key))
            if waiting and waiting.status != PENDING:
                # Decided a moment ago, and this is the next step of the same.
                session.flush([waiting])
            elif waiting and waiting.lapsed:
                waiting._lock()
                if waiting.lapsed:
                    waiting._close(EXPIRED, at=waiting.expires_at)
                    session.flush([waiting])
            elif waiting:
                raise AlreadyPending(waiting, f"One waits already for {key}")
        try:
            # A savepoint, so that losing the race leaves the rest as it was.
            with session.begin_nested():
                self.status, self.pending_key = PENDING, key
                session.add(self)
                session.flush([self])
        except (IntegrityError, OperationalError) as exc:
            if not _changed_meanwhile(exc) and (
                key is None or "pending_key" not in str(exc.orig)
            ):
                raise
            raise AlreadyPending(None, f"One waits already for {key}") from exc

    # ── Deciding ─────────────────────────────────────────────────────────

    def approve(self, by, note: str | None = None):
        """Raises AlreadyDecided when it does not wait, OwnRequest when
        ``by`` asked for it."""
        return self._decide(APPROVED, by, note)

    def reject(self, by, note: str | None = None):
        """As approve."""
        return self._decide(REJECTED, by, note)

    def approve_unattended(self, note: str | None = None):
        """Approve it because there is nobody to decide."""
        self._still_waits()
        self._close(APPROVED, note=note)
        self._record("approved_unattended")
        return self

    def cancel(self, note: str | None = None):
        """It is taken back, or no longer applies."""
        self._still_waits()
        self._close(CANCELLED, note=note)
        self._record("cancelled")
        return self

    def _decide(self, status: str, by, note):
        decider = _id_of(by)
        if decider is None:
            raise ValueError("Somebody with an account decides")
        self._still_waits()
        if decider == self.requested_by_id:
            raise OwnRequest(self, "Nobody decides on their own request")
        self._close(status, decider, note)
        self._record(status)
        return self

    def _still_waits(self) -> None:
        self._lock()
        if self.status != PENDING:
            raise AlreadyDecided(self, f"It is {self.status}")
        if self.lapsed:
            raise AlreadyDecided(self, "It expired")

    def _lock(self) -> None:
        """Read it again, so that of two that decide at once the second one
        sees what the first did."""
        cls = type(self)
        db.session.flush([self])
        try:
            db.session.scalar(
                select(cls)
                .where(cls.id == self.id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        except OperationalError as exc:
            if _changed_meanwhile(exc):
                raise AlreadyDecided(self, "Somebody else changed it") from exc
            raise

    def _close(self, status: str, by: int | None = None, note=None, at=None) -> None:
        self.status = status
        self.pending_key = None
        self.decided_by_id = by
        self.decided_at = at or utcnow()
        self.decision_note = (note or "").strip() or None

    def _record(self, verb: str) -> None:
        if self.decision_area:
            record_event(
                f"{self.decision_area}.{verb}",
                target_type=self.__tablename__,
                target_id=self.id,
                data={"about": self.decision_subject()},
                session=db.session,
            )

    # ── Reading ──────────────────────────────────────────────────────────

    @property
    def lapsed(self) -> bool:
        """Whether it waits past the time it had."""
        return (
            self.status == PENDING
            and self.expires_at is not None
            and self.expires_at <= utcnow()
        )

    @property
    def waits(self) -> bool:
        return self.status == PENDING and not self.lapsed

    @property
    def unattended(self) -> bool:
        """Whether it was approved with nobody deciding."""
        return self.status == APPROVED and self.decided_by_id is None

    @classmethod
    def waiting(cls):
        """The query of those that wait, the oldest first."""
        return cls.query.filter(
            cls.status == PENDING,
            or_(cls.expires_at.is_(None), cls.expires_at > utcnow()),
        ).order_by(cls.requested_at, cls.id)

    @classmethod
    def decided(cls):
        """The query of those that do not wait any more, the latest first."""
        return cls.query.filter(cls.status != PENDING).order_by(
            cls.decided_at.desc(), cls.id.desc()
        )

    @classmethod
    def expire(cls) -> int:
        """Close those past their time, for a scheduled command. How many."""
        late = cls.query.filter(cls.status == PENDING, cls.expires_at <= utcnow())
        rows = late.with_for_update().all()
        for row in rows:
            row._close(EXPIRED, at=row.expires_at)
            row._record(EXPIRED)
        return len(rows)


def _changed_meanwhile(exc) -> bool:
    """MariaDB from 11.6 does not give the new row to a transaction that read
    the old one: it fails with 1020."""
    return getattr(exc.orig, "args", (None,))[0] == 1020


def _id_of(account) -> int | None:
    return account if isinstance(account, int) else getattr(account, "id", None)
