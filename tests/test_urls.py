"""The site's own address (splent_framework.urls)."""

from flask import Flask

from splent_framework.urls import absolute_url, configured_root, site_root


def test_the_deployment_names_it_whatever_the_host_header_says(monkeypatch):
    monkeypatch.setenv("SERVER_NAME", "www.hub.example.org")
    monkeypatch.delenv("PREFERRED_URL_SCHEME", raising=False)
    app = Flask(__name__)
    with app.test_request_context("/", base_url="http://internal-proxy:5000"):
        assert site_root() == "https://www.hub.example.org"
        assert absolute_url("/doi/10.1/x/") == "https://www.hub.example.org/doi/10.1/x/"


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
    app.config["SPLENT_SITE_SERVER_NAME"] = "hub.example.org"
    with app.test_request_context("/"):
        assert site_root() == "https://hub.example.org"


def _app_with_a_route():
    app = Flask(__name__)
    app.add_url_rule("/reset/<token>", "reset", lambda token: token)
    return app


def test_a_link_for_a_mail_ignores_the_host_header(monkeypatch):
    """A reset link built from the request's Host points wherever the client
    said: the deployment's address is the one a mail gives out."""
    monkeypatch.setenv("SERVER_NAME", "hub.example.org")
    monkeypatch.delenv("PREFERRED_URL_SCHEME", raising=False)
    from splent_framework.urls import external_url_for

    app = _app_with_a_route()
    with app.test_request_context("/", base_url="http://evil.example"):
        assert external_url_for("reset", token="t") == "https://hub.example.org/reset/t"


def test_a_link_keeps_the_prefix_once(monkeypatch):
    monkeypatch.delenv("PREFERRED_URL_SCHEME", raising=False)
    from splent_framework.urls import external_url_for

    app = _app_with_a_route()
    # The proxy names the prefix (the request's script root), the deployment
    # only the host.
    monkeypatch.setenv("SERVER_NAME", "example.org")
    with app.test_request_context("/hub/", base_url="http://internal/hub"):
        assert external_url_for("reset", token="t") == "https://example.org/hub/reset/t"
    # The deployment names the prefix too.
    monkeypatch.setenv("SERVER_NAME", "https://example.org/hub")
    with app.test_request_context("/hub/", base_url="http://internal/hub"):
        assert external_url_for("reset", token="t") == "https://example.org/hub/reset/t"


def test_outside_a_request_it_needs_the_address(monkeypatch):
    import pytest

    from splent_framework.urls import external_url_for

    app = _app_with_a_route()
    monkeypatch.delenv("SERVER_NAME", raising=False)
    with app.app_context():
        with pytest.raises(RuntimeError):
            external_url_for("reset", token="t")
    monkeypatch.setenv("SERVER_NAME", "hub.example.org")
    with app.app_context():
        assert external_url_for("reset", token="t") == "https://hub.example.org/reset/t"


def test_without_an_address_a_request_builds_on_its_own(monkeypatch):
    monkeypatch.delenv("SERVER_NAME", raising=False)
    from splent_framework.urls import external_url_for

    app = _app_with_a_route()
    with app.test_request_context("/", base_url="http://localhost:5012"):
        assert external_url_for("reset", token="t") == "http://localhost:5012/reset/t"
