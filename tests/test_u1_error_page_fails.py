"""An error page that cannot be drawn still answers with its status.

During a database outage the product's 500.html runs the context
processors, which load the signed-in user from the dead database, so the
handler raised again and gunicorn sent an empty 500 with no page at all,
and an API client got HTML. Whatever handler answers (the product's own
errors.py or the framework's), a failure while drawing it now falls back
to the plain page, or to JSON for a client that asked for JSON.
"""

import types

import pytest
from flask import Flask, abort

from splent_framework.managers.error_handler_manager import ErrorHandlerManager


def _broken_page(app, e):
    raise RuntimeError("the database is down")


@pytest.fixture
def app(monkeypatch):
    monkeypatch.setenv("SPLENT_APP", "no_such_product_for_error_tests")
    product_errors = types.SimpleNamespace(
        handle_500=_broken_page, handle_404=_broken_page
    )
    monkeypatch.setattr(
        ErrorHandlerManager, "_import_custom_handlers", lambda self: product_errors
    )
    app = Flask(__name__)
    app.config["PROPAGATE_EXCEPTIONS"] = False
    ErrorHandlerManager(app).register_error_handlers()

    @app.get("/boom")
    def boom():
        raise RuntimeError("view failed")

    @app.get("/missing")
    def missing():
        abort(404)

    return app


def test_a_500_page_that_fails_still_answers_500_with_a_page(app):
    response = app.test_client().get("/boom")
    assert response.status_code == 500
    assert b"Internal Server Error" in response.data


def test_an_api_client_gets_json(app):
    response = app.test_client().get("/boom", headers={"Accept": "application/json"})
    assert response.status_code == 500
    assert response.is_json
    assert response.get_json()["code"] == "internal_error"


def test_a_404_page_that_fails_still_answers_404(app):
    response = app.test_client().get("/missing")
    assert response.status_code == 404
