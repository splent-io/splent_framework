"""The site's own address (splent_framework.urls)."""

from flask import Flask

from splent_framework.urls import absolute_url, configured_root, site_root


def test_the_deployment_names_it_whatever_the_host_header_says(monkeypatch):
    monkeypatch.setenv("SERVER_NAME", "www.uvlhub.io")
    monkeypatch.delenv("PREFERRED_URL_SCHEME", raising=False)
    app = Flask(__name__)
    with app.test_request_context("/", base_url="http://internal-proxy:5000"):
        assert site_root() == "https://www.uvlhub.io"
        assert absolute_url("/doi/10.1/x/") == "https://www.uvlhub.io/doi/10.1/x/"


def test_its_scheme_is_the_deployments(monkeypatch):
    monkeypatch.setenv("SERVER_NAME", "hub.test:8443")
    monkeypatch.setenv("PREFERRED_URL_SCHEME", "http")
    assert configured_root() == "http://hub.test:8443"


def test_without_it_the_request_and_then_localhost(monkeypatch):
    monkeypatch.delenv("SERVER_NAME", raising=False)
    app = Flask(__name__)
    with app.test_request_context("/", base_url="http://localhost:5012"):
        assert site_root() == "http://localhost:5012"
    with app.app_context():
        assert site_root() == "http://localhost"


def test_the_apps_config_does_not_bind_routing(monkeypatch):
    # The routing's SERVER_NAME is not read: a product sets the address in
    # the environment, or as SPLENT_SITE_SERVER_NAME in its config.
    monkeypatch.delenv("SERVER_NAME", raising=False)
    app = Flask(__name__)
    app.config["SPLENT_SITE_SERVER_NAME"] = "uvlhub.io"
    with app.test_request_context("/"):
        assert site_root() == "https://uvlhub.io"
