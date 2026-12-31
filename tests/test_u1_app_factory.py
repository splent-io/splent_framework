"""The app factory's fixed initialisation pipeline.

The order is the contract documented in application-initialization.md.
CSRF exemptions made by features were silently dropped because the CSRF
step ran after the features, an ordering bug that a test of the sequence
would have caught.
"""

import logging

import pytest

from splent_framework import app_factory

DOCUMENTED_SEQUENCE = [
    "product_environment",
    "namespaces",
    "config",
    "instance",
    "proxies",
    "security_headers",
    "cookie_security",
    "static_cache",
    "database",
    "logging",
    "error_handlers",
    "api",
    "locale",
    "jinja_context",
    "csrf_prepare",
    "features",
    "ui",
    "storage",
    "sitemap",
    "instance_sessions",
    "sessions",
    "session_cookies",
    "operator_settings",
    "keys",
    "cookie_policy",
    "tasks",
    "schedule",
    "csrf",
    "instances",
    "health",
]


def test_pipeline_order_matches_the_documented_sequence():
    assert [label for label, _ in app_factory._PIPELINE] == DOCUMENTED_SEQUENCE


def test_every_step_runs_in_order_with_the_factory_arguments(monkeypatch):
    calls = []

    def step(label):
        def run(app, **kw):
            calls.append((label, kw))

        return run

    monkeypatch.setattr(
        app_factory,
        "_PIPELINE",
        [(label, step(label)) for label in DOCUMENTED_SEQUENCE],
    )
    app = app_factory.create_splent_app(
        "u1_factory_product", "testing", strict=True, extra_context={"X": 1}
    )

    assert app.import_name == "u1_factory_product"
    assert [label for label, _ in calls] == DOCUMENTED_SEQUENCE
    kwargs = calls[0][1]
    assert kwargs["config_name"] == "testing"
    assert kwargs["strict"] is True
    assert kwargs["context"]["X"] == 1
    assert "SPLENT_APP" in kwargs["context"]


def test_a_failing_step_is_logged_and_reraised(monkeypatch, caplog):
    reached = []

    def ok(app, **kw):
        reached.append("ok")

    def boom(app, **kw):
        raise ValueError("step exploded")

    def never(app, **kw):
        reached.append("never")

    monkeypatch.setattr(
        app_factory,
        "_PIPELINE",
        [("first", ok), ("features", boom), ("after", never)],
    )

    with caplog.at_level(logging.ERROR, logger=app_factory.__name__):
        with pytest.raises(ValueError, match="step exploded"):
            app_factory.create_splent_app("u1_factory_product", "testing")

    assert reached == ["ok"]
    assert "Failed to initialise: features" in caplog.text
