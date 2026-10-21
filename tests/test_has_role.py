"""
Tests for splent_framework.decorators.decorators.has_role and role_required

Covers:
- has_role answers the question role_required asks: signed in, active and
  with one of the roles
- role_required lets the right account in and answers 403 to the rest,
  and leaves its roles on the view for required_roles to read, only the
  ones both gates accept when two are stacked
- access policies decide before the roles for the endpoints they cover,
  from the longest prefix to the shortest
"""

from functools import wraps
from types import SimpleNamespace

import pytest
from flask import Blueprint, Flask
from flask_login import LoginManager, login_user

from splent_framework.decorators.decorators import (
    _policies,
    clear_access_policies,
    has_role,
    isolated_access_policies,
    register_access_policy,
    required_roles,
    role_required,
)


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


class TestRequiredRoles:
    """What a menu entry reads to hide a door its screen would refuse."""

    def test_the_view_carries_the_roles_it_asks_for(self, app):
        assert required_roles(app.view_functions["admin"]) == ("admin",)
        assert required_roles(role_required("staff", "admin")(lambda: "")) == (
            "staff",
            "admin",
        )

    def test_no_roles_is_an_empty_tuple(self):
        assert required_roles(role_required()(lambda: "")) == ()

    def test_a_view_without_role_required_has_none(self, app):
        assert required_roles(app.view_functions["sign_in"]) is None
        assert required_roles(None) is None

    def test_a_decorator_written_with_wraps_keeps_them(self):
        def audited(view):
            @wraps(view)
            def wrapper(*args, **kwargs):
                return view(*args, **kwargs)

            return wrapper

        view = audited(role_required("admin")(lambda: ""))
        assert required_roles(view) == ("admin",)

    def test_stacked_gates_carry_the_roles_both_accept(self):
        view = role_required("admin", "staff")(
            role_required("staff", "user")(lambda: "")
        )
        assert required_roles(view) == ("staff",)

    def test_stacked_gates_with_no_role_in_common_carry_none(self):
        view = role_required("admin")(role_required("user")(lambda: ""))
        assert required_roles(view) == ()

    def test_stacked_gates_carry_the_roles_they_let_in(self, app):
        @app.route("/members")
        @role_required("admin", "user")
        @role_required("user")
        def members():
            return "members"

        roles = required_roles(app.view_functions["members"])
        assert roles == ("user",)
        for account_id, account in ACCOUNTS.items():
            client = app.test_client()
            client.get(f"/as/{account_id}")
            let_in = client.get("/members").status_code == 200
            with app.test_request_context():
                login_user(account, force=True)
                assert has_role(*roles) is let_in, account_id


