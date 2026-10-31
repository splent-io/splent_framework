"""
Framework-level tests for utils/form_helpers.py and decorators/decorators.py
(P16-19): flash format and redirect of the form helpers, pass_or_abort's 404
and role_required's deny by default.
"""

import pytest
from flask import Flask, get_flashed_messages
from flask_login import LoginManager, UserMixin
from jinja2 import DictLoader

from splent_framework.decorators.decorators import pass_or_abort, role_required
from splent_framework.utils.form_helpers import form_error, form_success


class StubUser(UserMixin):
    # Authenticated even when inactive, so the test reaches role_required's
    # own ``active`` check instead of being stopped by login_required.
    is_authenticated = True

    def __init__(self, uid, role=None, active=True, with_role=True):
        self.id = uid
        self.active = active
        if with_role:
            self.role = role

    @property
    def is_active(self):
        return self.active


USERS = {
    "admin": StubUser("admin", role="admin"),
    "staff": StubUser("staff", role="staff"),
    "inactive": StubUser("inactive", role="admin", active=False),
    "norole": StubUser("norole", with_role=False),
}


@pytest.fixture
def app():
    application = Flask(__name__)
    application.config["TESTING"] = True
    application.config["SECRET_KEY"] = "test"
    application.jinja_loader = DictLoader({"form.html": "form={{ form }} x={{ x }}"})

    login_manager = LoginManager(application)

    @login_manager.request_loader
    def load_from_header(request):
        return USERS.get(request.headers.get("X-User", ""))

    @application.route("/done/<int:item_id>")
    def done(item_id):
        return f"done {item_id}"

    @application.route("/items/<int:item_id>")
    @pass_or_abort(lambda item_id: item_id == 1)
    def item(item_id):
        return f"item {item_id}"

    @application.route("/admin")
    @role_required("admin")
    def admin_only():
        return "admin area"

    return application


# ---------------------------------------------------------------------------
# form_success / form_error
# ---------------------------------------------------------------------------


def test_form_success_flashes_and_redirects(app):
    with app.test_request_context("/"):
        response = form_success("done", "Saved", item_id=7)
        assert response.status_code == 302
        assert response.location == "/done/7"
        assert get_flashed_messages(with_categories=True) == [("success", "Saved")]


def test_form_success_custom_category(app):
    with app.test_request_context("/"):
        form_success("done", "Heads up", category="warning", item_id=1)
        assert get_flashed_messages(with_categories=True) == [("warning", "Heads up")]


def test_form_error_flashes_field_prefixed_messages(app):
    with app.test_request_context("/"):
        body = form_error(
            "form.html",
            form="F",
            errors={"title": ["is required", "too short"], "email": ["invalid"]},
            x=5,
        )
        assert body == "form=F x=5"
        assert get_flashed_messages(with_categories=True) == [
            ("error", "title: is required"),
            ("error", "title: too short"),
            ("error", "email: invalid"),
        ]


def test_form_error_without_errors_flashes_nothing(app):
    with app.test_request_context("/"):
        assert form_error("form.html", form="F") == "form=F x="
        assert get_flashed_messages() == []


# ---------------------------------------------------------------------------
# pass_or_abort
# ---------------------------------------------------------------------------


def test_pass_or_abort_passes_when_condition_holds(app):
    response = app.test_client().get("/items/1")
    assert response.status_code == 200
    assert response.data == b"item 1"


def test_pass_or_abort_gives_404_when_condition_fails(app):
    assert app.test_client().get("/items/2").status_code == 404


# ---------------------------------------------------------------------------
# role_required
# ---------------------------------------------------------------------------


def _get_admin(app, user=None):
    headers = {"X-User": user} if user else {}
    return app.test_client().get("/admin", headers=headers)


def test_role_required_allows_matching_active_user(app):
    response = _get_admin(app, "admin")
    assert response.status_code == 200
    assert response.data == b"admin area"


def test_role_required_denies_anonymous_user(app):
    assert _get_admin(app).status_code == 401


def test_role_required_denies_inactive_user(app):
    assert _get_admin(app, "inactive").status_code == 403


def test_role_required_denies_role_outside_list(app):
    assert _get_admin(app, "staff").status_code == 403


def test_role_required_denies_user_without_role_attribute(app):
    assert _get_admin(app, "norole").status_code == 403


@pytest.mark.parametrize(
    "raw, expected",
    [("3", 3), (" 7 ", 7), ("2a", 0), ("", 0), (None, 0), ("-4", -4)],
)
def test_form_int_reads_a_number_or_the_default(raw, expected):
    from splent_framework.utils.form_helpers import form_int

    assert form_int({"order": raw}, "order") == expected


def test_form_int_holds_the_number_within_its_bounds():
    from splent_framework.utils.form_helpers import form_int

    assert form_int({"order": "-4"}, "order", low=0) == 0
    assert form_int({"order": "999"}, "order", high=100) == 100
    assert form_int({}, "order", default=5) == 5
