"""The admin resource registry, what admin-resources.md promises about it."""

import logging

import pytest

from splent_framework.admin import registry
from splent_framework.admin.registry import (
    clear_admin_resources,
    get_admin_groups,
    get_admin_resource,
    get_admin_resource_for_model,
    get_admin_resources,
    register_admin_resource,
)


class Project:
    pass


class Page:
    pass


class Member:
    pass


@pytest.fixture(autouse=True)
def isolated_registry():
    saved = dict(registry._resources)
    registry._resources.clear()
    yield
    registry._resources.clear()
    registry._resources.update(saved)


class TestDefaults:
    def test_defaults_follow_the_model_name(self):
        res = register_admin_resource(Project)
        assert res.name == "project"
        assert res.label == "Project"
        assert res.label_plural == "Projects"
        assert res.model_name == "Project"
        assert res.icon == "file"
        assert res.group == "Content"
        assert res.order == 100
        assert res.list_columns is None
        assert res.search_fields == []
        assert res.field_widgets == {}
        assert res.readonly_fields == []
        assert res.scope == {}
        assert res.create_defaults == {}
        assert res.feature is None

    def test_a_label_gives_the_plural_unless_one_is_given(self):
        assert register_admin_resource(Member, label="Person").label_plural == (
            "Persons"
        )
        assert (
            register_admin_resource(
                Member, name="people", label="Person", label_plural="People"
            ).label_plural
            == "People"
        )

    def test_mutable_defaults_are_not_shared(self):
        a = register_admin_resource(Project)
        b = register_admin_resource(Member)
        a.search_fields.append("title")
        assert b.search_fields == []


class TestRegistering:
    def test_a_resource_is_readable_by_name(self):
        res = register_admin_resource(Project)
        assert get_admin_resource("project") is res
        assert get_admin_resource("nothing") is None

    def test_the_last_registration_of_a_name_wins(self):
        register_admin_resource(Project, label="First")
        second = register_admin_resource(Project, label="Second")
        assert get_admin_resources() == {"project": second}

    def test_resources_keep_insertion_order(self):
        register_admin_resource(Project)
        register_admin_resource(Member)
        assert list(get_admin_resources()) == ["project", "member"]

    def test_clear_empties_the_registry(self):
        register_admin_resource(Project)
        clear_admin_resources()
        assert get_admin_resources() == {}
        assert get_admin_groups() == {}


class TestGroups:
    def test_groups_are_bucketed_and_sorted_by_order_then_label(self):
        register_admin_resource(Project, label="Zeta", order=10)
        register_admin_resource(Member, label="Beta", order=20, group="People")
        register_admin_resource(Page, name="b", label="Beta", order=20)
        register_admin_resource(Page, name="a", label="Alpha", order=20)

        groups = get_admin_groups()
        assert set(groups) == {"Content", "People"}
        assert [r.name for r in groups["Content"]] == ["project", "a", "b"]
        assert [r.name for r in groups["People"]] == ["member"]


class TestLookupByModel:
    def test_a_model_backing_one_resource_is_found(self):
        res = register_admin_resource(Project)
        assert get_admin_resource_for_model("Project") is res

    def test_an_unregistered_model_is_not_found(self):
        assert get_admin_resource_for_model("Project") is None

    def test_model_lookup_refuses_a_model_behind_several_resources(self, caplog):
        """admin-resources.md registers one model several times with a
        different scope each. Answering with the first would put a record
        created through the second into the first one's scope, so scoped
        resources are resolved by name and the model lookup says so."""
        register_admin_resource(
            Page,
            name="event_page",
            scope={"collection": "event"},
            create_defaults={"collection": "event"},
        )
        register_admin_resource(
            Page,
            name="info_page",
            scope={"collection": "info"},
            create_defaults={"collection": "info"},
        )

        with caplog.at_level(logging.WARNING, logger=registry.__name__):
            assert get_admin_resource_for_model("Page") is None

        warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
        assert warnings
        message = warnings[0].getMessage()
        assert "event_page" in message and "info_page" in message

        assert get_admin_resource("event_page").scope == {"collection": "event"}
        assert get_admin_resource("info_page").scope == {"collection": "info"}


def test_a_model_its_feature_keeps_for_itself_is_internal():
    from splent_framework.admin import INTERNAL, is_internal

    class Token:
        __admin_internal__ = True

    class Post:
        pass

    assert INTERNAL == "__admin_internal__"
    assert is_internal(Token)
    assert not is_internal(Post)
