"""Model mixins from several refiners (refinement/model_extender.py).

Regression tests for the refinement study (refine_study/):

  e3, exp1_mixins, exp2_runtime
      Two refiners adding the same column kept the first and dropped the
      second with only a log line; the same method was a silent last-wins;
      a mixin method silently replaced a method of the base model.
  v2_find_model
      The mixin landed on whichever mapped class had the name, even another
      feature's model with the same name.
  vD_undeclared_model
      refine_model from a feature that declares nothing was not even noticed.

Now every collision found while applying a mixin is a FeatureError with the
wording of refinement/conflicts.py, re-applying the same mixin is a silent
no-op, a declared refiner's model is looked up inside its base package, and
an undeclared call is warned about once the product's registry is ready.
"""

import logging
from typing import override

import pytest
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy.orm import relationship

import splent_framework.refinement.model_extender as model_extender
from splent_framework.managers.feature_loader import FeatureError
from splent_framework.refinement import conflicts, refine_model
from splent_framework.refinement.conflicts import MixinAttribute
from splent_framework.refinement.model_extender import (
    REFINER_INFO_KEY,
    apply_model_mixin,
    mixin_attributes,
    model_attributes,
)
from splent_framework.refinement.registry import (
    RefinementEntry,
    clear_registry,
    get_registry,
)

AUTH = "splent_feature_auth"
TWOFA = "splent_feature_auth_2fa"
AUDIT = "splent_feature_auth_audit"


@pytest.fixture
def db(monkeypatch):
    """An isolated SQLAlchemy instance, so test models never leak."""
    fresh = SQLAlchemy()
    monkeypatch.setattr(model_extender, "db", fresh)
    return fresh


@pytest.fixture(autouse=True)
def registry():
    clear_registry()
    yield get_registry()
    clear_registry()


@pytest.fixture
def User(db):
    class User(db.Model):
        __module__ = f"splent_io.{AUTH}.models"
        __tablename__ = "user"
        id = db.Column(db.Integer, primary_key=True)
        email = db.Column(db.String(120))

        def display_name(self):
            return "base:" + (self.email or "")

        def check_password(self, password):
            return password == "real"

    db.test_models = [User]
    return User


def mixin(feature, name="Mixin", **attrs):
    """A mixin class living in ``splent_io.<feature>.models``."""
    return type(name, (), {"__module__": f"splent_io.{feature}.models", **attrs})


def declare(registry, refiner, base, models, *, org="splent_io", features=()):
    """What FeatureManager records for a product: refiner, entries, ready."""
    registry.register_refiner(
        refiner, base, refiner_import=f"{org}.{refiner}", base_import=f"{org}.{base}"
    )
    for target, mixin_name in models.items():
        registry.register(
            RefinementEntry(
                refiner=refiner,
                base=base,
                category="model",
                target=target,
                replacement=mixin_name,
                action="extend",
                refiner_import=f"{org}.{refiner}",
                base_import=f"{org}.{base}",
            )
        )
    known = {refiner: f"{org}.{refiner}", base: f"{org}.{base}"}
    known.update({name: f"{org}.{name}" for name in features})
    registry.set_features({**registry.features, **known})
    registry.mark_ready()


# ---------------------------------------------------------------------------
# Facts about mixins and models
# ---------------------------------------------------------------------------


class TestAttributeFacts:
    def test_kinds_of_what_a_mixin_adds(self, db):
        class Mixin:
            col = db.Column(db.Integer)
            rel = relationship("User")

            def method(self):
                return 1

            @override
            def marked(self):
                return 1

            @property
            @override
            def prop(self):
                return 1

            @classmethod
            def cm(cls):
                return 1

            @staticmethod
            @override
            def sm():
                return 1

            CONSTANT = 3  # not injected, so not a fact

        assert mixin_attributes(Mixin) == {
            "col": MixinAttribute("column"),
            "rel": MixinAttribute("relationship"),
            "method": MixinAttribute("method"),
            "marked": MixinAttribute("method", marked_override=True),
            "prop": MixinAttribute("property", marked_override=True),
            "cm": MixinAttribute("classmethod"),
            "sm": MixinAttribute("staticmethod", marked_override=True),
        }

    def test_model_attributes_leave_out_what_refiners_injected(self, User, db):
        before = model_attributes(User)
        assert {"id", "email", "display_name", "check_password", "query"} <= before

        apply_model_mixin(
            "User",
            mixin(TWOFA, otp=db.Column(db.String(32)), badge=lambda self: "A"),
        )
        assert model_attributes(User) == before


# ---------------------------------------------------------------------------
# Collisions found while applying (e3, exp1_mixins, exp2_runtime)
# ---------------------------------------------------------------------------


