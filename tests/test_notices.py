"""What people are told, whoever takes it to them."""

from types import SimpleNamespace

import pytest
from flask import Flask

from splent_framework import db as database
from splent_framework import notices
from splent_framework.notices import (
    NoticeChannel,
    clear_notices,
    get_channels,
    get_notices,
    keep_notices,
    notify,
    register_notice,
    register_notice_channel,
    register_reminder,
    run_reminders,
)


@pytest.fixture
def app():
    kept = [dict(d) for d in (notices._notices, notices._channels, notices._reminders)]
    clear_notices()
    app = Flask(__name__)
    with app.app_context():
        yield app
    clear_notices()
    for now, before in zip(
        (notices._notices, notices._channels, notices._reminders), kept, strict=True
    ):
        now.update(before)


def test_it_reaches_everybody_but_who_did_it(app):
    register_notice("essays.marked", "Marked", lambda data: data["title"], order=2)
    register_notice("essays.sent", "Sent", str, order=1)
    assert [n.key for n in get_notices()] == ["essays.sent", "essays.marked"]
    notify("essays.marked", [1], title="Nobody keeps them")
    told = []
    keep_notices(lambda *said: told.append(said), app)
    by = SimpleNamespace(id=2)
    notify("essays.marked", [1, 2, 3, 3, None], by=by, title="Mine")
    notify("essays.marked", [2], by=2, title="Only theirs")
    notify("essays.marked", [4], once="today")
    assert told == [
        ("essays.marked", {1, 3}, {"title": "Mine"}, None),
        ("essays.marked", {4}, {}, "today"),
    ]
    with pytest.raises(LookupError):
        notify("essays.lost", [1])
    with pytest.raises(ValueError):
        register_notice("essays", "No what", str)


def test_the_channels_in_their_order(app):
    register_notice_channel(NoticeChannel("chat", "Chat", print, order=20))
    register_notice_channel(NoticeChannel("mail", "Mail", print, order=10))
    assert [c.key for c in get_channels()] == ["mail", "chat"]
    assert get_channels()[0].reaches(None)


def test_a_reminder_that_fails_leaves_the_rest(app, monkeypatch):
    session = SimpleNamespace(commit=lambda: None, rollback=lambda: None)
    monkeypatch.setattr(database, "db", SimpleNamespace(session=session))
    ran = []
    register_reminder("a", lambda: 1 / 0)
    register_reminder("b", lambda: ran.append("b"))
    assert run_reminders() == 1 and ran == ["b"]
