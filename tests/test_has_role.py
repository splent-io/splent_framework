"""
Tests for splent_framework.decorators.decorators.has_role and role_required

Covers:
- has_role answers the question role_required asks: signed in, active and
  with one of the roles
- role_required lets the right account in and answers 403 to the rest
"""

from types import SimpleNamespace

import pytest
from flask import Flask
from flask_login import LoginManager, login_user

from splent_framework.decorators.decorators import has_role, role_required


class _Account(SimpleNamespace):
    is_authenticated = True
    is_anonymous = False

    @property
    def is_active(self):
        return getattr(self, "active", False)

    def get_id(self):
        return str(self.id)


ACCOUNTS = {
    "1": _Account(id=1, active=True, role="admin"),
    "2": _Account(id=2, active=True, role="user"),
    "3": _Account(id=3, active=False, role="admin"),
    "4": _Account(id=4, active=True),
}


@pytest.fixture
def app():
    app = Flask(__name__)
    app.config.update(SECRET_KEY="test", TESTING=True)
    manager = LoginManager(app)
    manager.user_loader(ACCOUNTS.get)

    @app.route("/admin")
    @role_required("admin")
    def admin():
        return "panel"

    @app.route("/as/<account_id>")
    def sign_in(account_id):
        login_user(ACCOUNTS[account_id], force=True)
        return "ok"

    return app


class TestHasRole:
    @pytest.mark.parametrize(
        "account_id, expected", [("1", True), ("2", False), ("3", False), ("4", False)]
    )
    def test_active_account_with_the_role(self, app, account_id, expected):
        with app.test_request_context():
            login_user(ACCOUNTS[account_id], force=True)
            assert has_role("admin") is expected

    def test_anonymous_has_no_role(self, app):
        with app.test_request_context():
            assert has_role("admin") is False

    def test_any_of_several_roles(self, app):
        with app.test_request_context():
            login_user(ACCOUNTS["2"], force=True)
            assert has_role("staff", "user") is True


class TestRoleRequired:
    def test_the_admin_gets_in(self, app):
        client = app.test_client()
        client.get("/as/1")
        assert client.get("/admin").data == b"panel"

    @pytest.mark.parametrize("account_id", ["2", "3", "4"])
    def test_the_rest_get_403(self, app, account_id):
        client = app.test_client()
        client.get(f"/as/{account_id}")
        assert client.get("/admin").status_code == 403
