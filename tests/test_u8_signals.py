"""
Feature signals (signals/signal_utils.py and signals/registry.py).

blinker receivers outlive clear_registry(), so every test gets a fresh
namespace and pending table, plus unique signal names.
"""

import uuid

import pytest
from blinker import Namespace

import splent_framework.signals.signal_utils as signal_utils
from splent_framework.signals.registry import clear_registry, get_registry
from splent_framework.signals.signal_utils import connect_signal, define_signal


@pytest.fixture(autouse=True)
def isolated_signals(monkeypatch):
    monkeypatch.setattr(signal_utils, "_splent_ns", Namespace())
    monkeypatch.setattr(signal_utils, "_pending", {})
    clear_registry()
    yield
    clear_registry()


@pytest.fixture
def name():
    return f"u8-signal-{uuid.uuid4().hex}"


def test_connect_after_define_receives_sends(name):
    signal = define_signal(name, "splent_feature_producer")
    received = []

    @connect_signal(name, "splent_feature_listener")
    def on_signal(sender, **kwargs):
        received.append(kwargs["value"])

    signal.send("app", value=42)
    assert received == [42]
    entry = get_registry()[name]
    assert entry["provider"] == "splent_feature_producer"
    assert entry["listeners"] == ["splent_feature_listener"]


def test_connect_before_define_is_flushed(name):
    received = []

    @connect_signal(name, "splent_feature_listener")
    def on_signal(sender, **kwargs):
        received.append(sender)

    assert name in signal_utils._pending

    signal = define_signal(name, "splent_feature_producer")
    assert name not in signal_utils._pending

    signal.send("producer")
    assert received == ["producer"]
    # The deferred listener is recorded once its producer defines the signal.
    assert get_registry()[name]["listeners"] == ["splent_feature_listener"]


def test_absent_producer_does_not_crash(name):
    @connect_signal(name, "splent_feature_listener")
    def on_signal(sender, **kwargs):
        raise AssertionError("must never fire")

    # The decorator returns the function unchanged and nothing is registered.
    assert callable(on_signal)
    assert name not in get_registry()


def test_listener_can_veto_through_its_return_value(name):
    signal = define_signal(name, "splent_feature_comments")

    @connect_signal(name, "splent_feature_recaptcha")
    def captcha(sender, **kwargs):
        return kwargs["token"] == "ok"

    @connect_signal(name, "splent_feature_audit")
    def audit(sender, **kwargs):
        return None

    def vetoed(token):
        results = signal.send("comments", token=token)
        return any(value is False for _, value in results)

    assert vetoed("bad") is True
    assert vetoed("ok") is False


def test_pending_handler_also_vetoes_after_flush(name):
    @connect_signal(name, "splent_feature_recaptcha")
    def captcha(sender, **kwargs):
        return False

    signal = define_signal(name, "splent_feature_comments")
    assert [value for _, value in signal.send("comments")] == [False]
