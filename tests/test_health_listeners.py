"""Readiness listeners: who learns which check failed.

/readyz answers yes or no and keeps the reason in the log, which is right
for whoever can reach the port and useless to the operator who should be
told that the database stopped answering. A listener hears the names of
the failed checks after every probe, an empty list when the app is ready,
so a feature can alert on the change.
"""

import logging
import threading

from flask import Flask

from splent_framework.health import (
    readiness_listeners,
    register_readiness_check,
    register_readiness_listener,
    run_readiness_checks,
)
from splent_framework.managers.health_manager import READY_TIMEOUT_KEY, HealthManager


def _app(**config):
    app = Flask(__name__)
    app.config.update(SECRET_KEY="test", **config)
    return app


def _probe(app):
    return app.test_client().get("/readyz")


def test_a_listener_hears_every_probe_with_the_checks_that_failed():
    app = _app()
    state = {"search": True}
    heard = []
    register_readiness_check("search", lambda: state["search"], app)
    register_readiness_check("cache", lambda: True, app)
    register_readiness_listener("alerts", heard.append, app)
    HealthManager.init_app(app)

    assert _probe(app).status_code == 200
    state["search"] = False
    assert _probe(app).status_code == 503
    state["search"] = True
    assert _probe(app).status_code == 200

    assert heard == [[], ["search"], []]


def test_a_listener_runs_in_an_app_context():
    from flask import current_app

    app = _app(SITE_NAME="hub")
    seen = []
    register_readiness_listener(
        "alerts", lambda failed: seen.append(current_app.config["SITE_NAME"]), app
    )
    HealthManager.init_app(app)

    _probe(app)

    assert seen == ["hub"]


def test_a_check_that_never_answers_counts_as_failed():
    app = _app(**{READY_TIMEOUT_KEY: "0.05"})
    release = threading.Event()
    heard = []
    register_readiness_check("broken", lambda: False, app)
    register_readiness_check("hung", lambda: release.wait(5), app)
    register_readiness_check("after", lambda: True, app)
    register_readiness_listener("alerts", heard.append, app)
    HealthManager.init_app(app)

    assert _probe(app).status_code == 503
    release.set()

    assert heard == [["broken", "hung", "after"]]


def test_a_listener_that_raises_changes_nothing(caplog):
    app = _app()
    heard = []

    def broken(failed):
        raise RuntimeError("the channel is down")

    register_readiness_check("cache", lambda: True, app)
    register_readiness_listener("broken", broken, app)
    register_readiness_listener("alerts", heard.append, app)
    HealthManager.init_app(app)

    with caplog.at_level(logging.ERROR):
        response = _probe(app)

    assert response.status_code == 200
    assert heard == [[]]
    assert "readiness listener 'broken' failed" in caplog.text


def test_the_same_name_replaces_the_listener():
    app = _app()
    first, second = [], []
    register_readiness_listener("alerts", first.append, app)
    register_readiness_listener("alerts", second.append, app)
    HealthManager.init_app(app)

    _probe(app)

    assert list(readiness_listeners(app)) == ["alerts"]
    assert (first, second) == ([], [[]])


def test_running_the_checks_directly_tells_no_listener():
    app = _app()
    heard = []
    register_readiness_check("cache", lambda: False, app)
    register_readiness_listener("alerts", heard.append, app)

    assert run_readiness_checks(app) == ["cache"]
    assert heard == []


def test_the_checks_fill_the_lists_they_are_given():
    app = _app()
    register_readiness_check("a", lambda: True, app)
    register_readiness_check("b", lambda: False, app)
    finished, failed = [], []

    assert run_readiness_checks(app, finished, failed) == ["b"]
    assert (finished, failed) == (["a", "b"], ["b"])
