"""Casting a setting's value, and reading the store once per request.

A bool written ``true`` in an .env, the way TOML writes it, was read as
False while the settings panel showed the box ticked. A color that was not
a string raised instead of falling back. And the per-request memoisation,
the select type and the order of the panel's sidebar had no test at all.
"""

import pytest
from flask import Flask

from splent_framework.services.service_locator import register_service
from splent_framework.settings import settings_schema
from splent_framework.settings.settings_schema import (
    _cast,
    clear_settings_schemas,
    get_config,
    get_schemas,
    register_settings,
)


@pytest.fixture(autouse=True)
def registry():
    clear_settings_schemas()
    yield
    clear_settings_schemas()


class TestBooleans:
    @pytest.mark.parametrize(
        "raw", [True, 1, "1", "true", "True", "TRUE", "yes", "on", " true "]
    )
    def test_the_words_an_env_file_writes_are_booleans(self, raw):
        assert _cast({"type": "bool", "default": False}, raw) is True

    @pytest.mark.parametrize("raw", [False, 0, "0", "false", "no", "off", ""])
    def test_and_the_words_for_off_are_false(self, raw):
        assert _cast({"type": "bool", "default": True}, raw) is False

    @pytest.mark.parametrize("default", [True, 1, "1", "true", "yes", "on"])
    def test_the_default_follows_the_same_rule(self, default):
        assert _cast({"type": "bool", "default": default}, None) is True

    @pytest.mark.parametrize("default", [False, None, "0", "false", ""])
    def test_an_off_default_is_false(self, default):
        assert _cast({"type": "bool", "default": default}, None) is False

    def test_a_true_string_in_app_config_reaches_get_config(self, monkeypatch):
        register_settings(
            "slider",
            "Slider",
            [{"key": "autoplay", "type": "bool", "default": False}],
        )
        monkeypatch.setattr(settings_schema, "_stored_values", lambda: {})
        app = Flask(__name__)
        app.config["SLIDER_AUTOPLAY"] = "true"
        with app.app_context():
            assert get_config("slider")["autoplay"] is True


class TestColors:
    def test_a_valid_color_is_kept(self):
        assert _cast({"type": "color", "default": "#000"}, "#1a2B3c") == "#1a2B3c"

    @pytest.mark.parametrize("raw", ["red", "#12", "1a2b3c", "#zzzzzz", "", None])
    def test_a_malformed_color_falls_back_to_the_default(self, raw):
        assert _cast({"type": "color", "default": "#336699"}, raw) == "#336699"

    @pytest.mark.parametrize("raw", [5, 0x336699, ["#fff"], True])
    def test_a_non_string_color_does_not_raise(self, raw):
        assert _cast({"type": "color", "default": "#336699"}, raw) == "#336699"

    def test_no_default_means_black(self):
        assert _cast({"type": "color"}, "nope") == "#000000"


class TestSelect:
    FIELD = {
        "type": "select",
        "default": "grid",
        "options": [("grid", "Grid"), ("list", "List")],
    }

    def test_a_chosen_option_is_returned(self):
        assert _cast(self.FIELD, "list") == "list"

    def test_nothing_chosen_means_the_default(self):
        assert _cast(self.FIELD, None) == "grid"
        assert _cast(self.FIELD, "") == "grid"


def test_schemas_are_listed_by_title():
    register_settings("zeta", "zeta panel", [])
    register_settings("alpha", "Beta", [])
    register_settings("mid", "Alpha", [])
    assert [s["feature"] for s in get_schemas()] == ["mid", "alpha", "zeta"]


def test_the_store_is_read_once_per_request():
    calls = []

    class FakeSettingsService:
        def all_dict(self):
            calls.append(1)
            return {"search_placeholder": "Buscar"}

    register_settings(
        "search",
        "Search",
        [
            {"key": "placeholder", "type": "text", "default": ""},
            {"key": "nav", "type": "bool", "default": "1"},
        ],
    )
    app = Flask(__name__)
    register_service(app, "SettingsService", FakeSettingsService)

    with app.test_request_context("/"):
        assert get_config("search")["placeholder"] == "Buscar"
        get_config("search")
        get_config("search")
    assert len(calls) == 1

    with app.test_request_context("/"):
        get_config("search")
    assert len(calls) == 2
