"""The security headers every SPLENT response carries.

The rehearsal found none: no X-Frame-Options (the admin and token pages
could be framed), no nosniff, no Referrer-Policy, no HSTS, and pages of
signed-in users that a cache could keep.
"""

import logging
import os

import pytest
from flask import Flask, jsonify, make_response
from flask_login import LoginManager, UserMixin, current_user, login_user, logout_user

from splent_framework.managers.proxy_manager import CONFIG_KEY, ProxyManager
from splent_framework.managers.security_headers_manager import (
    DEFAULT_PERMISSIONS_POLICY,
    SecurityHeadersManager,
)
from splent_framework.managers.static_cache_manager import StaticCacheManager

SETTINGS = (
    "SPLENT_SECURITY_HEADERS",
    "SPLENT_FRAME_OPTIONS",
    "SPLENT_REFERRER_POLICY",
    "SPLENT_PERMISSIONS_POLICY",
    "SPLENT_HSTS_MAX_AGE",
    "SPLENT_HSTS_INCLUDE_SUBDOMAINS",
    "SPLENT_HSTS_PRELOAD",
    "SPLENT_CONTENT_SECURITY_POLICY",
    "SPLENT_CSP_REPORT_ONLY",
    "SPLENT_NO_STORE_SIGNED_IN",
    CONFIG_KEY,
)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for key in SETTINGS:
        monkeypatch.delenv(key, raising=False)


class _User(UserMixin):
    id = "1"


@pytest.fixture
def app(tmp_path):
    static = tmp_path / "static"
    static.mkdir()
    (static / "app.css").write_text("body{}")
    app = Flask(__name__, static_folder=str(static))
    app.config["SECRET_KEY"] = "test"
    login = LoginManager(app)
    login.user_loader(lambda user_id: _User() if user_id == "1" else None)
    ProxyManager.init_app(app)
    SecurityHeadersManager.init_app(app)
    StaticCacheManager.init_app(app)

    @app.route("/")
    def home():
        return "<p>hi</p>"

    @app.route("/me")
    def me():
        return f"<p>{current_user.is_authenticated}</p>"

    @app.route("/login")
    def login_view():
        login_user(_User())
        return "in"

    @app.route("/logout")
    def logout_view():
        logout_user()
        return "out"

    @app.route("/embed")
    def embed():
        response = make_response("embeddable")
        response.headers["X-Frame-Options"] = "ALLOW-FROM https://partner.example"
        return response

    @app.route("/cached")
    def cached():
        response = jsonify(ok=True)
        response.cache_control.private = True
        response.cache_control.max_age = 60
        return response

    return app


def _get(app, path="/", **kwargs):
    return app.test_client().get(path, **kwargs)


class TestAlwaysOn:
    def test_the_baseline_headers(self, app):
        headers = _get(app).headers
        assert headers["X-Content-Type-Options"] == "nosniff"
        assert headers["X-Frame-Options"] == "SAMEORIGIN"
        assert headers["Referrer-Policy"] == "strict-origin-when-cross-origin"
        assert headers["Permissions-Policy"] == DEFAULT_PERMISSIONS_POLICY
        assert "camera=()" in DEFAULT_PERMISSIONS_POLICY

    def test_also_on_errors_and_assets(self, app):
        for path in ("/nowhere", "/static/app.css"):
            headers = _get(app, path).headers
            assert headers["X-Content-Type-Options"] == "nosniff"
            assert headers["X-Frame-Options"] == "SAMEORIGIN"

    def test_a_product_without_its_csp_table_only_reports(self, app):
        headers = _get(app).headers
        assert "Content-Security-Policy" not in headers
        assert "default-src 'self'" in headers["Content-Security-Policy-Report-Only"]

    def test_a_header_the_view_set_is_kept(self, app):
        headers = _get(app, "/embed").headers
        assert headers["X-Frame-Options"] == "ALLOW-FROM https://partner.example"


