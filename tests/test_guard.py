"""What a public form checks before it acts (splent_framework.guard)."""

import pytest
from flask import Flask

from splent_framework.guard import NOT_VERIFIED, RATE_LIMITED, form_guard
from splent_framework.signals.registry import get_signal


@pytest.fixture
def app():
    app = Flask(__name__)
    app.config["TEST_FORM_MAX"] = 2
    return app


@pytest.fixture
def guard():
    guard = form_guard(
        "testform", "splent_feature_test", per_address=5, setting="TEST_FORM_MAX"
    )
    yield guard
    guard.throttle.reset()


def _post(app, guard, address="198.51.100.7"):
    with app.test_request_context(
        "/", method="POST", data={"answer": "42"}, environ_base={"REMOTE_ADDR": address}
    ):
        return guard.check()


def test_a_post_within_the_budget_goes_on(app, guard):
    assert _post(app, guard) is None


def test_the_signal_is_the_one_listeners_already_know(guard):
    assert get_signal("testform-submitting") is guard.signal


def test_a_listener_that_says_no_turns_the_post_down(app, guard):
    seen = {}

    def captcha(sender, form=None, remoteip=None, **kwargs):
        seen.update(form=dict(form), remoteip=remoteip)
        return False

    with guard.signal.connected_to(captcha):
        assert _post(app, guard).reason == NOT_VERIFIED
    assert seen == {"form": {"answer": "42"}, "remoteip": "198.51.100.7"}


def test_a_listener_with_nothing_to_say_lets_it_through(app, guard):
    def spam_filter(sender, **kwargs):
        return None

    with guard.signal.connected_to(spam_filter):
        assert _post(app, guard) is None


def test_past_the_budget_the_post_is_refused_with_a_wait(app, guard):
    _post(app, guard)
    _post(app, guard)

    refused = _post(app, guard)

    assert refused.reason == RATE_LIMITED
    assert 0 < refused.retry_after <= 3600
    assert _post(app, guard, address="198.51.100.8") is None


def test_guessing_the_captcha_spends_the_budget(app, guard):
    def captcha(sender, **kwargs):
        return False

    with guard.signal.connected_to(captcha):
        _post(app, guard)
        _post(app, guard)

        assert _post(app, guard).reason == RATE_LIMITED


def test_a_budget_of_zero_is_none(app, guard):
    app.config["TEST_FORM_MAX"] = 0
    for _ in range(10):
        assert _post(app, guard) is None
