"""The page an account gets for a screen its role cannot open.

``role_required`` answers 403, and the framework handled 400, 401, 404 and
500 but not that one. In the marketplace rehearsal a plain user who opened
/admin/appearance, /admin/menus, /admin/settings or /admin/users got
Werkzeug's bare English "Forbidden" page, while /admin, whose feature had
written a handler of its own, got a styled one. Every feature that gates a
screen would have had to write the same handler.

So the framework answers 403 the way it answers the others: the product's
``handle_403`` if its errors.py has one, else the product's ``403.html``,
else an ``errors/403.html`` a feature ships, else a page of its own inside
the application shell, ``shell("app")`` (the product's ``base_template.html``
unless ``SPLENT_SHELL_APP`` names another template), in the language in force.
Only when there is no shell either does the reader get the plain answer,
still a 403.
"""

import os
import sys
import textwrap
import uuid

import pytest
from babel.messages.catalog import Catalog
from babel.messages.mofile import write_mo
from flask import Flask, abort, session

from splent_framework.managers.error_handler_manager import ErrorHandlerManager
from splent_framework.managers.locale_manager import LocaleManager

SHELL = """<!DOCTYPE html>
<html lang="{{ html_lang | default('en') }}">
<head><title>{% block title %}shell{% endblock %}</title>{% block head %}{% endblock %}</head>
<body><nav id="sidebar">the product's sidebar</nav>
<main>{% block content %}{% endblock %}</main></body>
</html>
"""


@pytest.fixture(autouse=True)
def no_product(monkeypatch):
    monkeypatch.setenv("SPLENT_APP", "nonexistent_product_xyz")
    monkeypatch.delenv("SPLENT_SHELL_APP", raising=False)


def _app(templates=None, *, locale=None, tmp_path=None):
    folder = None
    if templates is not None:
        folder = tmp_path / f"templates_{uuid.uuid4().hex[:6]}"
        folder.mkdir()
        for name, content in templates.items():
            path = folder / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)
    app = Flask(f"u1_forbidden_{uuid.uuid4().hex[:8]}", template_folder=folder)
    app.config["SECRET_KEY"] = "test"
    ErrorHandlerManager(app).register_error_handlers()
    if locale:
        app.config["BABEL_DEFAULT_LOCALE"] = locale
        app.config["BABEL_SUPPORTED_LOCALES"] = [locale, "en"]
        LocaleManager(app)

    @app.route("/gated")
    def gated():
        abort(403)

    @app.route("/lang/<code>")
    def lang(code):
        session["locale"] = code
        return "ok"

    return app


def test_a_403_is_registered():
    app = _app()
    assert 403 in app.error_handler_spec[None]


def test_without_any_template_it_is_still_a_403():
    response = _app().test_client().get("/gated")

    assert response.status_code == 403
    assert "Forbidden" in response.get_data(as_text=True)


def test_the_page_is_drawn_inside_the_products_shell(tmp_path):
    app = _app({"base_template.html": SHELL}, tmp_path=tmp_path)

    response = app.test_client().get("/gated")
    html = response.get_data(as_text=True)

    assert response.status_code == 403
    assert "the product's sidebar" in html
    assert "<h1" in html and "Access denied" in html
    assert "Your account cannot open this screen." in html
    assert '<a href="/"' in html and "Back to the site" in html
    assert "<title>Access denied" in html
    # Not a page for search engines, whatever address it answered.
    assert '<meta name="robots" content="noindex, nofollow">' in html
    assert "Werkzeug" not in html and "<title>403 Forbidden" not in html


def test_the_page_follows_the_application_shell_setting(tmp_path):
    panel = SHELL.replace("the product's sidebar", "the panel's sidebar")
    app = _app({"base_template.html": SHELL, "my_panel.html": panel}, tmp_path=tmp_path)
    app.config["SPLENT_SHELL_APP"] = "my_panel.html"

    response = app.test_client().get("/gated")
    html = response.get_data(as_text=True)

    assert response.status_code == 403
    assert "the panel's sidebar" in html and "the product's sidebar" not in html
    assert "Access denied" in html


