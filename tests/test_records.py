"""The lists features offer to other programs, and whom a password is not
enough for."""

from datetime import datetime
from decimal import Decimal

import pytest
from flask import Flask

from splent_framework.records import get_records, on_records, register_records
from splent_framework.second_step import needs_second_step, register_second_step


def _offer(app, name="notes", **changes):
    given = {
        "query": lambda user, period: None,
        "rows": lambda items, period: [{"id": i, "secret": "x"} for i in items],
        "key": "id",
        "fields": {"id": "integer", "at": "date-time"},
    }
    register_records(app, name, name.title(), **{**given, **changes})


def test_only_what_is_declared_goes_out():
    app = Flask(__name__)
    _offer(app)
    [notes] = get_records(app)
    assert notes.read([7], None) == [{"id": 7, "at": None}]
    assert notes.schema()["properties"]["at"]["format"] == "date-time"


def test_dates_and_amounts_go_out_as_text_and_numbers():
    app = Flask(__name__)
    row = {"id": Decimal("1.5"), "at": datetime(2026, 12, 31, 9)}
    _offer(app, rows=lambda items, period: [row])
    [notes] = get_records(app)
    assert notes.read([1], None) == [{"id": 1.5, "at": "2026-12-31T09:00:00Z"}]


def test_whoever_serves_hears_of_all_in_any_order():
    app, heard = Flask(__name__), []
    _offer(app, "b")
    on_records(app, lambda one: heard.append(one.name))
    _offer(app, "a")
    assert heard == ["b", "a"]
    assert [one.name for one in get_records(app)] == ["a", "b"]
    assert get_records(Flask("another")) == []


@pytest.mark.parametrize(
    "wrong", [{"name": "../x"}, {"fields": {"id": "int"}}], ids=["name", "type"]
)
def test_a_wrong_one_is_said_at_start(wrong):
    with pytest.raises(ValueError):
        _offer(Flask(__name__), **wrong)


def test_whom_a_password_is_not_enough_for():
    app = Flask(__name__)
    with app.app_context():
        assert not needs_second_step("ana")
        register_second_step(app, lambda user: user == "root")
        assert needs_second_step("root") and not needs_second_step("ana")
