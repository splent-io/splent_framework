"""The script the framework serves to every shell (splent_framework.ui).

Covers:
- its blueprint serves splent-ui.js
- the layout.scripts slot carries it, first, with the request's nonce and
  the words of its dialog
- registering it again, for another app, adds it to the slot once
- the script asks with data-confirm, on forms, links and buttons
- data-submit-on-change and data-submit-on-blur send a field's form
"""

from pathlib import Path

import pytest
from flask import Flask, render_template_string

from splent_framework.hooks.template_hooks import get_template_hooks
from splent_framework.managers.jinja_manager import JinjaManager
from splent_framework.managers.security_headers_manager import SecurityHeadersManager
from splent_framework.ui import init_app, ui_script

SCRIPT = (
    Path(__file__).resolve().parents[1]
    / "src"
    / "splent_framework"
    / "ui"
    / "static"
    / "splent-ui.js"
)


@pytest.fixture
def app():
    app = Flask(__name__)
    app.config["TESTING"] = True
    JinjaManager(app)
    SecurityHeadersManager.init_app(app)
    app.jinja_env.globals.setdefault("_", lambda text, **kw: text)
    init_app(app)
    return app


def test_the_script_is_served(app):
    response = app.test_client().get("/splent/ui/splent-ui.js")
    assert response.status_code == 200
    assert "data-confirm" in response.get_data(as_text=True)


def test_the_slot_carries_it_with_the_nonce(app):
    with app.test_request_context("/"):
        html = render_template_string(
            '{% for hook in get_template_hooks("layout.scripts") %}{{ hook() }}{% endfor %}'
            "|{{ csp_nonce() }}"
        )
    tag, nonce = html.rsplit("|", 1)
    assert '<script src="/splent/ui/splent-ui.js' in tag
    assert f'nonce="{nonce}"' in tag
    assert 'data-cancel="Cancel"' in tag
    assert 'data-copied="Copied"' in tag


def test_it_is_in_the_slot_once_however_many_apps(app):
    other = Flask("other")
    JinjaManager(other)
    init_app(other)
    assert get_template_hooks("layout.scripts").count(ui_script) == 1


def test_an_app_without_the_blueprint_gets_nothing():
    bare = Flask("bare")
    with bare.test_request_context("/"):
        assert str(ui_script()) == ""


def test_the_script_asks_on_forms_links_and_buttons():
    text = SCRIPT.read_text()
    assert "document.addEventListener('submit'" in text
    assert "a[data-confirm], button[data-confirm]" in text
    assert "window.bootstrap?.Modal" in text and "showModal()" in text
    assert "innerHTML" not in text


def test_the_script_copies_with_the_clipboard_api():
    text = SCRIPT.read_text()
    assert "[data-copy], [data-copy-target]" in text
    assert "navigator.clipboard.writeText" in text
    assert "aria-live" in text
    assert "execCommand" not in text


def test_the_script_shows_a_password_on_request():
    # data-reveal: a button after the field turns it to text and back, and
    # says which it is (aria-pressed), in the page's words.
    text = SCRIPT.read_text()
    assert 'input[type="password"][data-reveal]' in text
    assert "aria-pressed" in text
    assert "field.after(button)" in text


def test_the_reveal_words_come_from_the_page(app):
    with app.test_request_context("/"):
        tag = str(ui_script())
    assert 'data-reveal-show="Show password"' in tag
    assert 'data-reveal-hide="Hide password"' in tag


def test_the_script_hands_the_page_its_csrf_token_and_words():
    from flask import Flask, render_template_string

    from splent_framework.ui import init_app, ui_script

    app = Flask(__name__)
    app.config["SECRET_KEY"] = "test"
    app.jinja_env.globals["_"] = lambda text: text
    app.jinja_env.globals["csp_nonce"] = lambda: "n"
    app.jinja_env.globals["csrf_token"] = lambda: "the-token"
    init_app(app)
    with app.test_request_context("/"):
        html = str(ui_script())
        assert 'data-csrf="the-token"' in html
        assert 'data-failed="Something went wrong. Try again."' in html
        del app.jinja_env.globals["csrf_token"]
        assert 'data-csrf=""' in str(ui_script())
        assert render_template_string("ok") == "ok"


def test_the_script_sends_a_form_from_its_fields():
    # data-submit-on-change and data-submit-on-blur, so a template needs no
    # onchange= or onblur=, which the Content-Security-Policy blocks.
    text = SCRIPT.read_text()
    assert "[data-submit-on-change]" in text
    assert "[data-submit-on-blur]" in text
    assert "field.value !== field.defaultValue" in text
    assert text.count("form.requestSubmit()") == 2
    assert ".submit()" not in text


def test_the_script_offers_fetch_notify_and_busy():
    import pathlib

    import splent_framework.ui as ui

    source = (pathlib.Path(ui.__file__).parent / "static" / "splent-ui.js").read_text()
    for name in ("fetch: splentFetch", "json,", "notify,", "busy,"):
        assert name in source
    assert "X-CSRFToken" in source
