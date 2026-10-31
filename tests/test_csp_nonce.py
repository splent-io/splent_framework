"""The per-request Content-Security-Policy nonce (csp_nonce).

Covers:
- one value for every call of one request, a new one for the next request,
  also when one app context serves both
- the value is 128 bits in base64url, which the nonce-source grammar takes
- the Jinja global, and that no header changes because of it
"""

import re

import pytest
from flask import Flask, render_template_string

from splent_framework.managers.jinja_manager import JinjaManager
from splent_framework.managers.security_headers_manager import (
    NONCE_BYTES,
    SecurityHeadersManager,
    csp_nonce,
)

# base64-value of the CSP nonce-source grammar, without padding.
NONCE_RE = re.compile(r"^[A-Za-z0-9+/_-]+$")


@pytest.fixture
def app():
    app = Flask(__name__)
    app.config["TESTING"] = True
    JinjaManager(app)
    SecurityHeadersManager.init_app(app)

    @app.route("/page")
    def page():
        return render_template_string(
            '<script nonce="{{ csp_nonce() }}"></script>'
            '<style nonce="{{ csp_nonce() }}"></style>'
        )

    return app


def nonces(html):
    return re.findall(r'nonce="([^"]+)"', html)


class TestOneRequest:
    def test_the_same_value_for_every_call(self, app):
        with app.test_request_context("/"):
            first = csp_nonce()
            assert csp_nonce() == first
            assert csp_nonce() == first

    def test_every_tag_of_a_page_carries_the_same_value(self, app):
        html = app.test_client().get("/page").get_data(as_text=True)
        script, style = nonces(html)
        assert script == style

    def test_the_value_is_128_bits_of_base64url(self, app):
        with app.test_request_context("/"):
            value = csp_nonce()
        assert NONCE_BYTES == 16
        assert len(value) == 22
        assert NONCE_RE.match(value)


class TestSeveralRequests:
    def test_each_request_gets_a_new_value(self, app):
        client = app.test_client()
        seen = {nonces(client.get("/page").get_data(as_text=True))[0] for _ in range(5)}
        assert len(seen) == 5

    def test_a_new_value_when_one_app_context_serves_several_requests(self, app):
        # The framework's fixtures keep an app context open around the test
        # client, so g is shared by every request of the test.
        with app.app_context():
            client = app.test_client()
            first = nonces(client.get("/page").get_data(as_text=True))[0]
            second = nonces(client.get("/page").get_data(as_text=True))[0]
        assert first != second

    def test_request_contexts_in_one_app_context(self, app):
        with app.app_context():
            with app.test_request_context("/"):
                first = csp_nonce()
            with app.test_request_context("/"):
                second = csp_nonce()
        assert first != second


class TestOutsideARequest:
    def test_stable_within_an_app_context(self, app):
        with app.app_context():
            assert csp_nonce() == csp_nonce()

    def test_needs_an_app_context(self):
        with pytest.raises(RuntimeError):
            csp_nonce()


class TestHeaders:
    def test_the_global_is_registered(self, app):
        assert app.jinja_env.globals["csp_nonce"] is csp_nonce

    def test_a_product_without_its_csp_table_only_reports(self, app):
        response = app.test_client().get("/page")
        assert "Content-Security-Policy" not in response.headers
        policy = response.headers["Content-Security-Policy-Report-Only"]
        assert f"'nonce-{nonces(response.get_data(as_text=True))[0]}'" in policy

    def test_a_configured_policy_is_sent_as_written(self, app):
        app.config["SPLENT_CONTENT_SECURITY_POLICY"] = "default-src 'self'"
        response = app.test_client().get("/page")
        assert response.headers["Content-Security-Policy"] == "default-src 'self'"