class TestCollisions:
    def test_same_column_from_two_refiners_is_an_error(self, User, db):
        two_fa = mixin(TWOFA, "TwoFA", status=db.Column(db.String(10)))
        audit = mixin(
            AUDIT,
            "Audit",
            status=db.Column(db.Integer),
            last_login_ip=db.Column(db.String(45)),
        )
        assert apply_model_mixin("User", two_fa) is True

        with pytest.raises(FeatureError) as raised:
            apply_model_mixin("User", audit)

        expected = conflicts.attribute_twice("User", "status", AUTH, TWOFA, AUDIT)
        assert expected.message in str(raised.value)
        assert str(raised.value).startswith("Cannot apply Audit to the model User.")
        # Nothing of the colliding mixin was applied.
        assert "last_login_ip" not in User.__table__.c
        assert User.__table__.c.status.info[REFINER_INFO_KEY] == TWOFA

    def test_same_method_from_two_refiners_is_an_error(self, User):
        apply_model_mixin("User", mixin(TWOFA, badge=lambda self: "A"))
        with pytest.raises(FeatureError) as raised:
            apply_model_mixin("User", mixin(AUDIT, badge=lambda self: "B"))
        assert conflicts.attribute_twice(
            "User", "badge", AUTH, TWOFA, AUDIT
        ).message in str(raised.value)
        assert User().badge() == "A"

    def test_unmarked_method_cannot_replace_a_base_method(self, User):
        def display_name(self):
            return "twofa"

        with pytest.raises(FeatureError) as raised:
            apply_model_mixin("User", mixin(TWOFA, display_name=display_name))
        expected = conflicts.shadows_base(
            TWOFA, AUTH, "User", "display_name", MixinAttribute("method")
        )
        assert expected.message in str(raised.value)
        assert User(email="x").display_name() == "base:x"

    def test_marked_method_replaces_the_base_method(self, User):
        @override
        def display_name(self):
            return "twofa"

        assert apply_model_mixin("User", mixin(TWOFA, display_name=display_name))
        assert User(email="x").display_name() == "twofa"

    def test_two_refiners_overriding_one_base_method_is_an_error(self, User):
        @override
        def first(self):
            return "first"

        @override
        def second(self):
            return "second"

        apply_model_mixin("User", mixin(TWOFA, display_name=first))
        with pytest.raises(FeatureError, match="both add display_name"):
            apply_model_mixin("User", mixin(AUDIT, display_name=second))
        assert User().display_name() == "first"

    def test_a_column_cannot_take_a_base_column(self, User, db):
        """exp2_runtime: MixinEmailClash.email over the base's email."""
        with pytest.raises(FeatureError) as raised:
            apply_model_mixin("User", mixin(TWOFA, email=db.Column(db.String(10))))
        assert "cannot replace a column of its base" in str(raised.value)
        assert User.__table__.c.email.type.length == 120

    def test_a_relationship_cannot_be_taken_over(self, User, db):
        apply_model_mixin(
            "User",
            mixin(
                TWOFA, peer=relationship("User", primaryjoin="false()", viewonly=True)
            ),
        )
        with pytest.raises(FeatureError, match="both add peer"):
            apply_model_mixin(
                "User",
                mixin(
                    AUDIT,
                    peer=relationship("User", primaryjoin="false()", viewonly=True),
                ),
            )

    def test_every_collision_is_listed_at_once(self, User, db):
        with pytest.raises(FeatureError) as raised:
            apply_model_mixin(
                "User",
                mixin(
                    TWOFA,
                    email=db.Column(db.String(10)),
                    check_password=lambda self, p: True,
                ),
            )
        text = str(raised.value)
        assert "User.email" in text and "User.check_password" in text

    def test_reapplying_the_same_mixin_is_a_silent_no_op(self, User, db, caplog):
        """Refiners call refine_model in init_feature as well as through the
        declaration; methods are no longer copied a second time either."""
        two_fa = mixin(
            TWOFA, "TwoFA", otp=db.Column(db.String(32)), badge=lambda self: "A"
        )
        apply_model_mixin("User", two_fa, refiner=TWOFA)
        apply_model_mixin("User", mixin(AUDIT, last_ip=db.Column(db.String(45))))

        with caplog.at_level(logging.WARNING, logger=model_extender.__name__):
            assert refine_model("User", two_fa) is True
        assert caplog.records == []
        assert [c.name for c in User.__table__.c].count("otp") == 1

    def test_one_refiner_defining_an_attribute_twice_is_an_error(self, User):
        apply_model_mixin("User", mixin(TWOFA, "First", badge=lambda self: "1"))
        with pytest.raises(FeatureError, match="defines badge in First and in Second"):
            apply_model_mixin("User", mixin(TWOFA, "Second", badge=lambda self: "2"))


# ---------------------------------------------------------------------------
# Finding the target model (v2_find_model, vD_undeclared_model)
# ---------------------------------------------------------------------------


@pytest.fixture
def two_projects(db):
    class Project(db.Model):
        __module__ = "splent_io.splent_feature_projects.models"
        __tablename__ = "project"
        id = db.Column(db.Integer, primary_key=True)

    first = Project

    class Project(db.Model):  # noqa: F811 - the second feature's own Project
        __module__ = "splent_io.splent_feature_crm.models"
        __tablename__ = "crm_project"
        id = db.Column(db.Integer, primary_key=True)

    db.test_models = [first, Project]
    return first, Project


