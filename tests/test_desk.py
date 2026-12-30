"""What the first page of the panel says, each feature its own."""

import pytest
from flask import Flask
from flask_login import LoginManager

from splent_framework.decorators.decorators import role_required
from splent_framework.desk import _items, clear_desk, desk_items, register_desk_item


@pytest.fixture
def app():
    kept = dict(_items)
    clear_desk()
    app = Flask(__name__)
    app.secret_key = "x"
    LoginManager(app).user_loader(lambda id: None)
    app.add_url_rule("/open", "open", lambda: "")
    app.add_url_rule("/gated", "gated", role_required("admin")(lambda: ""))
    with app.test_request_context():
        yield app
    clear_desk()
    _items.update(kept)


def _labels(pending):
    return [item["label"] for item in desk_items(pending)]


def test_what_waits_and_how_it_goes(app):
    register_desk_item("b", "Later", lambda: 2, "open", pending=True, order=20)
    register_desk_item("a", "First", lambda: 1, "open", pending=True, order=10)
    register_desk_item("c", "Done", lambda: 0, "open", pending=True)
    register_desk_item("d", "People", lambda: 0, "open")
    register_desk_item("e", "Not theirs", lambda: None, "open")
    assert _labels(True) == ["First", "Later"]
    assert desk_items(False) == [{"label": "People", "value": 0, "url": "/open"}]


def test_only_what_they_can_open(app):
    register_desk_item("a", "Gated", lambda: 1, "gated")
    register_desk_item("b", "Of another product", lambda: 1, "nowhere")
    assert _labels(False) == []


def test_one_that_fails_leaves_the_rest(app):
    register_desk_item("a", "Broken", lambda: 1 / 0, "open")
    register_desk_item("b", "Fine", lambda: 3, "open")
    assert _labels(False) == ["Fine"]
