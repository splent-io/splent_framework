"""A request waits once, is decided once and never by whoever asked."""

from datetime import timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import update
from sqlalchemy.exc import OperationalError

from splent_framework.audit import register_audit_recorder
from splent_framework.dates import utcnow
from splent_framework.db import db
from splent_framework.decisions import (
    AlreadyDecided,
    AlreadyPending,
    DecisionMixin,
    OwnRequest,
    answer,
    hand_in,
    hand_over,
    authors_of,
    has_reviewer,
    may_review,
    register_reviewer,
)
from splent_framework.targets import TargetMixin, clear_targets, register_target

ANA, EVA = SimpleNamespace(id=1), SimpleNamespace(id=2)


class DcLoan(DecisionMixin, db.Model):
    decision_area = "loan"
    id = db.Column(db.Integer, primary_key=True)
    book = db.Column(db.String(50))

    def decision_subject(self):
        return self.book and f"book:{self.book}"


class DcReview(TargetMixin, DecisionMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)


@pytest.fixture(autouse=True)
def _app(flask_app):
    yield


def _asked(book="Dune", by=ANA, **columns):
    loan = DcLoan(book=book, **columns).ask(by)
    db.session.commit()
    return loan


def test_it_keeps_who_asked_who_decided_and_why():
    loan = _asked()
    assert loan.waits and loan.requested_by_id == ANA.id
    loan.approve(EVA, note="  Fine ")
    db.session.commit()
    assert (loan.status, loan.decided_by_id, loan.decision_note) == (
        "approved",
        EVA.id,
        "Fine",
    )
    assert loan.decided_at and not loan.waits and not loan.unattended


def test_nobody_decides_on_their_own():
    loan = _asked()
    for decide in (loan.approve, loan.reject):
        with pytest.raises(OwnRequest):
            decide(ANA)
    assert loan.waits


def test_a_decision_needs_somebody():
    with pytest.raises(ValueError):
        _asked().approve(SimpleNamespace())


def test_one_waits_at_a_time_and_another_may_follow():
    first = _asked()
    with pytest.raises(AlreadyPending) as refused:
        DcLoan(book="Dune").ask(EVA)
    assert refused.value.request is first
    _asked("Emma")
    first.reject(EVA)
    db.session.commit()
    assert _asked(by=EVA).waits
    assert DcLoan.query.count() == 3


def test_a_decision_and_the_next_step_in_one_go():
    first = _asked()
    first.approve(EVA)
    following = DcLoan(book="Dune").ask(first.requested_by_id)
    db.session.commit()
    assert first.status == "approved" and following.waits


def test_without_a_subject_there_is_no_limit():
    _asked(None)
    _asked(None)
    assert DcLoan.waiting().count() == 2


def test_the_one_that_loses_the_race_leaves_the_rest_alone(monkeypatch):
    _asked()
    other = DcLoan(book="Emma").ask(EVA)
    monkeypatch.setattr(db.session, "scalar", lambda *a, **k: None)
    with pytest.raises(AlreadyPending) as refused:
        DcLoan(book="Dune").ask(EVA)
    assert refused.value.request is None
    monkeypatch.undo()
    db.session.commit()
    assert other.waits and DcLoan.query.count() == 2


def test_the_second_to_decide_sees_what_the_first_did():
    loan = _asked()
    assert loan.waits
    # Another process, which this session has not heard of.
    db.session.execute(
        update(DcLoan).values(status="rejected"),
        execution_options={"synchronize_session": False},
    )
    with pytest.raises(AlreadyDecided, match="rejected"):
        loan.approve(EVA)


def test_a_decision_goes_back_with_what_it_does():
    loan = _asked()
    loan.approve(EVA)
    db.session.rollback()
    assert loan.waits


