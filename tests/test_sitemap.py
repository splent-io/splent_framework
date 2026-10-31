"""The site's sitemap, which every feature adds to (splent_framework.sitemap)."""

from datetime import date, datetime

import pytest
from flask import Flask

from splent_framework.sitemap import has_sitemap, init_app, register_sitemap


@pytest.fixture
def app():
    app = Flask(__name__)
    app.config["SERVER_NAME"] = "hub.example.org"
    return app


def test_without_pages_to_show_there_is_no_sitemap(app):
    init_app(app)
    with app.app_context():
        assert not has_sitemap()
    assert app.test_client().get("/sitemap.xml").status_code == 404


def test_every_feature_adds_its_pages(app):
    register_sitemap(app, "courses", lambda: [("https://hub.example.org/cursos", None)])
    register_sitemap(
        app,
        "citation",
        lambda: [
            ("https://hub.example.org/records/01J & co", datetime(2026, 10, 30, 23, 0))
        ],
    )
    init_app(app)
    answer = app.test_client().get("/sitemap.xml")

    assert answer.status_code == 200
    assert answer.mimetype == "application/xml"
    body = answer.get_data(as_text=True)
    assert "<loc>https://hub.example.org/cursos</loc>" in body
    assert "<loc>https://hub.example.org/records/01J &amp; co</loc>" in body
    assert "<lastmod>2026-10-30</lastmod>" in body


def test_one_features_part_has_an_address_of_its_own(app):
    register_sitemap(app, "courses", lambda: [("https://a/1", date(2026, 1, 2))])
    register_sitemap(app, "citation", lambda: [("https://a/2", None)])
    init_app(app)
    client = app.test_client()

    part = client.get("/sitemap/courses.xml").get_data(as_text=True)
    assert "https://a/1" in part and "https://a/2" not in part
    assert client.get("/sitemap/nothing.xml").status_code == 404


def test_a_provider_that_fails_does_not_take_the_others(app):
    def broken():
        raise RuntimeError("no database")

    register_sitemap(app, "broken", broken)
    register_sitemap(app, "courses", lambda: [("https://a/1", None)])
    init_app(app)

    body = app.test_client().get("/sitemap.xml").get_data(as_text=True)
    assert "https://a/1" in body


def test_a_feature_that_serves_it_itself_keeps_it(app):
    @app.route("/sitemap.xml")
    def own():
        return "courses' own"

    register_sitemap(app, "citation", lambda: [])
    init_app(app)
    assert (
        app.test_client().get("/sitemap.xml").get_data(as_text=True) == "courses' own"
    )


def test_past_the_most_a_sitemap_holds_the_rest_is_left_out_once(
    app, monkeypatch, caplog
):
    from splent_framework import sitemap

    monkeypatch.setattr(sitemap, "MOST_URLS", 2)
    register_sitemap(
        app,
        "a",
        lambda: [("https://a/1", None), ("https://a/2", None), ("https://a/3", None)],
    )
    register_sitemap(app, "b", lambda: [("https://b/1", None)])
    init_app(app)

    body = app.test_client().get("/sitemap.xml").get_data(as_text=True)

    assert body.count("<url>") == 2
    assert "https://b/1" not in body
    assert len([r for r in caplog.records if "the most one may" in r.getMessage()]) == 1
