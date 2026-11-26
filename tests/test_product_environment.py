"""The product's [tool.splent.config], as the defaults of the environment.

A deployment's .env is written once, so a key the product added to its
pyproject later never reached the app: it ran on the feature's default, or
the framework's, while the pyproject in its own image said otherwise.
"""

import os

import pytest

from splent_framework import app_factory
from splent_framework.configuration.default_config import Config
from splent_framework.configuration.product_environment import (
    apply_product_config,
    env_text,
)
from splent_framework.site import DEFAULT_TIMEZONE

KEYS = (
    "TIMEZONE",
    "NOTES_PANEL_PREFIX",
    "NOTES_LOCALES",
    "NOTES_ENABLED",
    "NOTES_LIMIT",
    "NOTES_DB_HOST",
    "NOTES_TOKEN",
    "NOTES_TABLE",
)


@pytest.fixture
def product(tmp_path, monkeypatch):
    for key in KEYS:
        monkeypatch.delenv(key, raising=False)
    folder = tmp_path / "hub"
    folder.mkdir()
    (folder / "pyproject.toml").write_text(
        '[project]\nname = "hub"\nversion = "1.0.0"\n\n'
        "[tool.splent.config]\n"
        'TIMEZONE = "America/New_York"\n'
        'NOTES_PANEL_PREFIX = "hub.notes"\n'
        'NOTES_LOCALES = ["en", "es"]\n'
        "NOTES_ENABLED = true\n"
        "NOTES_LIMIT = 20\n"
        'NOTES_DB_HOST = "__PRODUCT___db"\n'
        'NOTES_TOKEN = "<SET>"\n'
        "NOTES_TABLE = { a = 1 }\n"
    )
    monkeypatch.setenv("WORKING_DIR", str(tmp_path))
    monkeypatch.setenv("SPLENT_APP", "hub")
    monkeypatch.delenv("SPLENT_APP_DIR", raising=False)
    yield folder
    for key in KEYS:
        os.environ.pop(key, None)


def test_what_the_environment_leaves_out_comes_from_the_product(product):
    applied = apply_product_config()

    assert sorted(applied) == [
        "NOTES_ENABLED",
        "NOTES_LIMIT",
        "NOTES_LOCALES",
        "NOTES_PANEL_PREFIX",
        "TIMEZONE",
    ]
    assert os.environ["TIMEZONE"] == "America/New_York"
    assert os.environ["NOTES_LOCALES"] == "en,es"
    assert os.environ["NOTES_ENABLED"] == "true"
    assert os.environ["NOTES_LIMIT"] == "20"


def test_a_variable_that_is_set_wins(product, monkeypatch):
    monkeypatch.setenv("TIMEZONE", "Asia/Tokyo")
    monkeypatch.setenv("NOTES_PANEL_PREFIX", "  ")

    applied = apply_product_config()

    assert os.environ["TIMEZONE"] == "Asia/Tokyo"
    # Blank is unset, as everywhere the framework reads the environment.
    assert "NOTES_PANEL_PREFIX" in applied
    assert os.environ["NOTES_PANEL_PREFIX"] == "hub.notes"


def test_container_names_secrets_and_tables_stay_the_deployments(product):
    apply_product_config()

    for key in ("NOTES_DB_HOST", "NOTES_TOKEN", "NOTES_TABLE"):
        assert key not in os.environ


def test_the_framework_config_reads_the_products_time_zone(product):
    apply_product_config()

    assert Config().TIMEZONE == "America/New_York"


def test_without_a_product_nothing_changes(tmp_path, monkeypatch):
    monkeypatch.setenv("WORKING_DIR", str(tmp_path))
    monkeypatch.setenv("SPLENT_APP", "nowhere")

    assert apply_product_config() == []


def test_it_is_the_first_step_and_tests_are_left_alone(product, monkeypatch):
    assert app_factory._PIPELINE[0][0] == "product_environment"

    app_factory.apply_product_environment("testing")
    assert "TIMEZONE" not in os.environ

    app_factory.apply_product_environment("production")
    assert os.environ["TIMEZONE"] == "America/New_York"


def test_a_product_that_names_no_zone_runs_on_utc(monkeypatch):
    monkeypatch.delenv("TIMEZONE", raising=False)

    assert DEFAULT_TIMEZONE == "UTC"
    assert Config().TIMEZONE == "UTC"


@pytest.mark.parametrize(
    "value, text",
    [("x", "x"), (False, "false"), (1.5, "1.5"), (["a", "b"], "a,b")],
)
def test_values_are_written_as_the_merge_writes_them(value, text):
    assert env_text(value) == text


def test_what_an_environment_variable_cannot_hold_is_none():
    assert env_text({"a": 1}) is None
    assert env_text([["a"]]) is None
    assert env_text(["a,b"]) is None
