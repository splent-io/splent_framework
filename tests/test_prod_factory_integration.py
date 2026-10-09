"""The production defaults reach an app built by the real factory steps.

Each item is tested on its own elsewhere. This builds a production app with
the factory's own pipeline (the database, the features and the session left
out, since they need a server), so a product that only calls
create_splent_app gets every one of them without writing a line.
"""

import io

import pytest
from flask import request, session, url_for

from splent_framework import app_factory

STEPS = ("namespaces", "config", "proxies", "security_headers", "cookie_security")
STEPS += ("static_cache", "error_handlers", "session_cookies")


@pytest.fixture
def app(monkeypatch, tmp_path):
    monkeypatch.setenv("SPLENT_APP", "no_such_product_for_factory_tests")
    monkeypatch.setenv("SECRET_KEY", "k" * 48)
    monkeypatch.setenv("SPLENT_TRUSTED_PROXIES", "1")
    for key in ("SPLENT_COOKIE_SECURE", "MAX_CONTENT_LENGTH", "SPLENT_HSTS_MAX_AGE"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(
        app_factory,
        "_PIPELINE",
        [(label, step) for label, step in app_factory._PIPELINE if label in STEPS],
    )
    (tmp_path / "app.css").write_text("body{}")
    app = app_factory.create_splent_app(__name__, "production")
    app.static_folder = str(tmp_path)

    @app.post("/upload")
    def upload():
        return str(len(request.files["file"].read()))

    @app.get("/link")
    def link():
        return url_for("link", _external=True)

    @app.get("/remember")
    def remember():
        session["seen"] = True
        return "ok"

    return app


def test_production_config_carries_the_defaults(app):
    config = app.config
    assert config["SQLALCHEMY_ENGINE_OPTIONS"]["pool_pre_ping"] is True
    assert config["SQLALCHEMY_ENGINE_OPTIONS"]["pool_recycle"] < 28800
    assert config["MAX_CONTENT_LENGTH"] == 16 * 1024 * 1024
    # Secure follows the request: see test_prod_cookies.py.
    assert config["SPLENT_COOKIE_SECURE"] == "auto"
    assert config["SESSION_COOKIE_SAMESITE"] == "Lax"


def test_a_request_through_the_tls_proxy(app):
    response = app.test_client().get(
        "/link",
        headers={"X-Forwarded-Proto": "https", "X-Forwarded-Host": "example.org"},
    )
    assert response.get_data(as_text=True) == "https://example.org/link"
    assert response.headers["Strict-Transport-Security"] == "max-age=31536000"
    assert response.headers["X-Frame-Options"] == "SAMEORIGIN"
    assert response.headers["X-Content-Type-Options"] == "nosniff"


def test_an_oversized_upload_is_413(app):
    response = app.test_client().post(
        "/upload",
        data={"file": (io.BytesIO(b"x" * (16 * 1024 * 1024 + 1)), "big.bin")},
        content_type="multipart/form-data",
    )
    assert response.status_code == 413


def test_a_versioned_static_url_is_cached(app):
    with app.test_request_context():
        url = url_for("static", filename="app.css")
    assert "?v=" in url
    cache = app.test_client().get(url).headers["Cache-Control"]
    assert "immutable" in cache


def _session_cookie(response):
    return next(
        h for h in response.headers.getlist("Set-Cookie") if h.startswith("session=")
    )


def test_the_session_cookie_is_secure_through_the_tls_proxy(app):
    response = app.test_client().get(
        "/remember",
        headers={"X-Forwarded-Proto": "https"},
        base_url="http://web:5000",
    )
    assert "; Secure" in _session_cookie(response)


def test_the_session_cookie_still_works_over_plain_http(app):
    response = app.test_client().get("/remember", base_url="http://localhost:5591")
    assert "Secure" not in _session_cookie(response)
