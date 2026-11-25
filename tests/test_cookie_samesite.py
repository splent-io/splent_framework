"""SameSite and Secure of the session cookies come from the environment too.

The framework fixed SameSite=Lax and nothing in the environment could change
it, while products read SESSION_COOKIE_SAMESITE and SESSION_COOKIE_SECURE
from their .env. The Flamapy IDE asks /api/v1/auth/status from another site, with
the user's cookies, and a Lax cookie never goes along. Lax stays the
default; None is allowed, with a warning whenever the cookie may go out
without Secure, which browsers refuse.
"""

import logging

import pytest
from flask import Flask
from flask_login import LoginManager, UserMixin, login_user

from splent_framework.configuration.default_config import (
    DevelopmentConfig,
    ProductionConfig,
    operator_settings,
    parse_samesite,
)
from splent_framework.managers.cookie_security_manager import CookieSecurityManager

_VARIABLES = (
    "SESSION_COOKIE_SAMESITE",
    "REMEMBER_COOKIE_SAMESITE",
    "SESSION_COOKIE_SECURE",
    "REMEMBER_COOKIE_SECURE",
    "SPLENT_COOKIE_SECURE",
    "MAX_CONTENT_LENGTH",
)


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("SECRET_KEY", "k" * 48)
    for name in _VARIABLES:
        monkeypatch.delenv(name, raising=False)


class TestTheVariables:
    def test_lax_is_the_default(self):
        config = DevelopmentConfig()
        assert config.SESSION_COOKIE_SAMESITE == "Lax"
        assert config.REMEMBER_COOKIE_SAMESITE == "Lax"

    @pytest.mark.parametrize(
        "raw, expected", [("none", "None"), ("STRICT", "Strict"), (" lax ", "Lax")]
    )
    def test_any_case_is_read(self, monkeypatch, raw, expected):
        monkeypatch.setenv("SESSION_COOKIE_SAMESITE", raw)
        assert DevelopmentConfig().SESSION_COOKIE_SAMESITE == expected

    def test_the_remember_cookie_follows_the_session_cookie(self, monkeypatch):
        monkeypatch.setenv("SESSION_COOKIE_SAMESITE", "None")
        monkeypatch.setenv("SESSION_COOKIE_SECURE", "true")
        config = ProductionConfig()
        assert config.REMEMBER_COOKIE_SAMESITE == "None"
        assert config.REMEMBER_COOKIE_SECURE is True

    def test_its_own_variable_wins(self, monkeypatch):
        monkeypatch.setenv("SESSION_COOKIE_SAMESITE", "None")
        monkeypatch.setenv("REMEMBER_COOKIE_SAMESITE", "Strict")
        config = DevelopmentConfig()
        assert config.SESSION_COOKIE_SAMESITE == "None"
        assert config.REMEMBER_COOKIE_SAMESITE == "Strict"

    def test_a_typo_stops_the_app(self, monkeypatch):
        monkeypatch.setenv("SESSION_COOKIE_SAMESITE", "Nnoe")
        with pytest.raises(ValueError, match="SESSION_COOKIE_SAMESITE"):
            DevelopmentConfig()

    def test_a_blank_line_keeps_the_default(self, monkeypatch):
        monkeypatch.setenv("SESSION_COOKIE_SAMESITE", "")
        assert DevelopmentConfig().SESSION_COOKIE_SAMESITE == "Lax"

    def test_the_environment_wins_over_the_product(self, monkeypatch):
        class Product(ProductionConfig):
            SESSION_COOKIE_SAMESITE = "Strict"

        assert Product().SESSION_COOKIE_SAMESITE == "Strict"
        monkeypatch.setenv("SESSION_COOKIE_SAMESITE", "None")
        assert Product().SESSION_COOKIE_SAMESITE == "None"

    def test_the_variable_for_one_cookie_wins_over_the_switch(self, monkeypatch):
        monkeypatch.setenv("SPLENT_COOKIE_SECURE", "false")
        monkeypatch.setenv("REMEMBER_COOKIE_SECURE", "true")
        settings = operator_settings(production=True)
        assert settings["SESSION_COOKIE_SECURE"] is False
        assert settings["REMEMBER_COOKIE_SECURE"] is True

    def test_parse_samesite_names_the_variable(self):
        with pytest.raises(ValueError, match="REMEMBER_COOKIE_SAMESITE"):
            parse_samesite("both", "REMEMBER_COOKIE_SAMESITE")


class _User(UserMixin):
    id = "1"


def _app(config):
    app = Flask(__name__)
    app.config.from_mapping({k: getattr(config, k) for k in dir(config) if k.isupper()})
    CookieSecurityManager.init_app(app)
    login = LoginManager(app)
    login.user_loader(lambda user_id: _User())
    CookieSecurityManager.follow_the_request(app)

    @app.route("/login")
    def login_view():
        login_user(_User(), remember=True)
        return "ok"

    return app


