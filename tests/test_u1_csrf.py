"""CSRF exemptions made by a feature while it loads.

A token-authenticated API (apikeys, spl_registry) exempts its endpoints
from the CSRF check in ``init_feature``. That only works when the
CSRFProtect instance already exists while the features load. These tests
drive the real ``create_splent_app`` pipeline, with only the steps that
need infrastructure (namespaces, database, logging, feature discovery)
replaced, so the order of the real steps is what is under test.
"""

import pytest
from cachelib import SimpleCache
from flask import Blueprint

from splent_framework import app_factory
from splent_framework.managers import csrf_manager


class _NoOp:
    def __init__(self, *args, **kwargs):
        pass

    def setup_logging(self):
        pass

    @staticmethod
    def init_app(*args, **kwargs):
        pass


def _fake_feature_manager(seen):
    """A FeatureManager that loads one feature: a token API and a form."""

    class FakeFeatureManager:
        def __init__(self, app, strict=False):
            self.app = app

        def register_features(self):
            app = self.app
            # What a session feature contributes: the session backend.
            app.config["SESSION_TYPE"] = "cachelib"
            app.config["SESSION_CACHELIB"] = SimpleCache()
            bp = Blueprint("tokens", __name__)

            def api_create_token():
                return "token"

            def ordinary_form():
                return "saved"

            bp.add_url_rule("/api/token", view_func=api_create_token, methods=["POST"])
            bp.add_url_rule("/form", view_func=ordinary_form, methods=["POST"])
            app.register_blueprint(bp)

            # What splent_feature_apikeys does in init_feature.
            csrf = app.extensions.get("splent_csrf")
            seen.append(csrf)
            if csrf is not None:
                csrf.exempt(api_create_token)

    return FakeFeatureManager


@pytest.fixture
def build_app(monkeypatch):
    monkeypatch.setenv("SPLENT_APP", "nonexistent_product_xyz")
    monkeypatch.setattr(app_factory, "NamespaceManager", _NoOp)
    monkeypatch.setattr(app_factory, "MigrationManager", _NoOp)
    monkeypatch.setattr(app_factory, "LoggingManager", _NoOp)

    def _build(seen=None, config_name="development"):
        seen = [] if seen is None else seen
        monkeypatch.setattr(app_factory, "FeatureManager", _fake_feature_manager(seen))
        return app_factory.create_splent_app("u1_csrf_product", config_name)

    return _build


def test_csrf_is_prepared_before_the_features_load():
    labels = [label for label, _ in app_factory._PIPELINE]
    assert labels.index("csrf_prepare") < labels.index("features")
    assert labels.index("csrf") > labels.index("sessions")


def test_a_feature_can_exempt_a_view_during_init_feature(build_app):
    seen = []
    app = build_app(seen)

    assert seen and seen[0] is not None, "splent_csrf missing while features load"
    client = app.test_client()
    assert client.post("/api/token").status_code == 200
    assert client.post("/form").status_code == 400


def test_a_second_app_in_the_same_process_gets_its_own_exemptions(build_app):
    first_seen, second_seen = [], []
    first = build_app(first_seen)
    second = build_app(second_seen)

    assert first_seen[0] is not second_seen[0]
    assert first.extensions["splent_csrf"] is not second.extensions["splent_csrf"]
    for app in (first, second):
        client = app.test_client()
        assert client.post("/api/token").status_code == 200
        assert client.post("/form").status_code == 400


def test_the_module_helper_exempts_on_the_current_app_only(build_app):
    first = build_app()
    second = build_app()

    def private_api():
        return "ok"

    for app in (first, second):
        app.add_url_rule("/private", view_func=private_api, methods=["POST"])

    with first.app_context():
        csrf_manager.exempt(private_api)

    assert first.test_client().post("/private").status_code == 200
    assert second.test_client().post("/private").status_code == 400


def test_the_module_helper_takes_an_explicit_app(build_app):
    first = build_app()
    second = build_app()

    def explicit_api():
        return "ok"

    for app in (first, second):
        app.add_url_rule("/explicit", view_func=explicit_api, methods=["POST"])

    csrf_manager.exempt(explicit_api, app=second)

    assert first.test_client().post("/explicit").status_code == 400
    assert second.test_client().post("/explicit").status_code == 200


def test_an_import_time_exemption_is_kept_until_an_app_exists(build_app, monkeypatch):
    monkeypatch.setattr(csrf_manager, "_pending_exemptions", [])

    def decorated_api():
        return "ok"

    # No app and no app context: the decorator form used at import time.
    assert csrf_manager.exempt(decorated_api) is decorated_api

    app = build_app()
    app.add_url_rule("/decorated", view_func=decorated_api, methods=["POST"])
    assert app.test_client().post("/decorated").status_code == 200


def test_turned_off_csrf_keeps_the_token_global_empty(build_app):
    seen = []
    app = build_app(seen, config_name="testing")

    assert seen == [None]
    assert "splent_csrf" not in app.extensions
    with app.test_request_context():
        assert app.jinja_env.from_string("{{ csrf_token() }}").render() == ""
    assert app.test_client().post("/form").status_code == 200
