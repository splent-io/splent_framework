"""Something is asked for, and somebody else decides.

An account waits for approval, a dataset for publication, a submission for
its review. The feature keeps its own table, words and rules, and the mixin
keeps what is the same in all of them: who asked and when, who decided, when
and why, and the three things that are easy to get wrong.

- Only one request about the same thing waits at a time, whoever asks at once.
- It is decided once, whoever decides at once.
- Nobody decides on their own.

::

    class Withdrawal(DecisionMixin, db.Model):
        decision_area = "withdrawal"

        id = db.Column(db.Integer, primary_key=True)
        note_id = db.Column(db.Integer, db.ForeignKey("note.id"))

        def decision_subject(self):
            return f"note:{self.note_id}"

    request = Withdrawal(note_id=note.id).ask(current_user)
    db.session.commit()

    request.approve(current_user, note="Agreed")
    note.withdraw()
    db.session.commit()

What is handed in to another feature for its review goes through
``hand_in`` and ``answer`` (handing.py).

Nothing here commits. What the decision does goes in the same transaction,
so either both happen or none.
"""

from splent_framework.decisions.handing import (
    REVIEW,
    answer,
    authors_of,
    hand_in,
    hand_over,
    has_reviewer,
    may_review,
    register_reviewer,
)
from splent_framework.decisions.mixin import (
    APPROVED,
    CANCELLED,
    EXPIRED,
    PENDING,
    REJECTED,
    STATUSES,
    AlreadyDecided,
    AlreadyPending,
    DecisionError,
    DecisionMixin,
    OwnRequest,
)

__all__ = [
    "APPROVED",
    "CANCELLED",
    "EXPIRED",
    "PENDING",
    "REJECTED",
    "REVIEW",
    "STATUSES",
    "AlreadyDecided",
    "AlreadyPending",
    "DecisionError",
    "DecisionMixin",
    "OwnRequest",
    "answer",
    "authors_of",
    "hand_in",
    "hand_over",
    "has_reviewer",
    "may_review",
    "register_reviewer",
]