def test_one_that_expired_is_not_decided_nor_in_the_way():
    late = _asked(expires_at=utcnow() - timedelta(minutes=1))
    assert late.lapsed and DcLoan.waiting().count() == 0
    with pytest.raises(AlreadyDecided, match="expired"):
        late.approve(EVA)
    assert _asked().waits
    assert (late.status, late.decided_at) == ("expired", late.expires_at)


def test_those_past_their_time_are_closed():
    _asked("Emma", expires_at=utcnow() - timedelta(minutes=1))
    _asked("Dune", expires_at=utcnow() + timedelta(days=1))
    assert (DcLoan.expire(), DcLoan.expire()) == (1, 0)
    assert [loan.book for loan in DcLoan.decided()] == ["Emma"]


def test_with_nobody_to_decide_it_says_so():
    assert _asked().approve_unattended().unattended


def test_a_rejected_one_waits_again_and_an_approved_one_does_not():
    loan = _asked()
    loan.reject(EVA, "Not now")
    loan.reopen()
    assert loan.waits and loan.decided_by_id is loan.decision_note is None
    loan.approve(EVA)
    with pytest.raises(AlreadyDecided):
        loan.reopen()


def test_one_taken_back_is_not_decided():
    loan = _asked()
    loan.cancel()
    with pytest.raises(AlreadyDecided, match="cancelled"):
        loan.approve(EVA)


def test_the_trail_has_every_decision(flask_app):
    trail = []
    register_audit_recorder(trail.append, flask_app)
    loan = _asked()
    loan.reject(EVA)
    loan.reopen().approve(EVA)
    assert [e.action for e in trail] == [
        "loan.rejected",
        "loan.reopened",
        "loan.approved",
    ]
    assert trail[0].data == {"about": "book:Dune"} and trail[0].session


def test_what_it_points_at_is_its_subject():
    DcReview(target_type="note", target_id=1).ask(ANA)
    DcReview(target_type="note", target_id=2).ask(ANA)
    with pytest.raises(AlreadyPending):
        DcReview(target_type="note", target_id=1).ask(ANA)


def test_mariadb_refusing_an_old_read_is_a_decision_made_meanwhile(monkeypatch):
    loan = _asked()

    def refuse(*args, **kwargs):
        raise OperationalError("SELECT", {}, Exception(1020, "Record has changed"))

    monkeypatch.setattr(db.session, "scalar", refuse)
    with pytest.raises(AlreadyDecided, match="Somebody else"):
        loan.approve(EVA)


def test_what_is_handed_in_gets_its_answer(flask_app):
    answers = []
    clear_targets()
    offers = {"review": {"decided": lambda loan, *said: answers.append(said)}}
    register_target("loan", DcLoan, label="Loan", title=str, offers=offers)
    loan = _asked()
    assert not has_reviewer() and hand_in(loan, ANA) is False

    register_reviewer(lambda item, by: answer(item, True, note=f"from {by.id}"))
    assert hand_in(loan, ANA) is True
    assert answers == [(True, None, "from 1")]
    assert not may_review(loan, EVA) and authors_of(loan) == set()
    register_reviewer(lambda *_: None, may=lambda item, user: user is EVA)
    assert may_review(loan, EVA) and not may_review(loan, ANA)
    assert not may_review(loan, None)
    hand_over(loan, ANA)
    moved = []
    register_reviewer(lambda *_: None, moved=lambda *what: moved.append(what))
    hand_over(loan, ANA)
    assert moved == [(loan, ANA)]
    offers = {"review": {**offers["review"], "authors": lambda loan: [7]}}
    register_target("loan", DcLoan, label="Loan", title=str, offers=offers)
    assert authors_of(loan) == {7}
    flask_app.extensions.pop("splent_reviewer")

    register_target("loan", DcLoan, label="Loan", title=str, offers={"review"})
    with pytest.raises(ValueError, match="not said"):
        hand_in(loan, ANA)
    register_target("loan", DcLoan, label="Loan", title=str)
    with pytest.raises(LookupError, match="does not offer review"):
        hand_in(loan, ANA)
    clear_targets()
