"""Session and remember-me cookies in production, behind a TLS proxy.

The rehearsal saw ``session=...; HttpOnly; Path=/; SameSite=Lax`` over TLS,
with no Secure: a browser would also send it over plain HTTP. Both cookies
are now HttpOnly and SameSite=Lax, and Secure whenever the request reached
the app over HTTPS, directly or through a trusted proxy. SPLENT_COOKIE_SECURE
forces it: true always, false never. Left unset ("auto"), the same image
behind TLS gets Secure cookies and served over plain HTTP on a laptop (the
production tutorial, a local rehearsal) still lets people sign in.
"""

import pytest
from flask import Flask, url_for
from flask_login import LoginManager, UserMixin, login_user

from splent_framework.configuration.default_config import (
    DevelopmentConfig,
    ProductionConfig,
)
from splent_framework.managers.cookie_security_manager import CookieSecurityManager
from splent_framework.managers.proxy_manager import CONFIG_KEY, ProxyManager


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("SECRET_KEY", "k" * 48)
    monkeypatch.delenv("SPLENT_COOKIE_SECURE", raising=False)
    monkeypatch.delenv("MAX_CONTENT_LENGTH", raising=False)
    monkeypatch.delenv(CONFIG_KEY, raising=False)


def _mapping(config):
    return {k: getattr(config, k) for k in dir(config) if k.isupper()}


class TestProductionDefaults:
    def test_the_cookies_follow_the_request_by_default(self):
        config = ProductionConfig()
        assert config.SPLENT_COOKIE_SECURE == "auto"
        assert config.SESSION_COOKIE_HTTPONLY is True
        assert config.REMEMBER_COOKIE_HTTPONLY is True
        assert config.SESSION_COOKIE_SAMESITE == "Lax"
        assert config.REMEMBER_COOKIE_SAMESITE == "Lax"
        assert config.PREFERRED_URL_SCHEME == "https"

    @pytest.mark.parametrize("value", ["true", "1", "yes", "on", "TRUE"])
    def test_an_operator_can_force_secure(self, monkeypatch, value):
        monkeypatch.setenv("SPLENT_COOKIE_SECURE", value)
        config = ProductionConfig()
        assert config.SPLENT_COOKIE_SECURE is True
        assert config.SESSION_COOKIE_SECURE is True
        assert config.REMEMBER_COOKIE_SECURE is True
        assert config.PREFERRED_URL_SCHEME == "https"

    @pytest.mark.parametrize("value", ["false", "0", "no", "off", "FALSE"])
    def test_a_plain_http_deployment_turns_secure_off(self, monkeypatch, value):
        monkeypatch.setenv("SPLENT_COOKIE_SECURE", value)
        config = ProductionConfig()
        assert config.SPLENT_COOKIE_SECURE is False
        assert config.SESSION_COOKIE_SECURE is False
        assert config.REMEMBER_COOKIE_SECURE is False
        assert config.PREFERRED_URL_SCHEME == "http"
        # Only Secure follows the switch.
        assert config.SESSION_COOKIE_HTTPONLY is True

    def test_a_blank_or_unreadable_value_keeps_the_default(self, monkeypatch):
        monkeypatch.setenv("SPLENT_COOKIE_SECURE", "")
        assert ProductionConfig().SPLENT_COOKIE_SECURE == "auto"
        monkeypatch.setenv("SPLENT_COOKIE_SECURE", "maybe")
        assert ProductionConfig().SPLENT_COOKIE_SECURE == "auto"

    def test_a_product_can_force_it_in_its_config(self):
        class AlwaysHttpsProduct(ProductionConfig):
            SESSION_COOKIE_SECURE = True

        assert AlwaysHttpsProduct().SESSION_COOKIE_SECURE is True

    def test_development_does_not_require_https(self):
        config = DevelopmentConfig()
        assert not getattr(config, "SESSION_COOKIE_SECURE", False)
        assert not getattr(config, "REMEMBER_COOKIE_SECURE", False)
        assert config.SESSION_COOKIE_HTTPONLY is True
        assert config.REMEMBER_COOKIE_SAMESITE == "Lax"


class _User(UserMixin):
    id = "1"