def test_the_page_speaks_the_language_in_force(tmp_path):
    app = _app({"base_template.html": SHELL}, locale="es", tmp_path=tmp_path)
    client = app.test_client()

    html = client.get("/gated").get_data(as_text=True)
    assert '<html lang="es">' in html
    assert "Acceso denegado" in html
    assert "Tu cuenta no puede abrir esta pantalla." in html
    assert "Volver al sitio" in html

    client.get("/lang/en")
    assert "Access denied" in client.get("/gated").get_data(as_text=True)


def test_a_feature_catalog_may_reword_the_framework_copy(tmp_path):
    """The framework's catalog loads first, so a feature's wins."""
    app = _app({"base_template.html": SHELL}, locale="es", tmp_path=tmp_path)
    catalog = Catalog(locale="es")
    catalog.add("Access denied", "Sin permiso")
    lc = tmp_path / "feature_translations" / "es" / "LC_MESSAGES"
    lc.mkdir(parents=True)
    with open(lc / "messages.mo", "wb") as handle:
        write_mo(handle, catalog)
    LocaleManager.register_translation_dir(app, str(tmp_path / "feature_translations"))

    html = app.test_client().get("/gated").get_data(as_text=True)
    assert "Sin permiso" in html
    assert "Tu cuenta no puede abrir esta pantalla." in html


def test_a_feature_page_wins_over_the_framework_one(tmp_path):
    app = _app(
        {"base_template.html": SHELL, "errors/403.html": "a skin's 403"},
        tmp_path=tmp_path,
    )
    response = app.test_client().get("/gated")

    assert response.status_code == 403
    assert response.get_data(as_text=True) == "a skin's 403"


def test_the_products_own_page_wins_over_everything(tmp_path):
    app = _app(
        {
            "base_template.html": SHELL,
            "errors/403.html": "a skin's 403",
            "403.html": "the product's 403",
        },
        tmp_path=tmp_path,
    )
    response = app.test_client().get("/gated")

    assert response.status_code == 403
    assert response.get_data(as_text=True) == "the product's 403"


def test_a_shell_that_fails_to_render_still_answers_403(tmp_path):
    broken = SHELL.replace(
        "{% block content %}", "{{ undefined_call() }}{% block content %}"
    )
    app = _app({"base_template.html": broken}, tmp_path=tmp_path)

    response = app.test_client().get("/gated")

    assert response.status_code == 403


@pytest.fixture
def product_with_handler(tmp_path, monkeypatch):
    name = f"u1_forbprod_{uuid.uuid4().hex[:8]}"
    pkg = tmp_path / name
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    (pkg / "errors.py").write_text(
        textwrap.dedent(
            """
            def handle_403(app, e):
                return "the product's handler", 403
            """
        )
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setenv("SPLENT_APP", name)
    yield name
    for mod in [m for m in sys.modules if m == name or m.startswith(name + ".")]:
        sys.modules.pop(mod, None)


def test_a_product_handler_answers_the_403(product_with_handler):
    response = _app().test_client().get("/gated")

    assert response.status_code == 403
    assert response.get_data(as_text=True) == "the product's handler"


def test_the_framework_catalog_ships_with_the_package():
    import splent_framework

    root = os.path.dirname(splent_framework.__file__)
    assert os.path.isfile(
        os.path.join(root, "translations", "es", "LC_MESSAGES", "messages.mo")
    )


def test_the_products_own_head_tags_are_kept(tmp_path):
    shell = SHELL.replace(
        "{% block head %}{% endblock %}",
        '{% block head %}<meta name="product-head" content="kept">{% endblock %}',
    )
    app = _app({"base_template.html": shell}, tmp_path=tmp_path)

    html = app.test_client().get("/gated").get_data(as_text=True)

    assert '<meta name="product-head" content="kept">' in html
    assert '<meta name="robots" content="noindex, nofollow">' in html


def test_a_visitor_who_is_not_signed_in_is_not_told_about_their_account(tmp_path):
    """A 403 a feature raises for an anonymous visitor (an owner check, a
    public route) must not talk about an account the reader does not have."""
    from flask_login import LoginManager

    app = _app({"base_template.html": SHELL}, tmp_path=tmp_path)
    LoginManager(app).user_loader(lambda user_id: None)

    html = app.test_client().get("/gated").get_data(as_text=True)

    assert "Access denied" in html
    assert "Your account cannot open this screen." not in html
    assert "Sign in with an account that can open this screen." in html
