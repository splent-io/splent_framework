"""refine_service and the refinement declarations (refinement/__init__.py).

Regression tests for the refinement study (refine_study/):

  exp2_overrides (c)
      A feature that declared nothing could refine_service any service.
  e2_services, v1_service_accept, vA_service_order
      Several refiners of one service stacked, and what came out depended on
      which loaded first.

Now a call from a feature of the booted product must be declared in that
feature's [tool.splent.refinement.overrides] services, and a second feature
refining a service another feature already refined is a FeatureError, even
when nothing was declared. Calls from outside any feature package (tests,
scripts, an app without a refinement registry) keep working as before.
"""

import pytest
from flask import Flask

from splent_framework.managers.feature_loader import FeatureError
from splent_framework.refinement import conflicts, refine_service
from splent_framework.refinement.registry import (
    RefinementEntry,
    clear_registry,
    get_registry,
)
from splent_framework.services.service_locator import (
    get_service_class,
    register_service,
)

NOTES = "splent_feature_notes"
TAGS = "splent_feature_notes_tags"
COLOR = "splent_feature_notes_color"


class NotesService:
    __module__ = f"splent_io.{NOTES}.services"

    def describe(self):
        return "notes"


def replacement(feature, name="Replacement", text="+x"):
    def describe(self):
        return super(cls, self).describe() + text

    cls = type(
        name,
        (),
        {"__module__": f"splent_io.{feature}.services", "describe": describe},
    )
    return cls


@pytest.fixture(autouse=True)
def registry():
    clear_registry()
    yield get_registry()
    clear_registry()


@pytest.fixture
def app():
    app = Flask(__name__)
    register_service(app, "NotesService", NotesService)
    return app


def boot(registry, *refiners, services=("NotesService",)):
    """A booted product: NOTES plus the given refiners of it."""
    features = {NOTES: f"splent_io.{NOTES}"}
    for refiner, declared in refiners:
        features[refiner] = f"splent_io.{refiner}"
        registry.register_refiner(
            refiner,
            NOTES,
            refiner_import=f"splent_io.{refiner}",
            base_import=f"splent_io.{NOTES}",
        )
        for service in services if declared else ():
            registry.register(
                RefinementEntry(
                    refiner=refiner,
                    base=NOTES,
                    category="service",
                    target=service,
                    refiner_import=f"splent_io.{refiner}",
                    base_import=f"splent_io.{NOTES}",
                )
            )
    registry.set_features(features)
    registry.mark_ready()


class TestDeclarations:
    def test_a_declared_refiner_refines(self, app, registry):
        boot(registry, (TAGS, True))
        refine_service(app, "NotesService", replacement(TAGS, text="+tags"))
        assert get_service_class(app, "NotesService")().describe() == "notes+tags"

    def test_an_undeclared_refiner_is_refused(self, app, registry):
        boot(registry, (TAGS, False))
        with pytest.raises(FeatureError) as raised:
            refine_service(app, "NotesService", replacement(TAGS))
        assert str(raised.value) == (
            "splent_feature_notes_tags refines the service NotesService without "
            'declaring it. Add { target = "NotesService" } to '
            "[tool.splent.refinement.overrides] services in its pyproject.toml, "
            "so the boot checks it against the other refiners of "
            "splent_feature_notes."
        )
        assert get_service_class(app, "NotesService") is NotesService

    def test_a_feature_that_refines_nothing_is_refused(self, app, registry):
        """exp2_overrides (c): SneakyAuth was accepted without a word."""
        boot(registry)
        registry.set_features(
            {
                **registry.features,
                "splent_feature_sneaky": "splent_io.splent_feature_sneaky",
            }
        )
        with pytest.raises(FeatureError) as raised:
            refine_service(app, "NotesService", replacement("splent_feature_sneaky"))
        message = str(raised.value)
        assert message.startswith(
            "splent_feature_sneaky refines the service NotesService, but it "
            "declares no refinement."
        )
        assert "[tool.splent.refinement]" in message
        assert get_service_class(app, "NotesService") is NotesService

    def test_calls_from_outside_any_feature_keep_working(self, app, registry):
        boot(registry, (TAGS, True))

        class FromATest:
            def describe(self):
                return super().describe() + "+test"

        refine_service(app, "NotesService", FromATest)
        assert get_service_class(app, "NotesService")().describe() == "notes+test"


class TestOneWinner:
    def test_two_declared_refiners_of_one_service_collide(self, app, registry):
        boot(registry, (TAGS, True), (COLOR, True))
        refine_service(app, "NotesService", replacement(TAGS))
        with pytest.raises(FeatureError) as raised:
            refine_service(app, "NotesService", replacement(COLOR))
        expected = conflicts.duplicate_override(
            "services", "NotesService", TAGS, COLOR, NOTES, NOTES
        )
        assert expected.message in str(raised.value)

    def test_two_features_collide_without_any_registry(self, app):
        """e2: five refiners stacked in silence when nothing was declared."""
        refine_service(app, "NotesService", replacement(TAGS))
        merged = get_service_class(app, "NotesService")
        with pytest.raises(
            FeatureError, match="both override the service NotesService"
        ):
            refine_service(app, "NotesService", replacement(COLOR))
        assert get_service_class(app, "NotesService") is merged

    def test_one_feature_may_refine_again(self, app):
        refine_service(app, "NotesService", replacement(TAGS, "A", "+a"))
        refine_service(app, "NotesService", replacement(TAGS, "B", "+b"))
        assert get_service_class(app, "NotesService")().describe() == "notes+a+b"

    def test_each_app_keeps_its_own_record(self, app):
        other = Flask("other")
        register_service(other, "NotesService", NotesService)
        refine_service(app, "NotesService", replacement(TAGS))
        refine_service(other, "NotesService", replacement(COLOR))
        assert get_service_class(other, "NotesService")().describe() == "notes+x"


class TestWhoRefines:
    """The refining feature is the one whose code calls refine_service,
    whatever module the class comes from."""

    def test_a_class_from_elsewhere_is_checked_against_the_caller(self, app, registry):
        boot(registry, (TAGS, False))
        scope = {
            "__name__": f"splent_io.{TAGS}",
            "refine_service": refine_service,
            "app": app,
            "cls": type("Elsewhere", (), {"__module__": "helpers.services"}),
        }
        with pytest.raises(FeatureError, match="without declaring it"):
            exec("refine_service(app, 'NotesService', cls)", scope)
        assert get_service_class(app, "NotesService") is NotesService

    def test_a_declared_caller_owns_a_class_from_another_feature(self, app, registry):
        boot(registry, (TAGS, True))
        scope = {
            "__name__": f"splent_io.{TAGS}",
            "refine_service": refine_service,
            "app": app,
            "cls": replacement(COLOR),
        }
        exec("refine_service(app, 'NotesService', cls)", scope)
        assert app.extensions["splent_service_refiners"] == {"NotesService": TAGS}
