"""What keeps a page from running what a visitor sent (splent_framework.security)."""

import pytest
from flask import Flask, render_template_string
from jinja2 import DictLoader
from markupsafe import Markup

from splent_framework.hooks.template_hooks import (
    clear_hooks,
    get_template_hooks,
    register_template_hook,
)
from splent_framework.managers.jinja_manager import JinjaManager

ATTACK = '<img src=x onerror="alert(1)"><script>alert(2)</script><b>bold</b>'


@pytest.fixture
def app():
    app = Flask(__name__)
    app.config["SECRET_KEY"] = "test"
    JinjaManager(app, {})
    app.jinja_loader = DictLoader(
        {
            "page.j2": "{{ value }}",
            "mail.txt": "Hello {{ who }}",
            "safe.html": "{{ value | safe }}",
        }
    )
    yield app
    clear_hooks()


def _render(app, template, **context):
    from flask import render_template

    with app.test_request_context("/"):
        return render_template(template, **context)


def test_every_template_escapes_whatever_its_extension(app):
    assert "&lt;script&gt;" in _render(app, "page.j2", value=ATTACK)


def test_a_plain_text_mail_prints_as_written(app):
    assert _render(app, "mail.txt", who="Ana & Bob") == "Hello Ana & Bob"


def test_safe_on_a_stored_string_cleans_it(app):
    html = _render(app, "safe.html", value=ATTACK)
    assert "<b>bold</b>" in html
    assert "onerror" not in html and "<script" not in html and "alert(2)" not in html


def test_safe_on_markup_the_code_built_keeps_it(app):
    trusted = Markup('<form method="post"><input name="q"></form>')
    assert _render(app, "safe.html", value=trusted) == str(trusted)


def test_safe_on_nothing_is_nothing(app):
    assert _render(app, "safe.html", value=None) == ""


def test_a_hook_answers_its_html_as_markup_and_its_data_as_data(app):
    register_template_hook("slot", lambda: '<form method="post"></form>')
    register_template_hook("views", lambda: [{"key": "code"}])
    with app.test_request_context("/"):
        (form,) = get_template_hooks("slot")
        (views,) = get_template_hooks("views")
        assert isinstance(form(), Markup)
        assert views() == [{"key": "code"}]
        html = render_template_string(
            "{% for hook in get_template_hooks('slot') %}{{ hook() | safe }}{% endfor %}"
        )
    assert html == '<form method="post"></form>'


def test_a_hook_still_stands_for_the_function_it_wraps(app):
    def draw():
        return "x"

    register_template_hook("slot", draw)
    with app.test_request_context("/"):
        assert get_template_hooks("slot") == [draw]
        assert get_template_hooks("slot")[0].__name__ == "draw"


# ── SQL a request chooses ────────────────────────────────────────────────

from sqlalchemy import String  # noqa: E402
from sqlalchemy.orm import Mapped, mapped_column  # noqa: E402

from splent_framework.db import db as _db  # noqa: E402


class Book(_db.Model):
    __tablename__ = "security_books"
    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(50))


@pytest.fixture
def books():
    app = Flask(__name__)
    app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///:memory:"
    _db.init_app(app)
    with app.app_context():
        _db.create_all()
        for title in (
            "b",
            "a",
            "c",
            "100% sure",
            "1000 sure",
            "snake_case",
            "snakeXcase",
        ):
            _db.session.add(Book(title=title))
        _db.session.commit()
        yield
        _db.drop_all()


def test_an_order_the_request_names_is_taken_from_the_allowed_columns(books):
    from splent_framework.security import sort_by

    allowed = {"title": Book.title}
    first = lambda query: query.first().title  # noqa: E731
    letters = Book.query.filter(Book.title.in_(["a", "b", "c"]))
    assert [b.title for b in sort_by(letters, "-title", allowed)] == ["c", "b", "a"]
    assert [b.title for b in sort_by(letters, "title", allowed)] == ["a", "b", "c"]
    # A column or SQL nobody allowed falls back to the default.
    injected = sort_by(
        letters, "id; DROP TABLE security_books", allowed, default="-title"
    )
    assert first(injected) == "c"
    assert Book.query.count() == 7


def test_a_search_takes_the_wildcards_as_written(books):
    from splent_framework.security import contains

    assert [b.title for b in Book.query.filter(contains(Book.title, "100%"))] == [
        "100% sure"
    ]
    assert [b.title for b in Book.query.filter(contains(Book.title, "e_c"))] == [
        "snake_case"
    ]
