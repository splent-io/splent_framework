"""shell(name): the layout a page extends, by shell rather than by file.

Covers:
- "app" is base_template.html and "public" is public_base.html by default
- SPLENT_SHELL_APP and SPLENT_SHELL_PUBLIC point a shell elsewhere, from the
  app config first and the environment second
- "login" is AUTH_LOGIN_LAYOUT when set, else the application shell
- an unknown shell raises, and the Jinja global extends the right layout
"""

import pytest
from flask import Flask, render_template_string
from jinja2 import DictLoader

from splent_framework.layout import SHELL_TEMPLATES, shell
from splent_framework.managers.jinja_manager import JinjaManager

LAYOUT_VARIABLES = ("SPLENT_SHELL_APP", "SPLENT_SHELL_PUBLIC", "AUTH_LOGIN_LAYOUT")


@pytest.fixture(autouse=True)
def no_layout_environment(monkeypatch):
    for key in LAYOUT_VARIABLES:
        monkeypatch.delenv(key, raising=False)


@pytest.fixture
def app():
    app = Flask(__name__)
    app.config["TESTING"] = True
    JinjaManager(app)
    app.jinja_loader = DictLoader(
        {
            "base_template.html": "APP[{% block content %}{% endblock %}]",
            "public_base.html": "PUBLIC[{% block content %}{% endblock %}]",
            "my_panel.html": "PANEL[{% block content %}{% endblock %}]",
            "page.html": "{% extends shell(which) %}{% block content %}hi{% endblock %}",
        }
    )
    return app


class TestDefaults:
    def test_the_templates(self):
        assert SHELL_TEMPLATES == {
            "app": "base_template.html",
            "public": "public_base.html",
        }

    def test_app_and_public(self, app):
        with app.app_context():
            assert shell("app") == "base_template.html"
            assert shell("public") == "public_base.html"

    def test_app_is_the_default_name(self, app):
        with app.app_context():
            assert shell() == "base_template.html"

    @pytest.mark.parametrize("name", ["admin", "APP", "", "base_template.html"])
    def test_an_unknown_shell_raises(self, app, name):
        with app.app_context():
            with pytest.raises(ValueError, match="Unknown shell"):
                shell(name)


class TestProductSettings:
    def test_the_config_points_a_shell_elsewhere(self, app):
        app.config["SPLENT_SHELL_APP"] = "my_panel.html"
        app.config["SPLENT_SHELL_PUBLIC"] = " site.html "
        with app.app_context():
            assert shell("app") == "my_panel.html"
            assert shell("public") == "site.html"

    def test_the_environment_when_the_config_says_nothing(self, app, monkeypatch):
        monkeypatch.setenv("SPLENT_SHELL_PUBLIC", "site.html")
        with app.app_context():
            assert shell("public") == "site.html"
            assert shell("app") == "base_template.html"

    def test_the_config_wins_over_the_environment(self, app, monkeypatch):
        monkeypatch.setenv("SPLENT_SHELL_APP", "from_env.html")
        app.config["SPLENT_SHELL_APP"] = "from_config.html"
        with app.app_context():
            assert shell("app") == "from_config.html"

    def test_an_empty_setting_keeps_the_default(self, app, monkeypatch):
        app.config["SPLENT_SHELL_APP"] = ""
        monkeypatch.setenv("SPLENT_SHELL_PUBLIC", "")
        with app.app_context():
            assert shell("app") == "base_template.html"
            assert shell("public") == "public_base.html"


class TestLoginAlias:
    def test_auth_login_layout_names_the_login_shell(self, app):
        app.config["AUTH_LOGIN_LAYOUT"] = "public_base.html"
        with app.app_context():
            assert shell("login") == "public_base.html"

    def test_without_it_the_login_pages_use_the_application_shell(self, app):
        # auth's config sets None when the variable is empty.
        app.config["AUTH_LOGIN_LAYOUT"] = None
        with app.app_context():
            assert shell("login") == "base_template.html"

    def test_without_it_the_application_shell_follows_its_setting(self, app):
        app.config["SPLENT_SHELL_APP"] = "my_panel.html"
        with app.app_context():
            assert shell("login") == "my_panel.html"

    def test_the_environment_like_auth_reads_it(self, app, monkeypatch):
        monkeypatch.setenv("AUTH_LOGIN_LAYOUT", "public_base.html")
        with app.app_context():
            assert shell("login") == "public_base.html"


class TestJinja:
    def test_the_global_is_registered(self, app):
        assert app.jinja_env.globals["shell"] is shell

    @pytest.mark.parametrize(
        "which, expected",
        [("app", "APP[hi]"), ("public", "PUBLIC[hi]"), ("login", "APP[hi]")],
    )
    def test_a_page_extends_its_shell(self, app, which, expected):
        with app.test_request_context("/"):
            assert (
                app.jinja_env.get_template("page.html").render(which=which) == expected
            )

    def test_a_page_follows_the_product_setting(self, app):
        app.config["SPLENT_SHELL_APP"] = "my_panel.html"
        with app.test_request_context("/"):
            html = render_template_string(
                "{% extends shell('app') %}{% block content %}x{% endblock %}"
            )
        assert html == "PANEL[x]"

    def test_the_login_alias_in_a_template(self, app):
        app.config["AUTH_LOGIN_LAYOUT"] = "public_base.html"
        with app.test_request_context("/"):
            html = render_template_string(
                "{% extends shell('login') %}{% block content %}x{% endblock %}"
            )
        assert html == "PUBLIC[x]"

    def test_the_auth_template_line_keeps_working(self, app):
        # splent_feature_auth's login_form.html, unchanged.
        app.config["AUTH_LOGIN_LAYOUT"] = "public_base.html"
        with app.test_request_context("/"):
            html = render_template_string(
                '{% extends config.AUTH_LOGIN_LAYOUT or "base_template.html" %}'
                "{% block content %}x{% endblock %}"
            )
        assert html == "PUBLIC[x]"
