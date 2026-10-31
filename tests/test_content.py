"""What every feature of content does the same way (splent_framework.content)."""

import pytest
from flask import Flask
from sqlalchemy import Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from splent_framework.content import unique_slug
from splent_framework.db import db as _db


class Page(_db.Model):
    __tablename__ = "content_pages"
    id: Mapped[int] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(String(80))
    course_id: Mapped[int] = mapped_column(Integer, default=1)


@pytest.fixture
def app():
    app = Flask(__name__)
    app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///:memory:"
    _db.init_app(app)
    with app.app_context():
        _db.create_all()
        yield app
        _db.drop_all()


def _add(slug, course_id=1):
    page = Page(slug=slug, course_id=course_id)
    _db.session.add(page)
    _db.session.commit()
    return page


def test_a_free_title_is_its_slug(app):
    assert unique_slug(Page, "Jesús Moreno León") == "jesus-moreno-leon"


def test_a_taken_slug_gets_the_next_number(app):
    _add("welcome")
    _add("welcome-2")
    assert unique_slug(Page, "Welcome") == "welcome-3"


def test_a_renamed_item_keeps_its_own_slug(app):
    page = _add("welcome")
    assert unique_slug(Page, "Welcome", exclude_id=page.id) == "welcome"


def test_unique_within_its_scope(app):
    _add("intro", course_id=1)
    assert unique_slug(Page, "Intro", course_id=2) == "intro"
    assert unique_slug(Page, "Intro", course_id=1) == "intro-2"


def test_a_title_with_nothing_to_slug_takes_the_fallback(app):
    assert unique_slug(Page, "¡¿?!", fallback="page") == "page"


def test_a_repository_can_say_what_is_taken():
    used = {"news", "news-2"}
    assert unique_slug(value="News", taken=used.__contains__) == "news-3"
