"""report_degraded and request_id.

A feature that catches a failure of a service it depends on says so
through report_degraded, which logs it and hands it to whatever reporters
the product's features registered (the alerts of splent_feature_observability),
without the feature importing any of them.
"""

import logging

import pytest
from flask import Flask

from splent_framework.observability import (
    REQUEST_ID_HEADER,
    Degradation,
    degradation_reporters,
    register_degradation_reporter,
    report_degraded,
    request_id,
)


@pytest.fixture
def app():
    app = Flask(__name__)
    app.config.update(SECRET_KEY="test", TESTING=True)
    return app


def test_without_a_reporter_it_is_a_warning_in_the_log(app, caplog):
    with app.app_context(), caplog.at_level(logging.WARNING):
        report_degraded("explore", "The search index is unreachable.")

    assert "explore is degraded: The search index is unreachable." in caplog.text


def test_outside_an_app_it_still_logs(caplog):
    with caplog.at_level(logging.WARNING):
        report_degraded("mail", "The SMTP server refused the login.")

    assert "mail is degraded" in caplog.text


def test_every_reporter_gets_the_report(app):
    first, second = [], []
    register_degradation_reporter("alerts", first.append, app)
    register_degradation_reporter("status", second.append, app)
    error = ConnectionError("refused")

    with app.app_context():
        report_degraded("zenodo", "Zenodo answers 500.", exc=error, status=500)

    assert first == second
    (report,) = first
    assert isinstance(report, Degradation)
    assert (report.feature, report.message) == ("zenodo", "Zenodo answers 500.")
    assert report.exc is error
    assert report.context == {"status": 500}
    assert report.request_id == ""


def test_the_exception_goes_to_the_log_with_its_traceback(app, caplog):
    try:
        raise ConnectionError("refused")
    except ConnectionError as exc:
        with app.app_context(), caplog.at_level(logging.WARNING):
            report_degraded("explore", "The search index is unreachable.", exc=exc)

    assert caplog.records[-1].exc_info[0] is ConnectionError


def test_a_reporter_that_fails_does_not_stop_the_others(app, caplog):
    heard = []

    def broken(report):
        raise RuntimeError("no channel")

    register_degradation_reporter("broken", broken, app)
    register_degradation_reporter("alerts", heard.append, app)

    with app.app_context(), caplog.at_level(logging.ERROR):
        report_degraded("mail", "The SMTP server refused the login.")

    assert len(heard) == 1
    assert "The degradation reporter 'broken' failed." in caplog.text


def test_the_same_name_replaces_the_reporter(app):
    register_degradation_reporter("alerts", lambda r: None, app)
    register_degradation_reporter("alerts", lambda r: None, app)

    assert list(degradation_reporters(app)) == ["alerts"]


def test_a_report_in_a_request_carries_its_id(app):
    heard = []
    register_degradation_reporter("alerts", heard.append, app)

    @app.get("/")
    def home():
        report_degraded("explore", "The search index is unreachable.")
        return request_id()

    response = app.test_client().get("/", headers={REQUEST_ID_HEADER: "req-0001-ab"})

    assert response.text == "req-0001-ab"
    assert heard[0].request_id == "req-0001-ab"


def test_a_request_without_an_id_gets_one_for_all_of_it(app):
    @app.get("/")
    def home():
        return f"{request_id()} {request_id()}"

    client = app.test_client()
    first, again = client.get("/").text.split()
    assert first == again
    assert len(first) == 32
    assert client.get("/").text.split()[0] != first


@pytest.mark.parametrize(
    "given", ["short", "has space in it", "a" * 200, "<script>alert(1)</script>"]
)
def test_a_header_that_is_no_id_is_replaced(app, given):
    @app.get("/")
    def home():
        return request_id()

    answer = app.test_client().get("/", headers={REQUEST_ID_HEADER: given}).text

    assert answer != given
    assert len(answer) == 32


def test_outside_a_request_there_is_no_id(app):
    assert request_id() == ""
    with app.app_context():
        assert request_id() == ""