class TestSettings:
    def test_frame_options_deny_and_off(self, app):
        app.config["SPLENT_FRAME_OPTIONS"] = "deny"
        assert _get(app).headers["X-Frame-Options"] == "DENY"
        app.config["SPLENT_FRAME_OPTIONS"] = "off"
        assert "X-Frame-Options" not in _get(app).headers

    def test_the_environment_sets_what_the_config_leaves_out(self, app, monkeypatch):
        monkeypatch.setenv("SPLENT_REFERRER_POLICY", "no-referrer")
        assert _get(app).headers["Referrer-Policy"] == "no-referrer"
        app.config["SPLENT_REFERRER_POLICY"] = "same-origin"
        assert _get(app).headers["Referrer-Policy"] == "same-origin"

    def test_permissions_policy_is_replaceable(self, app):
        app.config["SPLENT_PERMISSIONS_POLICY"] = "geolocation=(self)"
        assert _get(app).headers["Permissions-Policy"] == "geolocation=(self)"

    def test_csp_is_opt_in(self, app):
        app.config["SPLENT_CONTENT_SECURITY_POLICY"] = "frame-ancestors 'self'"
        assert _get(app).headers["Content-Security-Policy"] == "frame-ancestors 'self'"

    def test_csp_report_only(self, app, monkeypatch):
        monkeypatch.setenv("SPLENT_CONTENT_SECURITY_POLICY", "default-src 'self'")
        monkeypatch.setenv("SPLENT_CSP_REPORT_ONLY", "true")
        headers = _get(app).headers
        assert headers["Content-Security-Policy-Report-Only"] == "default-src 'self'"
        assert "Content-Security-Policy" not in headers

    def test_the_whole_policy_can_be_left_to_the_proxy(self, app, monkeypatch):
        monkeypatch.setenv("SPLENT_SECURITY_HEADERS", "false")
        headers = _get(app, base_url="https://example.org").headers
        for name in (
            "X-Content-Type-Options",
            "X-Frame-Options",
            "Referrer-Policy",
            "Permissions-Policy",
            "Strict-Transport-Security",
        ):
            assert name not in headers


class TestHsts:
    def test_not_over_plain_http(self, app):
        assert "Strict-Transport-Security" not in _get(app).headers

    def test_over_https(self, app):
        headers = _get(app, base_url="https://example.org").headers
        assert headers["Strict-Transport-Security"] == "max-age=31536000"

    def test_configurable(self, app):
        app.config["SPLENT_HSTS_MAX_AGE"] = 600
        app.config["SPLENT_HSTS_INCLUDE_SUBDOMAINS"] = True
        app.config["SPLENT_HSTS_PRELOAD"] = "true"
        headers = _get(app, base_url="https://example.org").headers
        assert (
            headers["Strict-Transport-Security"]
            == "max-age=600; includeSubDomains; preload"
        )

    def test_zero_turns_it_off(self, app, monkeypatch):
        monkeypatch.setenv("SPLENT_HSTS_MAX_AGE", "0")
        headers = _get(app, base_url="https://example.org").headers
        assert "Strict-Transport-Security" not in headers

    def test_through_a_trusted_tls_proxy(self, tmp_path, monkeypatch):
        monkeypatch.setenv(CONFIG_KEY, "1")
        app = Flask(__name__)
        ProxyManager.init_app(app)
        SecurityHeadersManager.init_app(app)
        app.route("/")(lambda: "ok")
        headers = _get(app, headers={"X-Forwarded-Proto": "https"}).headers
        assert headers["Strict-Transport-Security"] == "max-age=31536000"

    def test_not_from_a_header_the_app_does_not_trust(self, app, caplog):
        with caplog.at_level(logging.WARNING):
            for _ in range(3):
                headers = _get(app, headers={"X-Forwarded-Proto": "https"}).headers
                assert "Strict-Transport-Security" not in headers
        warnings = [r for r in caplog.records if CONFIG_KEY in r.getMessage()]
        # Said once, so a busy site does not fill its log with it.
        assert len(warnings) == 1

    def test_no_warning_for_a_plain_request(self, app, caplog):
        with caplog.at_level(logging.WARNING):
            _get(app)
        assert not [r for r in caplog.records if CONFIG_KEY in r.getMessage()]


class TestSignedInPagesAreNotStored:
    def test_anonymous_pages_keep_the_default(self, app):
        assert "no-store" not in (_get(app).headers.get("Cache-Control") or "")

    def test_a_page_for_a_signed_in_user_is_no_store(self, app):
        client = app.test_client()
        client.get("/login")
        for path in ("/me", "/", "/nowhere"):
            response = client.get(path)
            assert "no-store" in response.headers["Cache-Control"], path
            assert "Cookie" in response.headers["Vary"]

    def test_after_logout_the_default_returns(self, app):
        client = app.test_client()
        client.get("/login")
        client.get("/logout")
        assert "no-store" not in (client.get("/").headers.get("Cache-Control") or "")

    def test_a_view_that_chose_its_caching_keeps_it(self, app):
        client = app.test_client()
        client.get("/login")
        cache_control = client.get("/cached").headers["Cache-Control"]
        assert "no-store" not in cache_control
        assert "max-age=60" in cache_control

    def test_assets_stay_cacheable_for_a_signed_in_user(self, app):
        client = app.test_client()
        client.get("/login")
        version = int(os.path.getmtime(os.path.join(app.static_folder, "app.css")))
        cache_control = client.get(f"/static/app.css?v={version}").headers[
            "Cache-Control"
        ]
        assert "no-store" not in cache_control
        assert "max-age=31536000" in cache_control

    def test_can_be_turned_off(self, app):
        app.config["SPLENT_NO_STORE_SIGNED_IN"] = False
        client = app.test_client()
        client.get("/login")
        assert "no-store" not in (client.get("/me").headers.get("Cache-Control") or "")
