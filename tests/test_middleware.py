"""Middleware and route groups: code around the screens of a feature."""

import logging

import pytest
from flask import Flask, abort, request
from flask_login import LoginManager
from splent_framework.blueprints.base_blueprint import BaseBlueprint
from splent_framework.decorators.decorators import required_roles, role_required
from splent_framework.middleware import middleware


@middleware
def stamped(call_next):
    response = call_next()
    response.headers["X-Stamp"] = "yes"
    return response


def trace(name):
    @middleware
    def step(call_next):
        steps = request.environ.setdefault("steps", [])
        steps.append(f"{name} in")
        response = call_next()
        steps.append(f"{name} out")
        response.headers["X-Steps"] = ", ".join(steps)
        return response

    return step


@middleware
def closed(call_next):
    return "closed", 503


def app_with(blueprint=None):
    app = Flask(__name__)
    app.config.update(SECRET_KEY="test", PROPAGATE_EXCEPTIONS=False)
    LoginManager(app).user_loader(lambda _id: None)
    if blueprint is not None:
        app.register_blueprint(blueprint)
    return app


def answer(view, app=None, url="/x", rule="/x"):
    app = app or app_with()
    app.add_url_rule(rule, view_func=view)
    return app.test_client().get(url)


@pytest.fixture
def notes():
    return BaseBlueprint("notes", __name__)


# ── One screen ───────────────────────────────────────────────────────────


@pytest.mark.parametrize("result", ["hello", ("hello", 201), {"a": 1}])
def test_it_gets_whatever_the_screen_returns_as_a_response(result):
    @stamped
    def screen():
        return result

    assert answer(screen).headers["X-Stamp"] == "yes"


def test_the_screen_gets_its_arguments_and_keeps_its_name():
    @stamped
    def screen(note_id):
        """What it does."""
        return f"note {note_id}"

    assert screen.__name__ == "screen" and screen.__doc__ == "What it does."
    assert answer(screen, url="/x/7", rule="/x/<int:note_id>").text == "note 7"


def test_the_first_one_written_is_the_first_to_run():
    @trace("a")
    @trace("b")
    def screen():
        return "ok"

    steps = answer(screen).headers["X-Steps"]
    assert steps == "a in, b in, b out, a out"


def test_answering_without_call_next_leaves_the_screen_unopened():
    opened = []

    @closed
    def screen():
        opened.append(1)
        return "ok"

    served = answer(screen)
    assert (served.status_code, served.text, opened) == (503, "closed", [])


# ── Errors ───────────────────────────────────────────────────────────────


def test_a_page_the_screen_aborts_with_goes_through_it_too():
    app = app_with()
    app.register_error_handler(404, lambda error: ("our 404", 404))

    @stamped
    def screen():
        abort(404)

    served = answer(screen, app)
    assert (served.status_code, served.text) == (404, "our 404")
    assert served.headers["X-Stamp"] == "yes"


def test_an_unexpected_error_is_logged_and_its_page_goes_through_too(caplog):
    app = app_with()
    app.register_error_handler(500, lambda error: ("our 500", 500))

    @stamped
    @trace("inner")
    def screen():
        raise RuntimeError("broken")

    with caplog.at_level(logging.ERROR):
        served = answer(screen, app)
    assert (served.status_code, served.text) == (500, "our 500")
    assert served.headers["X-Stamp"] == "yes"
    assert [r.exc_info[0] for r in caplog.records] == [RuntimeError]


def test_an_error_the_product_handles_keeps_its_handler():
    app = app_with()
    app.register_error_handler(KeyError, lambda error: ("handled", 409))

    @stamped
    def screen():
        raise KeyError("x")

    served = answer(screen, app)
    assert served.status_code == 409 and served.headers["X-Stamp"] == "yes"


def test_an_error_still_reaches_a_test():
    app = app_with()
    app.config.update(PROPAGATE_EXCEPTIONS=None, TESTING=True)

    @stamped
    def screen():
        raise RuntimeError("broken")

    with pytest.raises(RuntimeError, match="broken"):
        answer(screen, app)


# ── A group ──────────────────────────────────────────────────────────────


def test_every_screen_of_a_group_is_behind_its_decorators(notes):
    admin = notes.group("/admin/notes", trace("a"), trace("b"))

    @admin.get("")
    def admin_index():
        return "list"

    @admin.route("/<int:id>/edit", methods=["GET", "POST"])
    @trace("own")
    def admin_edit(id):
        return f"edit {id}"

    @admin.post("/<int:id>/delete")
    def admin_delete(id):
        return "gone"

    app = app_with(notes)
    client = app.test_client()
    index = client.get("/admin/notes")
    assert index.text == "list"
    assert index.headers["X-Steps"] == "a in, b in, b out, a out"
    edit = client.post("/admin/notes/3/edit")
    assert edit.text == "edit 3"
    assert edit.headers["X-Steps"].startswith("a in, b in, own in")
    assert client.get("/admin/notes/3/delete").status_code == 405
    assert {"notes.admin_index", "notes.admin_edit"} <= set(app.view_functions)


def test_a_group_takes_the_decorators_there_were(notes):
    admin = notes.group("/admin/notes", role_required("admin"))

    @admin.get("")
    def admin_index():
        return "list"

    app = app_with(notes)
    assert app.test_client().get("/admin/notes").status_code == 401
    # The menu hides the entry from who the screen would refuse.
    assert required_roles(app.view_functions["notes.admin_index"]) == ("admin",)


def test_a_screen_with_two_addresses_runs_them_once(notes):
    group = notes.group("/n", trace("a"))

    @group.get("/old")
    @group.get("/new")
    def screen():
        return "ok"

    client = app_with(notes).test_client()
    for address in ("/n/old", "/n/new"):
        assert client.get(address).headers["X-Steps"] == "a in, a out"


def test_a_decorator_left_uncalled_stops_the_start(notes):
    """role_required, for role_required('admin')."""
    admin = notes.group("/admin/notes", role_required)

    with pytest.raises(TypeError, match="role_required does not work"):

        @admin.get("")
        def admin_index():
            return "list"
