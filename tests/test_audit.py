"""The audit API: record_event, and the recorder a feature registers.

Any feature records what happened (an account deleted, a token revoked)
without knowing whether the product keeps a trail. Without a recorder
nothing happens; with one, it receives the event with who acted and from
where, and never a credential.
"""

import logging

import pytest
from flask import Flask
from flask_login import LoginManager, UserMixin, login_user

from splent_framework.audit import (
    AuditEvent,
    audit_enabled,
    record_event,
    register_audit_recorder,
    scrub_data,
    secret_key,
)


class Account(UserMixin):
    def __init__(self, account_id):
        self.id = account_id


@pytest.fixture
def app():
    app = Flask(__name__)
    app.config.update(SECRET_KEY="test", TESTING=True)
    login = LoginManager(app)
    login.user_loader(lambda account_id: Account(int(account_id)))
    return app


@pytest.fixture
def kept(app):
    events = []
    register_audit_recorder(events.append, app)
    return events


def test_without_a_recorder_nothing_is_kept(app):
    with app.app_context():
        assert not audit_enabled()
        assert record_event("account.deleted", target_type="user", target_id=3) is False


def test_outside_an_app_nothing_is_kept_and_nothing_raises():
    assert record_event("account.deleted") is False
    assert not audit_enabled()


def test_a_recorder_gets_the_event(app, kept):
    with app.app_context():
        assert audit_enabled()
        assert record_event(
            "dataset.withdrawn",
            target_type="dataset",
            target_id=12,
            data={"reason": "copyright"},
        )

    (event,) = kept
    assert isinstance(event, AuditEvent)
    assert (event.action, event.outcome) == ("dataset.withdrawn", "success")
    assert (event.target_type, event.target_id) == ("dataset", "12")
    assert event.data == {"reason": "copyright"}
    assert event.occurred_at.tzinfo is None
    assert event.session is None


def test_outside_a_request_the_actor_is_the_system(app, kept):
    with app.app_context():
        record_event("account.deleted")

    assert (kept[0].actor, kept[0].actor_id) == ("system", None)
    assert (kept[0].ip, kept[0].endpoint, kept[0].request_id) == ("", "", "")


def test_in_a_request_it_says_who_and_from_where(app, kept):
    @app.post("/tokens/<int:token_id>/revoke")
    def revoke(token_id):
        login_user(Account(7))
        record_event("token.revoked", target_type="api_token", target_id=token_id)
        return "ok"

    response = app.test_client().post(
        "/tokens/5/revoke?next=/secret-link",
        headers={"User-Agent": "curl/8", "X-Request-ID": "abcd-1234-ef"},
        environ_base={"REMOTE_ADDR": "203.0.113.9"},
    )

    assert response.status_code == 200
    (event,) = kept
    assert (event.actor, event.actor_id) == ("user", 7)
    assert event.ip == "203.0.113.9"
    assert event.user_agent == "curl/8"
    assert event.request_id == "abcd-1234-ef"
    assert (event.method, event.endpoint) == ("POST", "revoke")
    # The endpoint, never the URL: a URL may carry a token.
    assert "secret-link" not in repr(event)


def test_nobody_signed_in_is_anonymous(app, kept):
    @app.post("/login")
    def login():
        record_event("account.login_failed", outcome="failure")
        return "no"

    app.test_client().post("/login")

    assert (kept[0].actor, kept[0].actor_id, kept[0].outcome) == (
        "anonymous",
        None,
        "failure",
    )


def test_the_caller_may_name_the_actor(app, kept):
    with app.app_context():
        record_event("account.created", actor=Account(4))
        record_event("account.created", actor=9)
        record_event("account.created", actor="system")

    assert [(e.actor, e.actor_id) for e in kept] == [
        ("user", 4),
        ("user", 9),
        ("system", None),
    ]


def test_the_session_reaches_the_recorder(app, kept):
    session = object()
    with app.app_context():
        record_event("account.deleted", session=session)

    assert kept[0].session is session


@pytest.mark.parametrize(
    "action", ["deleted", "Account.Deleted", "account deleted", "", None, "account."]
)
def test_an_action_is_area_dot_verb(app, action):
    # Refused with or without a recorder, so a product without the trail
    # still finds the mistake in its tests.
    with app.app_context(), pytest.raises(ValueError):
        record_event(action)


def test_an_unknown_outcome_is_refused(app):
    with app.app_context(), pytest.raises(ValueError):
        record_event("account.deleted", outcome="ok")


def test_an_actor_that_is_no_account_is_refused(app, kept):
    with app.app_context(), pytest.raises(ValueError):
        record_event("account.deleted", actor="ada@example.org")


def test_a_recorder_that_fails_is_logged_and_the_call_goes_on(app, caplog):
    def broken(event):
        raise RuntimeError("the database is gone")

    register_audit_recorder(broken, app)
    with app.app_context(), caplog.at_level(logging.ERROR):
        assert record_event("account.deleted", target_type="user", target_id=1) is False

    assert "could not record account.deleted on user 1" in caplog.text


def test_credentials_never_reach_the_recorder(app, kept):
    with app.app_context():
        record_event(
            "account.password_changed",
            data={
                "password": "hunter2",
                "new_password": "hunter3",
                "csrf_token": "abc",
                "X-API-Key": "k",
                "nested": {"access_token": "t", "scopes": ["read"]},
                "token_id": 3,
                "email_verified": True,
            },
        )

    assert kept[0].data == {
        "password": "[removed]",
        "new_password": "[removed]",
        "csrf_token": "[removed]",
        "X-API-Key": "[removed]",
        "nested": {"access_token": "[removed]", "scopes": ["read"]},
        "token_id": 3,
        "email_verified": True,
    }


def test_data_becomes_json_values_and_stays_small():
    assert scrub_data({"when": __import__("datetime").date(2026, 1, 2)}) == {
        "when": "2026-01-02"
    }
    assert scrub_data(None) == {}
    assert scrub_data("plain") == {"value": "plain"}
    big = scrub_data({f"k{i}": "x" * 100 for i in range(100)})
    assert big["truncated"] is True


@pytest.mark.parametrize(
    "name, secret",
    [
        ("password", True),
        ("Authorization", True),
        ("refresh_token", True),
        ("dsn", True),
        ("token_id", False),
        ("token_prefix", False),
        ("tokens_count", False),
        ("keyword", False),
        ("passport", False),
    ],
)
def test_which_keys_hold_a_credential(name, secret):
    assert secret_key(name) is secret
