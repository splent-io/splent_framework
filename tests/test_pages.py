"""One way to page a list of a page (splent_framework.pages)."""

import pytest
from flask import Flask
from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column

from splent_framework.db import db as _db
from splent_framework.pages import page_of, pager


class Row(_db.Model):
    __tablename__ = "pages_rows"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(20))


@pytest.fixture
def app():
    app = Flask(__name__)
    app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///:memory:"
    _db.init_app(app)
    with app.app_context():
        _db.create_all()
        _db.session.add_all([Row(name=f"r{n}") for n in range(1, 58)])
        _db.session.commit()
        yield app
        _db.drop_all()


def _page(app, query_string=""):
    with app.test_request_context(f"/admin/rows?{query_string}"):
        page = page_of(Row.query.order_by(Row.id))
        return page, str(pager(page))


def test_the_first_page_by_default(app):
    page, _html = _page(app)
    assert (page.page, page.pages, page.total) == (1, 3, 57)
    assert [row.id for row in page.items] == list(range(1, 26))
    assert (page.first, page.last) == (1, 25)


def test_the_page_asked_for(app):
    page, _html = _page(app, "page=3")
    assert [row.id for row in page.items] == list(range(51, 58))
    assert (page.first, page.last, page.has_next) == (51, 57, False)


@pytest.mark.parametrize("raw, expected", [("abc", 1), ("0", 1), ("-4", 1), ("99", 3)])
def test_a_page_out_of_reach_is_the_nearest(app, raw, expected):
    page, _html = _page(app, f"page={raw}")
    assert page.page == expected


def test_the_size_stays_within_its_bounds(app):
    page, _html = _page(app, "per_page=1000")
    assert page.per_page == 100
    page, _html = _page(app, "per_page=10")
    assert page.pages == 6


def test_the_pager_keeps_the_other_arguments(app):
    _page_, html = _page(app, "q=abc&page=2")
    assert "/admin/rows?q=abc&amp;page=3" in html
    assert 'aria-current="page"' in html
    assert "26 to 50 of 57" in html


def test_a_list_of_one_page_has_no_pager(app):
    with app.test_request_context("/admin/rows"):
        page = page_of(Row.query.order_by(Row.id), per_page=100)
        assert str(pager(page)) == ""


def test_many_pages_show_a_window_with_gaps(app):
    with app.test_request_context("/admin/rows?page=10"):
        page = page_of(Row.query.order_by(Row.id), per_page=2)
        html = str(pager(page))
    assert ">1</a>" in html and ">29</a>" in html and "…" in html
    assert ">5</a>" not in html