def _app(config, trusted_proxies=False):
    app = Flask(__name__)
    app.config.from_mapping(_mapping(config))
    app.config.pop("SQLALCHEMY_DATABASE_URI", None)
    # As the factory does: the cookie hook before the features (Flask-Login
    # registers its remember-me hook there), the session wrapper after them.
    CookieSecurityManager.init_app(app)
    if trusted_proxies:
        ProxyManager.init_app(app)
    login = LoginManager(app)
    login.user_loader(lambda user_id: _User() if user_id == "1" else None)
    CookieSecurityManager.follow_the_request(app)

    @app.route("/login")
    def login_view():
        login_user(_User(), remember=True)
        return "ok"

    @app.route("/link")
    def link():
        return url_for("link", _external=True)

    @app.route("/extra")
    def extra():
        from flask import make_response

        response = make_response("ok")
        response.set_cookie("feature_pref", "dark", httponly=True)
        return response

    return app


def _set_cookies(response):
    return {
        header.split("=", 1)[0]: header
        for header in response.headers.getlist("Set-Cookie")
    }


def _secure(cookie):
    return any(part.strip().lower() == "secure" for part in cookie.split(";")[1:])


def test_over_https_both_cookies_are_secure():
    app = _app(ProductionConfig())
    response = app.test_client().get("/login", base_url="https://example.org")
    cookies = _set_cookies(response)
    for name in ("session", "remember_token"):
        cookie = cookies[name]
        assert _secure(cookie)
        assert "HttpOnly" in cookie
        assert "SameSite=Lax" in cookie


def test_over_plain_http_the_cookies_still_work():
    """The production tutorial and a local rehearsal sign in over http://."""
    app = _app(ProductionConfig())
    # Explicit: the test client takes PREFERRED_URL_SCHEME, https here.
    response = app.test_client().get("/login", base_url="http://localhost")
    cookies = _set_cookies(response)
    for name in ("session", "remember_token"):
        assert not _secure(cookies[name])
        assert "HttpOnly" in cookies[name]


def test_through_a_trusted_tls_proxy_the_cookies_are_secure(monkeypatch):
    monkeypatch.setenv(CONFIG_KEY, "1")
    app = _app(ProductionConfig(), trusted_proxies=True)
    response = app.test_client().get(
        "/login",
        headers={"X-Forwarded-Proto": "https"},
        base_url="http://web:5000",
    )
    cookies = _set_cookies(response)
    for name in ("session", "remember_token"):
        assert _secure(cookies[name])


def test_an_untrusted_proxy_does_not_make_them_secure():
    app = _app(ProductionConfig(), trusted_proxies=True)
    response = app.test_client().get(
        "/login",
        headers={"X-Forwarded-Proto": "https"},
        base_url="http://web:5000",
    )
    assert not _secure(_set_cookies(response)["session"])


def test_a_cookie_a_feature_sets_follows_too():
    app = _app(ProductionConfig())
    cookie = _set_cookies(
        app.test_client().get("/extra", base_url="https://example.org")
    )["feature_pref"]
    assert _secure(cookie)
    assert cookie.count("Secure") == 1


def test_forced_secure_marks_them_even_over_http(monkeypatch):
    monkeypatch.setenv("SPLENT_COOKIE_SECURE", "true")
    app = _app(ProductionConfig())
    cookies = _set_cookies(app.test_client().get("/login", base_url="http://localhost"))
    for name in ("session", "remember_token"):
        assert _secure(cookies[name])


def test_a_plain_http_deployment_gets_cookies_without_secure(monkeypatch):
    monkeypatch.setenv("SPLENT_COOKIE_SECURE", "false")
    app = _app(ProductionConfig())
    response = app.test_client().get("/login", base_url="https://example.org")
    cookies = _set_cookies(response)
    for name in ("session", "remember_token"):
        assert not _secure(cookies[name])
        assert "HttpOnly" in cookies[name]


class TestLinksBehindTheTlsProxy:
    """url_for builds https:// links only when the proxy is trusted."""

    def _link(self, app, **headers):
        return (
            app.test_client()
            .get("/link", headers=headers, base_url="http://web:5000")
            .get_data(as_text=True)
        )

    def test_trusted_proxy_gives_https_links(self, monkeypatch):
        monkeypatch.setenv(CONFIG_KEY, "1")
        app = _app(ProductionConfig())
        ProxyManager.init_app(app)
        link = self._link(
            app, **{"X-Forwarded-Proto": "https", "X-Forwarded-Host": "example.org"}
        )
        assert link == "https://example.org/link"

    def test_an_untrusted_proxy_is_ignored(self):
        app = _app(ProductionConfig())
        ProxyManager.init_app(app)
        link = self._link(
            app, **{"X-Forwarded-Proto": "https", "X-Forwarded-Host": "evil.example"}
        )
        assert link == "http://web:5000/link"