def _cookies(response):
    return {
        header.split("=", 1)[0]: header
        for header in response.headers.getlist("Set-Cookie")
    }


def test_a_cross_site_cookie_goes_out_as_samesite_none(monkeypatch):
    monkeypatch.setenv("SESSION_COOKIE_SAMESITE", "None")
    app = _app(ProductionConfig())
    response = app.test_client().get("/login", base_url="https://example.org")
    for name in ("session", "remember_token"):
        assert "SameSite=None" in _cookies(response)[name]
        assert "Secure" in _cookies(response)[name]


class TestTheWarning:
    def _check(self, caplog, **config):
        app = Flask(__name__)
        app.config.update({"SPLENT_COOKIE_SECURE": "auto", **config})
        with caplog.at_level(logging.WARNING):
            return CookieSecurityManager.check_samesite(app)

    def test_lax_says_nothing(self, caplog):
        assert self._check(caplog, SESSION_COOKIE_SAMESITE="Lax") == []
        assert caplog.text == ""

    def test_none_over_auto_warns_that_it_needs_https(self, caplog):
        warned = self._check(
            caplog, SESSION_COOKIE_SAMESITE="None", REMEMBER_COOKIE_SAMESITE="None"
        )
        assert warned == ["SESSION", "REMEMBER"]
        assert "SPLENT_TRUSTED_PROXIES" in caplog.text

    def test_none_with_secure_forced_is_fine(self, caplog):
        warned = self._check(
            caplog,
            SESSION_COOKIE_SAMESITE="None",
            SESSION_COOKIE_SECURE=True,
            REMEMBER_COOKIE_SAMESITE="None",
            REMEMBER_COOKIE_SECURE=True,
        )
        assert warned == []

    def test_none_with_secure_switched_off_warns_that_browsers_refuse_it(self, caplog):
        warned = self._check(
            caplog,
            SPLENT_COOKIE_SECURE=False,
            SESSION_COOKIE_SAMESITE="None",
            SESSION_COOKIE_SECURE=True,
        )
        # The switch wins over the session cookie's own flag.
        assert warned == ["SESSION"]
        assert "refuse it" in caplog.text

    def test_the_factory_checks_once_every_layer_is_in(self):
        from splent_framework import app_factory

        labels = [label for label, _ in app_factory._PIPELINE]
        assert labels.index("cookie_policy") > labels.index("operator_settings")


class TestTheViewsOutsideCSRF:
    """SameSite=None lets another site post with the session, so a view
    exempt from CSRF that takes the session is open to it. dataset's upload
    is one, and it exempts its API on the first request, after the check."""

    def _app(self, **config):
        from splent_framework.managers.csrf_manager import CSRFManager

        app = Flask(__name__)
        app.config.update({"SPLENT_COOKIE_SECURE": True, **config})
        csrf = CSRFManager.prepare(app)
        return app, csrf

    def test_lax_watches_nothing(self, caplog):
        app, csrf = self._app(SESSION_COOKIE_SAMESITE="Lax")
        csrf.exempt("shop.routes.api_upload")
        with caplog.at_level(logging.WARNING):
            assert CookieSecurityManager.check_samesite(app) == []
            csrf.exempt("shop.routes.api_delete")
        assert caplog.text == ""

    def test_none_names_the_views_exempt_at_start(self, caplog):
        from flask import Blueprint

        app, csrf = self._app(SESSION_COOKIE_SAMESITE="None")
        csrf.exempt("shop.routes.api_upload")
        csrf.exempt(Blueprint("webhooks", __name__))
        with caplog.at_level(logging.WARNING):
            assert CookieSecurityManager.check_samesite(app) == []
        assert "shop.routes.api_upload is exempt from CSRF" in caplog.text
        assert "Blueprint webhooks is exempt from CSRF" in caplog.text
        assert CookieSecurityManager.watch_csrf_exemptions(app) == [
            "shop.routes.api_upload",
            "Blueprint webhooks",
        ]

    def test_none_names_a_view_exempted_later(self, caplog):
        app, csrf = self._app(SESSION_COOKIE_SAMESITE="None")
        CookieSecurityManager.check_samesite(app)
        CookieSecurityManager.check_samesite(app)
        with caplog.at_level(logging.WARNING):
            csrf.exempt("shop.routes.api_upload")
        assert caplog.text.count("shop.routes.api_upload is exempt") == 1
        assert "shop.routes.api_upload" in csrf._exempt_views

    def test_none_with_csrf_off_outside_the_tests_says_so(self, caplog):
        app = Flask(__name__)
        app.config.update(
            SPLENT_COOKIE_SECURE=True,
            SESSION_COOKIE_SAMESITE="None",
            WTF_CSRF_ENABLED=False,
        )
        with caplog.at_level(logging.WARNING):
            CookieSecurityManager.check_samesite(app)
        assert "CSRF protection is off" in caplog.text
