"""The operator's environment has the last word on the deployment.

MAX_CONTENT_LENGTH and SPLENT_COOKIE_SECURE describe the deployment, not the
product. The config classes read them, but a feature's inject_config runs
later and could set either key again, so the factory applies them once more
after the features have loaded.
"""

import pytest

from splent_framework import app_factory

MB = 1024 * 1024


def _feature_sets_its_own(app, **kw):
    # What a feature's inject_config does while the features load.
    app.config["MAX_CONTENT_LENGTH"] = 64 * MB
    app.config["SESSION_COOKIE_SECURE"] = True
    app.config["REMEMBER_COOKIE_SECURE"] = True


def _build(monkeypatch, config_name="production", **env):
    monkeypatch.setenv("SPLENT_APP", "no_such_product_for_factory_tests")
    monkeypatch.setenv("SECRET_KEY", "k" * 48)
    for key in ("SPLENT_COOKIE_SECURE", "MAX_CONTENT_LENGTH"):
        monkeypatch.delenv(key, raising=False)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    steps = []
    for label, step in app_factory._PIPELINE:
        if label == "features":
            steps.append((label, _feature_sets_its_own))
        elif label in ("namespaces", "config", "operator_settings"):
            steps.append((label, step))
    monkeypatch.setattr(app_factory, "_PIPELINE", steps)
    return app_factory.create_splent_app(__name__, config_name)


def test_the_step_runs_after_the_features_and_the_session():
    labels = [label for label, _ in app_factory._PIPELINE]
    assert labels.index("operator_settings") > labels.index("features")
    assert labels.index("operator_settings") > labels.index("sessions")


def test_the_operator_limit_wins_over_a_feature(monkeypatch):
    app = _build(monkeypatch, MAX_CONTENT_LENGTH="8M")

    assert app.config["MAX_CONTENT_LENGTH"] == 8 * MB
    trace = app.extensions["splent_config_trace"]["MAX_CONTENT_LENGTH"]
    assert trace["source"] == "operator environment"
    assert trace["action"] == "set"


def test_a_feature_keeps_its_limit_when_the_operator_says_nothing(monkeypatch):
    app = _build(monkeypatch)

    assert app.config["MAX_CONTENT_LENGTH"] == 64 * MB


def test_a_plain_http_deployment_keeps_cookies_without_secure(monkeypatch):
    app = _build(monkeypatch, SPLENT_COOKIE_SECURE="false")

    assert app.config["SESSION_COOKIE_SECURE"] is False
    assert app.config["REMEMBER_COOKIE_SECURE"] is False
    assert app.config["PREFERRED_URL_SCHEME"] == "http"


@pytest.mark.parametrize("config_name", ["development", "testing"])
def test_the_cookie_switch_stays_a_production_setting(monkeypatch, config_name):
    app = _build(monkeypatch, config_name, SPLENT_COOKIE_SECURE="false")

    # Outside production the variable is not read, as in the config classes.
    assert app.config["SESSION_COOKIE_SECURE"] is True
