"""
Model refinement by mixin injection (refinement/model_extender.py).
"""

import logging

import pytest
import sqlalchemy as sa
from flask import Flask
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy.orm import declared_attr, mapped_column, relationship

import splent_framework.refinement.model_extender as model_extender
from splent_framework.refinement import refine_model

REFINER_MODULE = "splent_io.splent_feature_notes_tags.models"


@pytest.fixture
def db(monkeypatch):
    """An isolated SQLAlchemy instance, so test models never leak."""
    fresh = SQLAlchemy()
    monkeypatch.setattr(model_extender, "db", fresh)
    return fresh


@pytest.fixture
def Notes(db):
    class Notes(db.Model):
        __module__ = "splent_io.splent_feature_notes.models"
        __tablename__ = "notes"
        id = db.Column(db.Integer, primary_key=True)
        title = db.Column(db.String(50))

    class Tag(db.Model):
        __module__ = REFINER_MODULE
        __tablename__ = "tag"
        id = db.Column(db.Integer, primary_key=True)
        name = db.Column(db.String(20))

    # The mapper registry holds classes weakly: keep the test models alive.
    db.test_models = [Notes, Tag]
    return Notes


def _create_all(db):
    app = Flask(__name__)
    app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite://"
    db.init_app(app)
    ctx = app.app_context()
    ctx.push()
    db.create_all()
    return ctx


# ---------------------------------------------------------------------------
# db.Column (the documented kind)
# ---------------------------------------------------------------------------


def test_mixin_with_indexed_column_creates_once(db, Notes):
    class Mixin:
        __module__ = REFINER_MODULE
        tag_id = db.Column(db.Integer, db.ForeignKey("tag.id"), index=True)

    assert refine_model("Notes", Mixin) is True

    table = Notes.__table__
    assert [c.name for c in table.c].count("tag_id") == 1
    assert len([i for i in table.indexes if "tag_id" in i.columns]) == 1
    assert "tag_id" in sa.inspect(Notes).columns

    ctx = _create_all(db)  # duplicate index registration used to break this
    try:
        db.session.add(Notes(title="a", tag_id=None))
        db.session.commit()
    finally:
        ctx.pop()


def test_injected_column_records_the_refiner(db, Notes):
    class Mixin:
        __module__ = REFINER_MODULE
        color = db.Column(db.String(10))

    model_extender.apply_model_mixin("Notes", Mixin)
    assert Notes.__table__.c.color.info["splent_refiner"] == (
        "splent_feature_notes_tags"
    )


def test_refiner_can_be_named_explicitly(db, Notes):
    class Mixin:
        color = db.Column(db.String(10))

    model_extender.apply_model_mixin("Notes", Mixin, refiner="splent_feature_x")
    assert Notes.__table__.c.color.info["splent_refiner"] == "splent_feature_x"


def test_additive_extensions_from_two_refiners(db, Notes):
    class First:
        __module__ = "splent_io.splent_feature_a.models"
        a_col = db.Column(db.Integer)

        def a_method(self):
            return "a"

    class Second:
        __module__ = "splent_io.splent_feature_b.models"
        b_col = db.Column(db.Integer)

        def b_method(self):
            return "b"

    assert refine_model("Notes", First) is True
    assert refine_model("Notes", Second) is True

    note = Notes(title="t", a_col=1, b_col=2)
    assert (note.a_method(), note.b_method()) == ("a", "b")
    assert Notes.__table__.c.a_col.info["splent_refiner"] == "splent_feature_a"
    assert Notes.__table__.c.b_col.info["splent_refiner"] == "splent_feature_b"


def test_reapplying_a_mixin_is_idempotent(db, Notes, caplog):
    """init_feature and the loader both apply the same mixin: the second
    application must succeed silently, relationships included."""

    class Mixin:
        __module__ = REFINER_MODULE
        color = db.Column(db.String(10), index=True)
        tag_id = db.Column(db.Integer, db.ForeignKey("tag.id"))
        tag = relationship("Tag")

        @declared_attr
        def other_tag(cls):
            return relationship("Tag", foreign_keys=[cls.tag_id], viewonly=True)

    assert refine_model("Notes", Mixin) is True
    with caplog.at_level(logging.WARNING, logger=model_extender.__name__):
        assert refine_model("Notes", Mixin) is True
    assert [r.getMessage() for r in caplog.records] == []
    assert [c.name for c in Notes.__table__.c].count("color") == 1


