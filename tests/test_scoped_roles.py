"""Who has a role over something, through what it is in."""

from types import SimpleNamespace

import pytest
from flask import Flask

from splent_framework.db import db
from splent_framework.managers.locale_manager import LocaleManager
from splent_framework.roles import (
    clear_role_holders,
    has_role_over,
    register_role_holders,
    role_label,
    role_pairs,
    roles_anywhere,
    roles_over,
    who_has,
)
from splent_framework.targets import clear_targets, register_target

ANA, EVA, LEO = (SimpleNamespace(id=n, active=True) for n in (1, 2, 3))


class SrPlace(db.Model):
    """A task in a group, a group in an edition: anything in another."""

    id = db.Column(db.Integer, primary_key=True)
    parent_id = db.Column(db.Integer, db.ForeignKey("sr_place.id"))
    parent = db.relationship("SrPlace", remote_side=[id], post_update=True)
    people = db.Column(db.JSON, default=list)


class SrOther(db.Model):
    id = db.Column(db.Integer, primary_key=True)


@pytest.fixture
def task(flask_app):
    clear_targets()
    clear_role_holders()
    register_target(
        "place", SrPlace, label="Place", title=str, scope=lambda place: place.parent
    )
    register_role_holders("place", lambda place: [tuple(p) for p in place.people])
    edition = SrPlace(people=[[3, "president"], [2, "coordinator"]])
    group = SrPlace(parent=edition, people=[[1, "coordinator"], [2, "member"]])
    task = SrPlace(parent=group)
    db.session.add_all([edition, group, task])
    db.session.commit()
    yield task
    clear_targets()
    clear_role_holders()


def test_a_role_reaches_everything_inside(task):
    assert who_has("president", task) == [LEO.id]
    assert who_has("coordinator", task) == [ANA.id, EVA.id]
    assert who_has("secretary", task) == []


def test_it_does_not_reach_what_is_outside(task):
    edition = task.parent.parent
    assert who_has("coordinator", edition) == [EVA.id]
    assert not has_role_over(ANA, "coordinator", edition)


def test_somebody_has_the_roles_of_every_scope(task):
    assert roles_over(EVA, task) == {"member", "coordinator"}
    assert has_role_over(ANA, "coordinator", task)


@pytest.mark.parametrize(
    "user", [None, SimpleNamespace(), SimpleNamespace(id=1, active=False)]
)
def test_without_an_active_account_there_is_no_role(task, user):
    assert roles_over(user, task) == set()


def test_several_features_keep_roles_of_the_same(task):
    def more(place):
        return [(ANA.id, "judge")]

    register_role_holders("place", more)
    register_role_holders("place", more)
    assert who_has("judge", task) == [ANA.id]
    assert who_has("president", task) == [LEO.id]


def test_things_in_a_circle_do_not_hang(task):
    task.parent.parent.parent = task
    db.session.commit()
    assert who_has("president", task) == [LEO.id]


def test_a_thing_nobody_declared_is_said(task):
    with pytest.raises(LookupError, match="SrOther"):
        who_has("president", SrOther())


def test_a_kind_without_roles_has_nobody(task):
    register_target("other", SrOther, label="Other", title=str)
    assert who_has("president", SrOther(id=1)) == []


def test_many_at_once_ask_each_group_once(task):
    asked = []
    register_role_holders("place", lambda place: asked.append(place.id) or [])
    twin = SrPlace(parent=task.parent)
    db.session.add(twin)
    db.session.commit()
    pairs = [(1, "coordinator"), (2, "member"), (3, "president"), (2, "coordinator")]
    assert role_pairs([task, twin]) == [pairs, pairs]
    assert len(asked) == len(set(asked)) == 4


def test_the_roles_of_somebody_anywhere(task):
    assert roles_anywhere(ANA) is None
    clear_role_holders()
    assert roles_anywhere(ANA) == set()
    register_role_holders("place", lambda p: [], of=lambda id: ["judge"] * (id == 1))
    assert roles_anywhere(ANA) == {"judge"} and roles_anywhere(EVA) == set()


def test_what_a_role_is_called():
    app = Flask(__name__)
    LocaleManager(app)
    with app.test_request_context():
        assert role_label("coordinator") == "Coordinator"
        assert role_label("head_of_area") == "Head of area"
