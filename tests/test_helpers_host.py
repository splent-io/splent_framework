"""Host mapping used by feature locustfiles and selenium e2e tests."""

import importlib
import sys

import pytest

from splent_framework.utils import workspace_env

MODULE = "splent_framework.environment.host"


@pytest.fixture
def host(monkeypatch):
    """Import host.py fresh, without letting it read the workspace .env."""
    monkeypatch.setattr(workspace_env, "load_workspace_env", lambda: "")
    monkeypatch.delitem(sys.modules, MODULE, raising=False)
    for name in ("WORKING_DIR", "SELENIUM_TARGET_URL", "LOCUST_TARGET_URL"):
        monkeypatch.delenv(name, raising=False)
    return importlib.import_module(MODULE)


# Every SPLENT container, `splent locust` and the product .env files set
# WORKING_DIR=/workspace without a trailing slash.
@pytest.mark.parametrize(
    "working_dir", [None, "", "/workspace", "/workspace/", "/vagrant", "/vagrant/"]
)
def test_locust_host_for_every_known_working_dir(host, monkeypatch, working_dir):
    if working_dir is not None:
        monkeypatch.setenv("WORKING_DIR", working_dir)
    assert host.get_host_for_locust_testing() == "http://localhost:5000"


@pytest.mark.parametrize(
    "working_dir", [None, "", "/workspace", "/workspace/", "/vagrant", "/vagrant/"]
)
def test_selenium_host_for_every_known_working_dir(host, monkeypatch, working_dir):
    if working_dir is not None:
        monkeypatch.setenv("WORKING_DIR", working_dir)
    assert host.get_host_for_selenium_testing() == "http://localhost:5000"


def test_selenium_target_url_wins(host, monkeypatch):
    monkeypatch.setenv("WORKING_DIR", "/workspace")
    monkeypatch.setenv("SELENIUM_TARGET_URL", "http://my_app_web:5000")
    assert host.get_host_for_selenium_testing() == "http://my_app_web:5000"


def test_selenium_target_url_wins_over_unknown_working_dir(host, monkeypatch):
    monkeypatch.setenv("WORKING_DIR", "/somewhere/else")
    monkeypatch.setenv("SELENIUM_TARGET_URL", "http://proxy")
    assert host.get_host_for_selenium_testing() == "http://proxy"


def test_locust_target_url_wins(host, monkeypatch):
    monkeypatch.setenv("WORKING_DIR", "/somewhere/else")
    monkeypatch.setenv("LOCUST_TARGET_URL", "http://my_app_web:5000")
    assert host.get_host_for_locust_testing() == "http://my_app_web:5000"


def test_unknown_working_dir_names_the_fix(host, monkeypatch):
    monkeypatch.setenv("WORKING_DIR", "/somewhere/else")
    with pytest.raises(ValueError) as exc:
        host.get_host_for_locust_testing()
    message = str(exc.value)
    assert "/somewhere/else" in message
    assert "/workspace" in message
    assert "LOCUST_TARGET_URL" in message


def test_unknown_working_dir_names_the_selenium_override(host, monkeypatch):
    monkeypatch.setenv("WORKING_DIR", "/somewhere/else")
    with pytest.raises(ValueError, match="SELENIUM_TARGET_URL"):
        host.get_host_for_selenium_testing()


def test_unknown_test_type(host):
    with pytest.raises(ValueError, match="Unknown test type"):
        host.get_host_for_testing("jmeter")