def test_another_refiner_cannot_take_over_a_relationship(db, Notes):
    """It used to be skipped with a warning and refine_model returned False;
    a collision between refiners now stops the start."""
    from splent_framework.managers.feature_loader import FeatureError

    class First:
        __module__ = REFINER_MODULE
        tag = relationship("Tag", primaryjoin="false()", viewonly=True)

    class Second:
        __module__ = "splent_io.splent_feature_other.models"
        tag = relationship("Tag", primaryjoin="false()", viewonly=True)

    assert refine_model("Notes", First) is True
    with pytest.raises(FeatureError, match="both add tag to the model Notes"):
        refine_model("Notes", Second)
    assert Notes.__mapper__.get_property("tag").info["splent_refiner"] == (
        "splent_feature_notes_tags"
    )


def test_missing_model_returns_false(db, Notes):
    class Mixin:
        color = db.Column(db.String(10))

    assert refine_model("NoSuchModel", Mixin) is False


# ---------------------------------------------------------------------------
# P16-06: other attribute kinds
# ---------------------------------------------------------------------------


def test_mixin_relationship_property_and_mapped_column_are_injected(db, Notes):
    class Mixin:
        __module__ = REFINER_MODULE
        tag_id = db.Column(db.Integer, db.ForeignKey("tag.id"))
        tag = relationship("Tag")
        label_text = mapped_column(sa.String(30))

        @property
        def label(self):
            return f"[{self.title}]"

        @classmethod
        def make(cls, title):
            return cls(title=title)

        @staticmethod
        def kind():
            return "note"

        def hello(self):
            return f"hello {self.title}"

    assert refine_model("Notes", Mixin) is True

    assert "label_text" in Notes.__table__.c
    assert Notes.__table__.c.label_text.info["splent_refiner"] == (
        "splent_feature_notes_tags"
    )
    assert "tag" in sa.inspect(Notes).relationships

    note = Notes.make("x")
    assert type(note) is Notes  # bound to the model, not to the mixin
    assert note.label == "[x]"
    assert note.hello() == "hello x"
    assert Notes.kind() == "note"

    ctx = _create_all(db)
    try:
        db.session.execute(sa.text("INSERT INTO tag (id, name) VALUES (1, 'red')"))
        note.tag_id = 1
        note.label_text = "lbl"
        db.session.add(note)
        db.session.commit()
        assert db.session.get(Notes, note.id).tag.name == "red"
    finally:
        ctx.pop()


def test_inherited_mixin_attributes_are_injected(db, Notes):
    class Base:
        __module__ = REFINER_MODULE
        base_col = db.Column(db.Integer)

        def who(self):
            return "base"

    class Mixin(Base):
        __module__ = REFINER_MODULE

        def who(self):
            return "derived"

    assert refine_model("Notes", Mixin) is True
    assert "base_col" in Notes.__table__.c
    assert Notes(title="t").who() == "derived"


def test_declared_attr_column_is_injected(db, Notes):
    class Mixin:
        __module__ = REFINER_MODULE

        @declared_attr
        def owner_id(cls):
            return db.Column(db.Integer)

    assert refine_model("Notes", Mixin) is True
    assert "owner_id" in Notes.__table__.c


def test_unsupported_attributes_are_warned_not_silently_dropped(db, Notes, caplog):
    class Mixin:
        __module__ = REFINER_MODULE
        MAX_TAGS = 5
        pending: sa.orm.Mapped[int]

    with caplog.at_level(logging.WARNING, logger=model_extender.__name__):
        assert refine_model("Notes", Mixin) is False

    text = caplog.text
    assert "MAX_TAGS" in text
    assert "pending" in text
