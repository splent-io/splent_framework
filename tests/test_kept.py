"""What a period leaves, a table for a spreadsheet and the page of a person."""

from datetime import datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest
from flask import Flask

from splent_framework import people
from splent_framework.managers.locale_manager import LocaleManager
from splent_framework.people import (
    Merit,
    merits,
    merits_of,
    person_url,
    register_merits,
    register_person_page,
)
from splent_framework.periods import (
    kept,
    period_contents,
    period_figures,
    register_period_content,
    register_period_figure,
)
from splent_framework.sheets import as_sheet, send_sheet


@pytest.fixture(autouse=True)
def app(monkeypatch):
    monkeypatch.setattr(kept, "_figures", {})
    monkeypatch.setattr(kept, "_contents", {})
    monkeypatch.setattr(merits, "_merits", {})
    app = Flask(__name__)
    LocaleManager(app)
    with app.test_request_context():
        yield app


def test_the_figures_of_some_periods():
    register_period_figure("b", "Hours", lambda id: id * 2.5, order=20)
    register_period_figure("a", "Essays", {1: 3, 2: 0}.get, order=10)
    register_period_figure("c", "Never", lambda id: None)
    assert period_figures([2, 1]) == [("Essays", [0, 3]), ("Hours", [5.0, 2.5])]
    register_period_figure("c", "Never", lambda id: 1)
    assert len(period_figures([1])) == 3


def test_the_files_of_a_period():
    register_period_content("b", "In/Out", lambda id: [("x.csv", str(id))], order=2)
    register_period_content("a", "Essays", lambda id: [("1/a.md", "a")], order=1)
    assert list(period_contents(7)) == [("Essays/1/a.md", "a"), ("In_Out/x.csv", "7")]


def test_a_sheet():
    rows = [["=1+1", Decimal("-2.50"), None, datetime(2026, 12, 1, 9, 5)], ["ñ;", 3]]
    text = as_sheet(["Name", "Hours"], rows)
    lines = text.splitlines()
    assert lines[0] == "\ufeffName;Hours"
    assert lines[1].startswith("'=1+1;-2.50;;2026-12-01 ")
    assert lines[2] == '"ñ;";3'
    answer = send_sheet("año 1.csv", ["a"], [])
    assert answer.headers["Content-Disposition"].startswith("attachment;")
    assert "no-store" in answer.headers["Cache-Control"]


def test_the_page_of_a_person(monkeypatch):
    monkeypatch.setattr(people, "_page", [])
    monkeypatch.setattr(people, "current_user", "root")
    ana = SimpleNamespace(id=4)
    assert person_url(ana) is None
    register_person_page(lambda user: f"/p/{user.id}", lambda viewer: viewer == "root")
    assert person_url(ana) == "/p/4" and person_url(None) is None
    monkeypatch.setattr(people, "current_user", "ana")
    assert person_url(ana) is None


def test_what_may_be_certified_of_somebody():
    register_merits("hours.total", lambda user: [Merit("1", f"{user} hours")])
    register_merits("a.none", lambda user: [])
    assert merits_of(3) == [("hours.total", Merit("1", "3 hours"))]
