"""
Service locator and service refinement (services/service_locator.py and
refinement.refine_service).
"""

import pytest
from flask import Flask

from splent_framework.managers.feature_loader import FeatureError
from splent_framework.refinement import refine_service
from splent_framework.services.BaseService import BaseService
from splent_framework.services.service_locator import (
    get_all_services,
    get_service_class,
    register_service,
    service_proxy,
)


class NotesRepository:
    name = "notes_repo"


class TagsRepository:
    name = "tags_repo"


class NotesService(BaseService):
    def __init__(self):
        super().__init__(NotesRepository())

    def describe(self):
        return "notes"

    def title(self):
        return "base"


@pytest.fixture
def app():
    app = Flask(__name__)
    register_service(app, "NotesService", NotesService)
    return app


# ---------------------------------------------------------------------------
# register_service / get_service_class / service_proxy
# ---------------------------------------------------------------------------


def test_register_and_get_service_class(app):
    assert get_service_class(app, "NotesService") is NotesService
    assert get_all_services(app) == {"NotesService": NotesService}


def test_later_registration_overrides(app):
    class Other(NotesService):
        pass

    register_service(app, "NotesService", Other)
    assert get_service_class(app, "NotesService") is Other


def test_unknown_service_raises_key_error(app):
    with pytest.raises(KeyError, match="not registered"):
        get_service_class(app, "Missing")


def test_service_proxy_resolves_the_current_class_on_each_access(app):
    proxy = service_proxy("NotesService")
    with app.app_context():
        assert proxy.describe() == "notes"

        class Refined(NotesService):
            def describe(self):
                return "refined"

        register_service(app, "NotesService", Refined)
        assert proxy.describe() == "refined"


# ---------------------------------------------------------------------------
# refine_service
# ---------------------------------------------------------------------------


def test_refine_service_merges_and_super_chains(app):
    class NotesServiceWithTags:
        def describe(self):
            return super().describe() + "+tags"

    refine_service(app, "NotesService", NotesServiceWithTags)

    cls = get_service_class(app, "NotesService")
    assert issubclass(cls, NotesService)
    assert issubclass(cls, NotesServiceWithTags)
    svc = cls()
    assert svc.describe() == "notes+tags"
    assert svc.title() == "base"
    assert svc.repository.name == "notes_repo"


def test_refine_service_registers_a_subclass_unchanged(app):
    class NotesServiceWithTags(NotesService):
        def __init__(self):
            BaseService.__init__(self, TagsRepository())

        def describe(self):
            return super().describe() + "+tags"

    refine_service(app, "NotesService", NotesServiceWithTags)

    assert get_service_class(app, "NotesService") is NotesServiceWithTags
    svc = NotesServiceWithTags()
    assert svc.describe() == "notes+tags"
    assert svc.repository.name == "tags_repo"


def test_refine_service_rejects_unrelated_class_with_own_init(app):
    class NotesServiceWithTags(BaseService):
        def __init__(self):
            super().__init__(TagsRepository())

    with pytest.raises(FeatureError) as exc:
        refine_service(app, "NotesService", NotesServiceWithTags)

    message = str(exc.value)
    assert "NotesServiceWithTags" in message
    assert "NotesService" in message
    assert "does not support __init__" in message
    # The base registration is left untouched.
    assert get_service_class(app, "NotesService") is NotesService


def test_refine_service_unknown_base_raises(app):
    class Anything:
        pass

    with pytest.raises(KeyError):
        refine_service(app, "Missing", Anything)


def test_subclass_with_own_init_merges_on_top_of_an_earlier_refinement(app):
    """A refiner that subclasses the original service and defines __init__
    is accepted whichever refiner runs first. Registered unchanged when it
    came first, it used to be rejected once another refiner had merged the
    service, because it is not a subclass of that merged class."""

    class WithTags:
        def describe(self):
            return super().describe() + "+tags"

    class WithOwnRepo(NotesService):
        def __init__(self):
            BaseService.__init__(self, TagsRepository())

        def title(self):
            return "own"

    refine_service(app, "NotesService", WithTags)
    refine_service(app, "NotesService", WithOwnRepo)

    cls = get_service_class(app, "NotesService")
    assert issubclass(cls, WithOwnRepo)
    assert issubclass(cls, WithTags)
    svc = cls()
    assert svc.describe() == "notes+tags"
    assert svc.title() == "own"
    assert svc.repository.name == "tags_repo"


def test_both_orders_give_the_same_behaviour(app):
    class WithTags:
        def describe(self):
            return super().describe() + "+tags"

    class WithOwnRepo(NotesService):
        def __init__(self):
            BaseService.__init__(self, TagsRepository())

    other = Flask("other_order")
    register_service(other, "NotesService", NotesService)

    refine_service(app, "NotesService", WithTags)
    refine_service(app, "NotesService", WithOwnRepo)
    refine_service(other, "NotesService", WithOwnRepo)
    refine_service(other, "NotesService", WithTags)

    for target in (app, other):
        svc = get_service_class(target, "NotesService")()
        assert svc.describe() == "notes+tags"
        assert svc.repository.name == "tags_repo"


def test_unrelated_init_is_still_rejected_after_a_merge(app):
    class WithTags:
        pass

    class Unrelated(BaseService):
        def __init__(self):
            super().__init__(TagsRepository())

    refine_service(app, "NotesService", WithTags)
    merged = get_service_class(app, "NotesService")

    with pytest.raises(FeatureError, match="does not support __init__"):
        refine_service(app, "NotesService", Unrelated)
    assert get_service_class(app, "NotesService") is merged
