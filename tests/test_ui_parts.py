"""What a view flashed and the button that removes a row (ui/parts.py)."""

import pytest
from flask import Flask, flash, render_template_string
from flask_babel import Babel
from flask_wtf import CSRFProtect
from markupsafe import Markup

from splent_framework.managers.jinja_manager import JinjaManager
from splent_framework.managers.locale_manager import FRAMEWORK_TRANSLATIONS


@pytest.fixture
def app():
    app = Flask(__name__)
    app.config.update(
        SECRET_KEY="x", BABEL_TRANSLATION_DIRECTORIES=FRAMEWORK_TRANSLATIONS
    )
    Babel(app)
    CSRFProtect(app)
    JinjaManager(app, {})
    return app


def draw(app, template, *flashed, **values):
    with app.test_request_context():
        for message, category in flashed:
            flash(message, category)
        return render_template_string(template, **values)


@pytest.mark.parametrize(
    "category, kind, role",
    [
        ("success", "success", "status"),
        ("info", "info", "status"),
        ("warning", "warning", "status"),
        ("danger", "danger", "alert"),
        ("error", "danger", "alert"),
        ("message", "info", "status"),
        ("invented", "info", "status"),
    ],
)
def test_each_category_has_its_colour_and_its_role(app, category, kind, role):
    html = draw(app, "{{ flashes() }}", ("Hello", category))
    assert html == f'<div class="alert alert-{kind} py-2" role="{role}">Hello</div>'


def test_all_of_them_in_order_and_nothing_without_any(app):
    html = draw(app, "{{ flashes() }}", ("One", "success"), ("Two", "danger"))
    assert html.count("<div") == 2 and html.index("One") < html.index("Two")
    assert draw(app, "{{ flashes() }}") == ""


def test_a_flashed_value_is_escaped(app):
    html = draw(app, "{{ flashes() }}", ("<script>x</script> {0}", "success"))
    assert "&lt;script&gt;x&lt;/script&gt; {0}" in html


def test_the_button_posts_with_its_token_and_asks_first(app):
    html = draw(app, "{{ delete_button('/notes/3/delete', 'Lamp') }}")
    assert '<form method="post" action="/notes/3/delete"' in html
    assert 'data-confirm="Remove Lamp?" data-confirm-tone="danger"' in html
    assert 'name="csrf_token" value="I' in html
    assert 'title="Remove Lamp" aria-label="Remove Lamp"><svg' in html


def test_a_name_cannot_leave_its_attribute(app):
    html = draw(app, "{{ delete_button('/x', name) }}", name='"><script>{url}')
    assert "<script>" not in html
    assert "&#34;&gt;&lt;script&gt;{url}" in html


def test_a_question_and_a_label_of_its_own(app):
    html = draw(app, "{{ delete_button('/x', question='Sure?', label='Delete') }}")
    assert 'data-confirm="Sure?"' in html and 'data-confirm-button="Delete"' in html
    assert ">Delete</button>" in html and "<svg" not in html
    assert "aria-label" not in html


def test_a_quote_in_a_translation_stays_inside_the_question(app):
    template = (
        "{{ delete_button('/x', name | e, question=asked, label='A &amp; B' | safe) }}"
    )
    html = draw(app, template, asked=Markup('Remove "&lt;Lamp&gt;"?'), name='"')
    assert 'data-confirm="Remove &#34;&lt;Lamp&gt;&#34;?"' in html
    assert ">A &amp; B</button>" in html


def test_without_a_name(app):
    html = draw(app, "{{ delete_button('/x') }}")
    assert 'data-confirm="Remove this?"' in html and 'aria-label="Remove"' in html


def test_in_spanish(app):
    app.extensions["babel"].default_locale = "es"
    html = draw(app, "{{ delete_button('/x', 'Lámpara') }}")
    assert 'data-confirm="¿Eliminar Lámpara?"' in html
    assert 'data-confirm-button="Eliminar"' in html


def test_an_app_without_csrf_protection():
    app = Flask(__name__)
    Babel(app)
    JinjaManager(app, {})
    assert 'value=""' in draw(app, "{{ delete_button('/x') }}")


def test_flashes_are_drawn_once_in_a_page(app):
    html = draw(app, "{{ flashes() }}<main>{{ flashes() }}</main>", ("One", "success"))
    assert html.count("One") == 1 and html.endswith("<main></main>")