class TestAccessPolicy:
    """A feature with finer rules decides for another feature's screens."""

    @pytest.fixture
    def app(self, app):
        events = Blueprint("events", __name__)

        @events.route("/events/admin")
        @role_required("admin")
        def admin_index():
            return "events"

        @events.route("/events/admin/<int:edition_id>")
        @role_required("admin")
        def admin_edit(edition_id):
            return f"edition {edition_id}"

        app.register_blueprint(events)
        yield app
        clear_access_policies()

    @staticmethod
    def _signed_in(app, account_id):
        client = app.test_client()
        client.get(f"/as/{account_id}")
        return client

    def test_without_a_policy_the_roles_decide(self, app):
        assert self._signed_in(app, "2").get("/events/admin").status_code == 403
        assert self._signed_in(app, "1").get("/events/admin").data == b"events"

    def test_a_policy_lets_an_account_in(self, app):
        register_access_policy("events.admin", lambda user, endpoint, args: True)

        assert self._signed_in(app, "2").get("/events/admin").data == b"events"

    def test_a_policy_refuses_an_admin(self, app):
        register_access_policy("events.admin", lambda user, endpoint, args: False)

        assert self._signed_in(app, "1").get("/events/admin").status_code == 403

    def test_no_opinion_falls_back_to_the_roles(self, app):
        register_access_policy("events.admin", lambda user, endpoint, args: None)

        assert self._signed_in(app, "2").get("/events/admin").status_code == 403
        assert self._signed_in(app, "1").get("/events/admin").data == b"events"

    def test_the_policy_sees_the_user_endpoint_and_arguments(self, app):
        seen = []

        def policy(user, endpoint, args):
            seen.append((user.id, endpoint, args))
            return args.get("edition_id") == 7

        register_access_policy("events.admin", policy)
        client = self._signed_in(app, "2")

        assert client.get("/events/admin/7").data == b"edition 7"
        assert client.get("/events/admin/8").status_code == 403
        assert seen[0] == (2, "events.admin_edit", {"edition_id": 7})

    def test_the_longest_prefix_wins(self, app):
        register_access_policy("events.", lambda user, endpoint, args: False)
        register_access_policy("events.admin_edit", lambda user, endpoint, args: True)
        client = self._signed_in(app, "2")

        assert client.get("/events/admin/7").status_code == 200
        assert client.get("/events/admin").status_code == 403

    def test_other_screens_are_not_covered(self, app):
        register_access_policy("events.admin", lambda user, endpoint, args: True)

        assert self._signed_in(app, "2").get("/admin").status_code == 403

    def test_a_policy_that_raises_refuses(self, app):
        def broken(user, endpoint, args):
            raise RuntimeError("boom")

        register_access_policy("events.admin", broken)

        assert self._signed_in(app, "1").get("/events/admin").status_code == 403

    def test_a_policy_cannot_open_the_door_to_an_inactive_account(self, app):
        register_access_policy("events.admin", lambda user, endpoint, args: True)

        assert self._signed_in(app, "3").get("/events/admin").status_code == 403

    def test_anonymous_visitors_still_go_to_the_login(self, app):
        calls = []
        register_access_policy(
            "events.admin", lambda user, endpoint, args: calls.append(1) or True
        )

        response = app.test_client().get("/events/admin")

        # No login view is set here, so login_required answers 401 itself.
        assert response.status_code == 401
        assert calls == []

    def test_has_role_follows_the_policy_for_an_endpoint(self, app):
        register_access_policy("events.admin", lambda user, endpoint, args: True)

        with app.test_request_context():
            login_user(ACCOUNTS["2"], force=True)
            assert has_role("admin", endpoint="events.admin_index") is True
            assert has_role("admin") is False
            assert has_role("admin", endpoint="admin") is False

    def test_a_policy_that_passes_leaves_it_to_a_shorter_one(self, app):
        register_access_policy("events.", lambda user, endpoint, args: True)
        register_access_policy("events.admin_edit", lambda user, endpoint, args: None)

        assert self._signed_in(app, "2").get("/events/admin/7").status_code == 200

    def test_when_every_policy_passes_the_roles_decide(self, app):
        register_access_policy("events.", lambda user, endpoint, args: None)
        register_access_policy("events.admin_edit", lambda user, endpoint, args: None)

        assert self._signed_in(app, "2").get("/events/admin/7").status_code == 403
        assert self._signed_in(app, "1").get("/events/admin/7").status_code == 200

    @pytest.mark.parametrize("prefix", ["events", ".admin", ""])
    def test_a_prefix_names_the_blueprint_and_a_dot(self, prefix):
        with pytest.raises(ValueError):
            register_access_policy(prefix, lambda user, endpoint, args: True)

    def test_a_whole_blueprint_is_a_valid_prefix(self, app):
        register_access_policy("events.", lambda user, endpoint, args: True)

        assert self._signed_in(app, "2").get("/events/admin").data == b"events"

    def test_replacing_a_policy_is_said_out_loud(self, app, caplog):
        def first(user, endpoint, args):
            return None

        def second(user, endpoint, args):
            return None

        register_access_policy("events.admin", first)
        register_access_policy("events.admin", first)
        assert "replaced" not in caplog.text

        register_access_policy("events.admin", second)
        assert "replaced" in caplog.text


class TestIsolatedAccessPolicies:
    @staticmethod
    def _startup(user, endpoint, args):
        return True

    def test_the_block_starts_empty_and_the_registry_comes_back(self):
        register_access_policy("events.admin", self._startup)
        try:
            with isolated_access_policies():
                assert _policies == {}
                register_access_policy("post.admin", lambda u, e, a: False)

            assert _policies == {"events.admin": self._startup}
        finally:
            clear_access_policies()

    def test_the_registry_comes_back_after_an_error(self):
        register_access_policy("events.admin", self._startup)
        try:
            with pytest.raises(RuntimeError):
                with isolated_access_policies():
                    raise RuntimeError("boom")

            assert _policies == {"events.admin": self._startup}
        finally:
            clear_access_policies()
