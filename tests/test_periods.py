"""Until when something can be done, whoever sets the dates."""

from datetime import timedelta
from types import SimpleNamespace

import pytest
from flask import Flask

from splent_framework import periods
from splent_framework.dates import utcnow
from splent_framework.managers.locale_manager import LocaleManager
from splent_framework.periods import (
    clear_deadlines,
    closes_at,
    current_period,
    deadline_text,
    due_reminder,
    get_deadlines,
    is_open,
    keep_periods,
    period_picker,
    period_shown,
    register_deadline,
)


@pytest.fixture
def app():
    app, before = Flask(__name__), dict(periods._deadlines)
    LocaleManager(app)
    clear_deadlines()
    register_deadline("essays.send", "Sending", order=20)
    register_deadline("essays.read", "Reading", order=10)
    with app.test_request_context():
        yield app
    clear_deadlines()
    periods._deadlines.update(before)


def _keeper(**dates):
    return SimpleNamespace(
        current_id=lambda: 7,
        names=lambda: [(7, "Second <b>"), (3, "First")],
        closes_at=lambda key: dates.get(key.split(".")[1]),
    )


def test_without_periods_nothing_closes(app):
    assert is_open("essays.send") and closes_at("essays.send") is None
    assert current_period() is None and deadline_text("essays.send") == ""


def test_what_closed_and_what_did_not(app):
    now = utcnow()
    hour = timedelta(hours=1)
    keep_periods(_keeper(send=now - hour, read=now + hour))
    assert current_period() == 7
    assert not is_open("essays.send") and is_open("essays.read")
    assert deadline_text("essays.send").startswith("Closed since ")
    assert deadline_text("essays.read").startswith("Until ")


def test_they_are_in_order(app):
    assert [d.key for d in get_deadlines()] == ["essays.read", "essays.send"]


def test_one_nobody_named_is_a_mistake(app):
    with pytest.raises(LookupError, match="essays.sned"):
        is_open("essays.sned")
    with pytest.raises(ValueError, match="feature.what"):
        register_deadline("send", "Sending")


def test_what_is_of_an_earlier_period_is_closed(app):
    new, old = SimpleNamespace(period_id=7), SimpleNamespace(period_id=3)
    assert not is_open("essays.send", new)
    assert is_open("essays.send", SimpleNamespace(period_id=None))
    keep_periods(_keeper())
    assert is_open("essays.send", new) and not is_open("essays.send", old)


def test_the_period_of_a_list(app):
    app.add_url_rule("/essays/<int:id>", "essays", lambda id: "")
    with app.test_request_context("/essays/5?period=3"):
        assert period_shown() is None and period_picker() == ""
    keep_periods(_keeper())
    for asked, shown in (("3", 3), ("9", 7), ("x", 7), ("", 7)):
        with app.test_request_context(f"/essays/5?period={asked}&page=2&state=a"):
            assert period_shown() == shown
            page = period_picker()
            assert "/essays/5?period=3&amp;state=a" in page and "page=" not in page
            assert "Second &lt;b&gt;" in page and page.count("aria-current") == 1


def test_when_to_remind_that_it_closes(app):
    assert due_reminder("essays.send", [7, 1]) is None
    keep_periods(_keeper(send=utcnow() + timedelta(days=30)), app)
    assert due_reminder("essays.send", [7, 1]) is None
    keep_periods(_keeper(send=utcnow() + timedelta(days=5)), app)
    week = due_reminder("essays.send", [7, 1])
    assert week.startswith("essays.send ") and week.endswith(" 7")
    keep_periods(_keeper(send=utcnow() + timedelta(minutes=1)), app)
    assert due_reminder("essays.send", [7, 1]).endswith(" 1")
    keep_periods(_keeper(send=utcnow() - timedelta(minutes=1)), app)
    assert due_reminder("essays.send", [7, 1]) is None
