"""What the config trace calls an overwrite, and which layer wins.

check:product warns once per overwritten key. Flask ships defaults such as
SESSION_COOKIE_NAME = "session", and a feature that configures one of them
(session_redis names the cookie after the product) was reported as
overwriting a value "set by product", so every product with Redis sessions
got a warning about something nobody had set.

A feature's default used to replace what the product's config.py chose,
because the features load after it. The order is now default < product <
environment (configuration/layers.py).
"""

import sys
import types

import pytest
from flask import Flask

from splent_framework.managers.feature_loader import FeatureIntegrator


@pytest.fixture
def app():
    app = Flask("trace_app")
    return app


def _feature(name, values):
    package = types.ModuleType(name)
    package.__path__ = []
    config = types.ModuleType(f"{name}.config")
    config.inject_config = lambda app: app.config.update(values)
    sys.modules[name] = package
    sys.modules[f"{name}.config"] = config
    return name


@pytest.fixture(autouse=True)
def _clean_modules():
    yield
    for name in list(sys.modules):
        if name.startswith("trace_feature_"):
            del sys.modules[name]


def _trace(app):
    return app.extensions["splent_config_trace"]


def test_configuring_a_flask_default_is_not_an_overwrite(app):
    integrator = FeatureIntegrator(app, strict=False)
    integrator._inject_config(
        _feature("trace_feature_session", {"SESSION_COOKIE_NAME": "shop_session"})
    )

    entry = _trace(app)["SESSION_COOKIE_NAME"]
    assert entry["action"] == "added"
    assert entry["source"] == "trace_feature_session"
    assert entry["prev_value"] == "session"


def _product_sets_site_name(app):
    app.config["SITE_NAME"] = "Shop"
    app.extensions["splent_config_trace"] = {
        "SITE_NAME": {"value": "Shop", "source": "product (shop)", "action": "set"}
    }


def test_a_feature_default_does_not_replace_what_the_product_chose(app, monkeypatch):
    monkeypatch.delenv("SITE_NAME", raising=False)
    _product_sets_site_name(app)
    integrator = FeatureIntegrator(app, strict=False)
    integrator._inject_config(_feature("trace_feature_brand", {"SITE_NAME": "Other"}))

    assert app.config["SITE_NAME"] == "Shop"
    entry = _trace(app)["SITE_NAME"]
    assert entry["action"] == "kept"
    assert entry["source"] == "product (shop)"
    assert entry["overruled_source"] == "trace_feature_brand"
    assert entry["overruled_value"] == "Other"


def test_the_environment_wins_over_the_product_and_says_so(app, monkeypatch):
    monkeypatch.setenv("SITE_NAME", "Other")
    _product_sets_site_name(app)
    integrator = FeatureIntegrator(app, strict=False)
    integrator._inject_config(_feature("trace_feature_brand", {"SITE_NAME": "Other"}))

    assert app.config["SITE_NAME"] == "Other"
    entry = _trace(app)["SITE_NAME"]
    assert entry["action"] == "overwritten"
    assert entry["layer"] == "environment"
    assert entry["prev_source"] == "product (shop)"


def test_a_blank_variable_is_not_the_environment(app, monkeypatch):
    monkeypatch.setenv("SITE_NAME", "  ")
    _product_sets_site_name(app)
    integrator = FeatureIntegrator(app, strict=False)
    integrator._inject_config(_feature("trace_feature_brand", {"SITE_NAME": "Other"}))

    assert app.config["SITE_NAME"] == "Shop"


def test_configuring_a_framework_default_is_not_an_overwrite(app, monkeypatch):
    monkeypatch.delenv("MAX_CONTENT_LENGTH", raising=False)
    app.config["MAX_CONTENT_LENGTH"] = 16
    app.extensions["splent_config_trace"] = {
        "MAX_CONTENT_LENGTH": {
            "value": 16,
            "source": "framework default",
            "layer": "framework",
            "action": "set",
        }
    }
    integrator = FeatureIntegrator(app, strict=False)
    integrator._inject_config(
        _feature("trace_feature_media", {"MAX_CONTENT_LENGTH": 64})
    )

    assert app.config["MAX_CONTENT_LENGTH"] == 64
    entry = _trace(app)["MAX_CONTENT_LENGTH"]
    assert entry["action"] == "added"
    assert entry["layer"] == "feature"


def test_changing_a_value_another_feature_set_is_an_overwrite(app, monkeypatch):
    monkeypatch.delenv("CACHE_TTL", raising=False)
    integrator = FeatureIntegrator(app, strict=False)
    integrator._inject_config(_feature("trace_feature_a", {"CACHE_TTL": 10}))
    integrator._inject_config(_feature("trace_feature_b", {"CACHE_TTL": 20}))

    entry = _trace(app)["CACHE_TTL"]
    assert entry["action"] == "overwritten"
    assert entry["prev_source"] == "trace_feature_a"
    assert entry["prev_value"] == 10
