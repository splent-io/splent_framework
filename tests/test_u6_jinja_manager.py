"""JinjaManager, the globals every template across every feature relies on.

template-system.md documents each of them. Renaming or dropping one breaks
templates at render time, with nothing failing before a reader opens the
page, so each is pinned here by name and by what it is.
"""

import pytest
from flask import Flask, render_template_string

from splent_framework.assets.asset_registry import get_assets
from splent_framework.decorators.decorators import has_role
from splent_framework.hooks import template_hooks
from splent_framework.hooks.template_hooks import (
    get_template_hooks,
    register_template_hook,
    render_template_hooks,
)
from splent_framework.i18n import localized
from splent_framework.layout import shell
from splent_framework.managers.jinja_manager import JinjaManager
from splent_framework.managers.security_headers_manager import csp_nonce
from splent_framework.nav.menu_registry import (
    menu,
    menu_sections,
    user_menu,
    user_menu_sections,
)
from splent_framework.rich_text import safe_url, sanitize_html
from splent_framework.settings.settings_schema import get_config, setting_value

DOCUMENTED_GLOBALS = {
    "get_template_hooks": get_template_hooks,
    "render_template_hooks": render_template_hooks,
    "get_assets": get_assets,
    "localized": localized,
    "feature_setting": setting_value,
    "feature_settings": get_config,
    "menu": menu,
    "menu_sections": menu_sections,
    "user_menu": user_menu,
    "user_menu_sections": user_menu_sections,
    "shell": shell,
    "csp_nonce": csp_nonce,
    "has_role": has_role,
}


@pytest.fixture
def app():
    app = Flask(__name__)
    app.config["TESTING"] = True
    app.config["SECRET_KEY"] = "test-secret"

    @app.route("/present")
    def present():
        return "here"

    return app


@pytest.fixture
def isolated_hooks():
    saved = {name: list(pairs) for name, pairs in template_hooks._hooks.items()}
    template_hooks._hooks.clear()
    yield
    template_hooks._hooks.clear()
    template_hooks._hooks.update(saved)


class TestGlobals:
    def test_every_documented_global_is_registered(self, app):
        JinjaManager(app)
        jinja_globals = app.jinja_env.globals
        for name, func in DOCUMENTED_GLOBALS.items():
            assert jinja_globals.get(name) is func, name
        assert callable(jinja_globals.get("has_endpoint"))

    def test_there_are_fourteen(self, app):
        """The documented list, so a new global is a documentation change
        too and not only a code one."""
        JinjaManager(app)
        names = set(DOCUMENTED_GLOBALS) | {"has_endpoint"}
        assert len(names) == 14
        assert names <= set(app.jinja_env.globals)

    def test_has_role_answers_from_a_template(self, app):
        """A link drawn only for the accounts its screen lets in. There was
        no way to ask from a template, so features rendered such links from
        a hook in Python."""
        from flask_login import LoginManager, login_user

        class Account:
            is_authenticated = True
            is_active = True
            is_anonymous = False
            active = True
            role = "admin"

            def get_id(self):
                return "1"

        LoginManager(app).user_loader(lambda user_id: Account())
        JinjaManager(app)
        source = "{{ 'in' if has_role('admin', 'staff') else 'out' }}"
        with app.test_request_context():
            assert render_template_string(source) == "out"
            login_user(Account())
            assert render_template_string(source) == "in"

    def test_has_endpoint_answers_for_this_products_routes(self, app):
        JinjaManager(app)
        has_endpoint = app.jinja_env.globals["has_endpoint"]
        assert has_endpoint("present") is True
        assert has_endpoint("not_installed.index") is False

    def test_has_endpoint_sees_routes_added_later(self, app):
        """Features register their blueprints after JinjaManager runs, so
        the answer is read at call time, not captured at construction."""
        JinjaManager(app)

        @app.route("/later")
        def later():
            return "later"

        assert app.jinja_env.globals["has_endpoint"]("later") is True

    def test_has_endpoint_works_from_a_template(self, app):
        JinjaManager(app)
        with app.test_request_context():
            out = render_template_string(
                "{{ has_endpoint('present') }} {{ has_endpoint('gone.x') }}"
            )
        assert out == "True False"

    def test_render_template_hooks_works_from_a_template(self, app, isolated_hooks):
        JinjaManager(app)
        register_template_hook("layout.footer", lambda: "<b>foot</b>")
        with app.test_request_context():
            out = render_template_string("{{ render_template_hooks('layout.footer') }}")
        assert out == "<b>foot</b>"