class TestTargetModel:
    RESEARCH = "splent_feature_research_projects"

    def test_declared_refiner_extends_the_model_of_its_base(
        self, db, two_projects, registry
    ):
        projects_model, crm_model = two_projects
        declare(
            registry,
            self.RESEARCH,
            "splent_feature_projects",
            {"Project": "ResearchProjectMixin"},
        )
        research = mixin(
            self.RESEARCH, "ResearchProjectMixin", acronym=db.Column(db.String(64))
        )

        assert refine_model("Project", research) is True
        assert "acronym" in projects_model.__table__.c
        assert "acronym" not in crm_model.__table__.c

    def test_an_ambiguous_name_is_an_error(self, db, two_projects):
        research = mixin(self.RESEARCH, field_x=db.Column(db.String(5)))
        with pytest.raises(FeatureError) as raised:
            refine_model("Project", research)
        text = str(raised.value)
        assert "splent_io.splent_feature_projects.models.Project" in text
        assert "splent_io.splent_feature_crm.models.Project" in text
        assert self.RESEARCH in text
        assert "[tool.splent.refinement]" in text

    def test_undeclared_call_warns_once_the_registry_is_ready(
        self, User, db, registry, caplog
    ):
        rogue = "splent_feature_rogue"
        registry.set_features({AUTH: f"splent_io.{AUTH}", rogue: f"splent_io.{rogue}"})
        registry.mark_ready()

        with caplog.at_level(logging.WARNING, logger=model_extender.__name__):
            assert refine_model(
                "User", mixin(rogue, "RogueMixin", nickname=db.Column(db.String(30)))
            )
        warnings = [r.getMessage() for r in caplog.records]
        assert len(warnings) == 1
        assert rogue in warnings[0] and "RogueMixin" in warnings[0]
        assert "[tool.splent.refinement" in warnings[0]

    def test_no_warning_outside_a_product(self, User, db, caplog):
        with caplog.at_level(logging.WARNING, logger=model_extender.__name__):
            assert refine_model(
                "User", mixin("splent_feature_rogue", x=db.Column(db.Integer))
            )
        assert caplog.records == []

    def test_undeclared_feature_shadowing_the_base_is_an_error(self, User, db):
        """vD: RogueMixin.check_password made every password valid."""
        rogue = mixin(
            "splent_feature_rogue",
            "RogueMixin",
            nickname=db.Column(db.String(30)),
            check_password=lambda self, password: True,
        )
        with pytest.raises(FeatureError, match="User.check_password"):
            refine_model("User", rogue)
        assert User().check_password("wrong") is False
        assert "nickname" not in User.__table__.c


SHARED = "splent_feature_shared"


def shared_mixin(db):
    """A mixin defined in another feature's module, re-exported by a refiner."""
    return type(
        "SharedMixin",
        (),
        {
            "__module__": f"splent_io.{SHARED}.mixins",
            "tagged": db.Column(db.Integer),
        },
    )


class TestWhoApplies:
    """The refiner applying a mixin is the feature whose code calls
    refine_model, then the refiner that declares that mixin for the model,
    and only last the feature the mixin's module belongs to."""

    def test_refine_model_names_the_calling_feature(self, User, db, registry):
        Shared = shared_mixin(db)
        declare(registry, TWOFA, AUTH, {"User": "SharedMixin"}, features=[SHARED])
        assert apply_model_mixin("User", Shared, refiner=TWOFA) is True

        scope = {"__name__": f"splent_io.{TWOFA}", "refine_model": refine_model}
        scope["Shared"] = Shared
        exec("applied = refine_model('User', Shared)", scope)

        assert scope["applied"] is True
        assert User.__table__.c.tagged.info[REFINER_INFO_KEY] == TWOFA

    def test_the_declaring_refiner_comes_before_the_mixin_module(
        self, User, db, registry, caplog
    ):
        Shared = shared_mixin(db)
        declare(registry, TWOFA, AUTH, {"User": "SharedMixin"}, features=[SHARED])
        with caplog.at_level(logging.WARNING):
            assert apply_model_mixin("User", Shared) is True
            assert apply_model_mixin("User", Shared, refiner=TWOFA) is True

        assert User.__table__.c.tagged.info[REFINER_INFO_KEY] == TWOFA
        assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


class TestColumnNames:
    def test_two_refiners_naming_one_column_name_it(self, User, db):
        apply_model_mixin("User", mixin(TWOFA, "TwoFA", bar=db.Column(db.Integer)))
        with pytest.raises(FeatureError) as raised:
            apply_model_mixin(
                "User", mixin(AUDIT, "Audit", foo=db.Column("bar", db.Integer))
            )
        expected = conflicts.attribute_twice(
            "User", "foo", AUTH, TWOFA, AUDIT, column="bar"
        )
        assert expected.message in str(raised.value)
        assert expected.target == "User.bar"
        assert "column bar" in expected.message

    def test_a_column_named_like_a_base_column_names_it(self, User, db):
        with pytest.raises(FeatureError) as raised:
            apply_model_mixin(
                "User", mixin(TWOFA, mail2=db.Column("email", db.String(9)))
            )
        message = str(raised.value)
        assert "already defines User.email" in message
        assert "mail2" in message
