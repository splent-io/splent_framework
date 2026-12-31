"""The dates of somebody as a calendar, and a page to print."""

from datetime import datetime

import pytest
from flask import Flask
from jinja2 import DictLoader

from splent_framework import moments
from splent_framework.managers.locale_manager import LocaleManager
from splent_framework.moments import (
    Moment,
    as_calendar,
    from_wall,
    moments_of,
    register_moments,
)
from splent_framework.papers import render_paper

NOON = datetime(2027, 1, 10, 12)


@pytest.fixture(autouse=True)
def app(monkeypatch):
    monkeypatch.setattr(moments, "_moments", {})
    app = Flask(__name__)
    app.config["TIMEZONE"] = "Europe/Madrid"
    LocaleManager(app)
    app.jinja_env.globals["csp_nonce"] = lambda: "abc"
    app.jinja_loader = DictLoader({"note.html": "<p>{{ text }}</p>"})
    with app.test_request_context():
        yield app


def test_the_moments_of_everybody_come_in_order():
    register_moments("b", lambda user, since: [Moment("b-1", user, NOON)])
    register_moments(
        "a", lambda user, since: [Moment("a-1", "early", NOON.replace(hour=9))]
    )
    assert [m.title for m in moments_of("ana", NOON)] == ["early", "ana"]


def test_the_wall_of_the_site_is_told_in_utc():
    assert from_wall(datetime(2027, 7, 1, 10, 30)) == datetime(2027, 7, 1, 8, 30)
    assert from_wall(datetime(2027, 1, 1, 10, 30)) == datetime(2027, 1, 1, 9, 30)
    assert from_wall(None) is None


def test_a_calendar_keeps_what_was_written_in_its_place():
    said = "Rooms; one, two\\three\r\nEND:VCALENDAR"
    text = as_calendar(
        "Demo",
        [
            Moment("m-1", said, NOON, NOON.replace(hour=13), "Aula 1", "https://a/b"),
            Moment("m-2", "Point", NOON, NOON),
        ],
        "https://demo.example.org/x",
    )
    lines = text.split("\r\n")
    assert lines[0] == "BEGIN:VCALENDAR" and lines[-2:] == ["END:VCALENDAR", ""]
    assert lines.count("END:VCALENDAR") == 1 and "\n" not in text.replace("\r\n", "")
    assert "UID:m-1@demo.example.org" in lines
    assert "DTSTART:20270110T120000Z" in lines and "DTEND:20270110T130000Z" in lines
    assert "SUMMARY:Rooms\\; one\\, two\\\\three\\nEND:VCALENDAR" in lines
    assert text.count("DTEND") == 1


def test_a_long_line_is_folded_without_cutting_a_letter():
    title = "ñ" * 200
    text = as_calendar("Demo", [Moment("m", title, NOON)], "https://a")
    assert max(len(line.encode()) for line in text.split("\r\n")) <= 75
    assert f"SUMMARY:{title}" in text.replace("\r\n ", "")


def test_a_paper_has_a_title_and_a_way_back():
    page = render_paper("note.html", title="Minutes <1>", back="/x", text="<b>")
    assert "<title>Minutes &lt;1&gt;</title>" in page and 'href="/x"' in page
    assert "<p>&lt;b&gt;</p>" in page and "Print or save as PDF" in page
    assert page.count('nonce="abc"') == 2