class TestFilters:
    """rich_text, the filter every template showing stored HTML uses
    instead of | safe."""

    def test_rich_text_is_registered(self, app):
        JinjaManager(app)
        assert app.jinja_env.filters.get("rich_text") is sanitize_html

    def test_rich_text_cleans_a_stored_body_in_a_template(self, app):
        JinjaManager(app)
        body = (
            '<p onclick="alert(1)" style="color:red">Hola <strong>mundo</strong>'
            '</p><script>alert(1)</script><iframe src="https://e.org"></iframe>'
            '<a href="javascript:alert(1)">x</a>'
        )
        with app.test_request_context():
            out = render_template_string(
                '<div class="prose">{{ body | rich_text }}</div>', body=body
            )
        assert out == (
            '<div class="prose"><p>Hola <strong>mundo</strong></p>'
            '<a rel="noopener noreferrer">x</a></div>'
        )

    def test_rich_text_output_is_not_escaped_again(self, app):
        """Autoescaping is on for render_template_string, so markup that
        came out as text would show its tags on the page."""
        JinjaManager(app)
        with app.test_request_context():
            out = render_template_string("{{ body | rich_text }}", body="<p>a</p>")
        assert out == "<p>a</p>"

    def test_rich_text_keeps_an_embed_from_a_host_the_app_lists(self, app, monkeypatch):
        monkeypatch.delenv("RICH_TEXT_EMBED_HOSTS", raising=False)
        app.config["RICH_TEXT_EMBED_HOSTS"] = ["www.youtube.com"]
        JinjaManager(app)
        body = (
            '<iframe src="https://www.youtube.com/embed/abc"></iframe>'
            '<iframe src="https://evil.example/">x</iframe>'
        )
        with app.test_request_context():
            out = render_template_string("{{ body | rich_text }}", body=body)
        assert out == (
            '<iframe src="https://www.youtube.com/embed/abc" sandbox="allow-scripts'
            ' allow-same-origin allow-popups allow-presentation" loading="lazy"'
            ' referrerpolicy="strict-origin-when-cross-origin"></iframe>'
        )

    def test_rich_text_renders_a_missing_body_as_nothing(self, app):
        JinjaManager(app)
        with app.test_request_context():
            out = render_template_string(
                "[{{ none | rich_text }}][{{ missing | rich_text }}]", none=None
            )
        assert out == "[][]"


class TestContext:
    def test_the_base_context_reaches_every_template(self, app):
        JinjaManager(app, {"SPLENT_APP": "sample_app"})
        with app.test_request_context():
            assert render_template_string("{{ SPLENT_APP }}") == "sample_app"

    def test_a_feature_context_processor_is_merged(self, app):
        app.context_processors = [lambda a: {"FROM_FEATURE": "yes"}]
        JinjaManager(app, {"SPLENT_APP": "sample_app"})
        with app.test_request_context():
            out = render_template_string("{{ SPLENT_APP }} {{ FROM_FEATURE }}")
        assert out == "sample_app yes"

    def test_a_broken_feature_context_processor_does_not_break_the_page(self, app):
        def explode(a):
            raise RuntimeError("boom")

        app.context_processors = [explode, lambda a: "not a dict"]
        JinjaManager(app, {"SPLENT_APP": "sample_app"})
        with app.test_request_context():
            assert render_template_string("{{ SPLENT_APP }}") == "sample_app"

    def test_no_base_context_is_an_empty_one(self, app):
        manager = JinjaManager(app)
        assert manager.context == {}

    def test_safe_url_is_registered(self, app):
        JinjaManager(app)
        assert app.jinja_env.filters.get("safe_url") is safe_url

    @pytest.mark.parametrize(
        "link, expected",
        [
            ("https://example.org/a?b=1&c=2", "https://example.org/a?b=1&amp;c=2"),
            ("/events/2026", "/events/2026"),
            ("mailto:info@example.org", "mailto:info@example.org"),
            ("javascript:alert(1)", ""),
            (" JaVaScRiPt:alert(1)", ""),
            ("java\tscript:alert(1)", ""),
            ("data:text/html,<script>alert(1)</script>", ""),
            (None, ""),
        ],
    )
    def test_safe_url_in_an_href(self, app, link, expected):
        JinjaManager(app)
        with app.test_request_context():
            out = render_template_string(
                '<a href="{{ link | safe_url }}">x</a>', link=link
            )
        assert out == f'<a href="{expected}">x</a>'
