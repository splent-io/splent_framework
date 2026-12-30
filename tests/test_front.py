"""What a view needs of the server in front (splent_framework.front)."""

import re
from functools import wraps

import pytest
from flask import Flask

from splent_framework.front import (
    GUARDED_FORM,
    LONG_REQUEST,
    front_needs,
    guarded_form,
    long_request,
    needs_of,
    path_pattern,
)


def view():
    return "ok"


def wrapped(function):
    @wraps(function)
    def inner(*args, **kwargs):
        return function(*args, **kwargs)

    return inner


def test_a_mark_leaves_the_view_as_it_was():
    def mine():
        return "ok"

    assert long_request(mine) is mine
    assert mine() == "ok"
    assert needs_of(mine) == {LONG_REQUEST}


def test_a_view_may_need_both_and_one_without_marks_needs_nothing():
    @long_request
    @guarded_form
    def both():
        return "ok"

    assert needs_of(both) == {LONG_REQUEST, GUARDED_FORM}
    assert needs_of(view) == frozenset()
    assert needs_of(None) == frozenset()


def test_the_mark_of_one_view_is_not_on_the_function_it_wraps():
    def inner():
        return "ok"

    outer = long_request(wrapped(inner))

    assert needs_of(outer) == {LONG_REQUEST}
    assert needs_of(inner) == frozenset()


@pytest.mark.parametrize("order", ["mark first", "mark last"])
def test_the_order_of_the_decorators_does_not_matter(order):
    app = Flask(__name__)

    def slow():
        return "ok"

    if order == "mark first":
        app.route("/slow")(wrapped(long_request(slow)))
    else:
        long_request(app.route("/slow")(wrapped(slow)))

    assert front_needs(app)[LONG_REQUEST] == ["slow"]
    assert app.test_client().get("/slow").data == b"ok"


def test_every_address_of_a_view_is_found_and_none_of_the_others():
    app = Flask(__name__)

    @app.route("/datasets/<int:dataset_id>/publish", methods=["POST"], endpoint="new")
    @app.route("/datasets/sync/<int:dataset_id>", methods=["POST"])
    @long_request
    def sync(dataset_id):
        return "ok"

    app.add_url_rule("/", view_func=view)

    assert front_needs(app) == {
        LONG_REQUEST: [r"datasets/\d+/publish", r"datasets/sync/\d+"],
        GUARDED_FORM: [],
    }


@pytest.mark.parametrize(
    "rule, takes, refuses",
    [
        ("/datasets/<int:pk>/publish", "datasets/12/publish", "datasets/x/publish"),
        ("/reset/password/<token>", "reset/password/a.b-c", "reset/password/a/b"),
        ("/files/<path:name>", "files/a/b.txt", "files/"),
        ("/export.csv", "export.csv", "exportXcsv"),
        ("/new-version/", "new-version", "newXversion"),
        ('/<any("a", "b"):kind>/x', "a/x", "a/b/x"),
        ("/x/<string(length=2):code>", "x/es", "x/es/y"),
        ("/", "", "login"),
    ],
)
def test_a_rule_as_a_pattern(rule, takes, refuses):
    pattern = path_pattern(rule)

    assert not pattern.startswith("/")
    assert re.fullmatch(pattern, takes)
    assert not re.fullmatch(pattern, refuses)
