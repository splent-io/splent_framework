"""/healthz and /readyz, answered before the request reaches Flask.

The only probe a deployment had was GET / below 500, which says nothing
about the database and fails when the home page has a bug. autodeploy
needs a readiness answer to roll back on (PL-3).
"""

import json
import logging
import threading

import pytest
from flask import Flask, abort, session

from splent_framework.db import db
from splent_framework.health import register_readiness_check
from splent_framework.managers.health_manager import (
    HEALTH_PATH_KEY,
    READY_PATH_KEY,
    READY_TIMEOUT_KEY,
    VERSION_PATH_KEY,
    HealthManager,
)


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    for key in (HEALTH_PATH_KEY, READY_PATH_KEY, READY_TIMEOUT_KEY, VERSION_PATH_KEY):
        monkeypatch.delenv(key, raising=False)


def _app(tmp_path, with_db=True, **config):
    app = Flask(__name__)
    app.config.update(SECRET_KEY="test", **config)
    if with_db:
        app.config["SQLALCHEMY_DATABASE_URI"] = f"sqlite:///{tmp_path}/health.db"
        db.init_app(app)

    @app.before_request
    def everything_needs_a_login():
        # A feature that turns every request away must not make the
        # process look dead or unready.
        session["seen"] = True
        abort(403)

    return app


def _get(app, path, method="GET"):
    return app.test_client().open(path, method=method)


def test_healthz_says_alive_without_touching_the_app(tmp_path):
    app = _app(tmp_path)
    HealthManager.init_app(app)

    response = _get(app, "/healthz")

    assert response.status_code == 200
    assert response.json == {"status": "ok"}
    assert response.headers["Cache-Control"] == "no-store"
    assert "Set-Cookie" not in response.headers
    # Any other path still goes through the app and its hooks.
    assert _get(app, "/elsewhere").status_code == 403


def test_readyz_checks_the_database(tmp_path):
    app = _app(tmp_path)
    HealthManager.init_app(app)

    response = _get(app, "/readyz")

    assert response.status_code == 200
    assert response.json == {"status": "ok"}
    assert "Set-Cookie" not in response.headers


def test_a_failing_check_is_503_and_the_reason_stays_in_the_log(tmp_path, caplog):
    app = _app(tmp_path)

    def search():
        raise ConnectionError("search-node-7.internal:9200 refused")

    register_readiness_check("search", search, app)
    HealthManager.init_app(app)

    with caplog.at_level(logging.WARNING):
        response = _get(app, "/readyz")

    assert response.status_code == 503
    assert json.loads(response.data) == {"status": "unavailable"}
    assert b"search" not in response.data
    assert "'search'" in caplog.text
    assert "refused" in caplog.text


def test_a_check_that_answers_false_is_not_ready(tmp_path):
    app = _app(tmp_path, with_db=False)
    register_readiness_check("queue", lambda: False, app)
    HealthManager.init_app(app)

    assert _get(app, "/readyz").status_code == 503


def test_without_a_database_there_is_nothing_to_check(tmp_path):
    app = _app(tmp_path, with_db=False)
    HealthManager.init_app(app)

    assert _get(app, "/readyz").status_code == 200


class _Store:
    def __init__(self, up=True):
        self.up = up

    def ping(self):
        if not self.up:
            raise ConnectionError("Connection refused")
        return True


def test_readyz_checks_a_session_store_that_answers_a_ping(tmp_path):
    # With the Redis of the sessions down every page fails, and /readyz
    # said ok, so a deployment would not roll back.
    from flask.sessions import SecureCookieSessionInterface

    app = _app(tmp_path)
    store = _Store()
    # Its own interface: Flask's default one is shared by every app.
    app.session_interface = SecureCookieSessionInterface()
    app.session_interface.client = store
    HealthManager.init_app(app)

    assert _get(app, "/readyz").status_code == 200
    store.up = False
    assert _get(app, "/readyz").status_code == 503


def test_a_session_store_without_a_ping_adds_no_check(tmp_path):
    from splent_framework.health import readiness_checks

    app = _app(tmp_path)
    HealthManager.init_app(app)

    assert set(readiness_checks(app)) == {"database"}


def test_a_hung_check_answers_503_in_time_and_does_not_pile_up(tmp_path):
    app = _app(tmp_path, with_db=False, **{READY_TIMEOUT_KEY: "0.05"})
    release = threading.Event()
    calls = []

    def hung():
        calls.append(1)
        release.wait(5)
        return True

    register_readiness_check("hung", hung, app)
    HealthManager.init_app(app)

    assert _get(app, "/readyz").status_code == 503
    # Still hung: the next probe does not start another thread.
    assert _get(app, "/readyz").status_code == 503
    assert len(calls) == 1
    release.set()


def test_probes_that_arrive_together_share_the_answer(tmp_path):
    """The container's healthcheck and a monitor may ask at once. The second
    was told the app was not ready, and a deployment could roll back on it."""
    app = _app(tmp_path, with_db=False, **{READY_TIMEOUT_KEY: "5"})
    running, release = threading.Event(), threading.Event()
    calls, answers = [], []

    def slow():
        calls.append(1)
        running.set()
        return release.wait(5)

    register_readiness_check("slow", slow, app)
    HealthManager.init_app(app)

    def probe():
        answers.append(_get(app, "/readyz").status_code)

    first = threading.Thread(target=probe)
    second = threading.Thread(target=probe)
    first.start()
    assert running.wait(5)
    second.start()
    second.join(0.1)
    release.set()
    first.join(5)
    second.join(5)

    assert answers == [200, 200]
    assert len(calls) == 1


def test_only_get_and_head(tmp_path):
    app = _app(tmp_path)
    HealthManager.init_app(app)

    post = _get(app, "/readyz", method="POST")
    assert post.status_code == 405
    assert post.headers["Allow"] == "GET, HEAD"
    assert _get(app, "/healthz", method="DELETE").status_code == 405
    head = _get(app, "/healthz", method="HEAD")
    assert head.status_code == 200
    assert head.data == b""


def test_paths_come_from_the_environment_and_can_be_turned_off(tmp_path, monkeypatch):
    monkeypatch.setenv(HEALTH_PATH_KEY, "/live")
    monkeypatch.setenv(READY_PATH_KEY, "off")
    app = _app(tmp_path, **{HEALTH_PATH_KEY: "/ignored"})
    HealthManager.init_app(app)

    assert _get(app, "/live").status_code == 200
    assert _get(app, "/healthz").status_code == 403
    assert _get(app, "/readyz").status_code == 403


def test_a_route_on_the_same_path_is_reported(tmp_path, caplog):
    app = _app(tmp_path, with_db=False)
    app.add_url_rule("/healthz", "mine", lambda: "mine")

    with caplog.at_level(logging.WARNING):
        HealthManager.init_app(app)

    assert "/healthz" in caplog.text
    assert _get(app, "/healthz").json == {"status": "ok"}


def test_the_factory_wraps_it_last():
    from splent_framework import app_factory

    assert app_factory._PIPELINE[-1][0] == "health"


def _product(tmp_path, monkeypatch, version='version = "0.3.2"'):
    product = tmp_path / "shop_app"
    product.mkdir()
    (product / "pyproject.toml").write_text(
        f'[project]\nname = "shop_app"\n{version}\n'
    )
    monkeypatch.setenv("WORKING_DIR", str(tmp_path))
    monkeypatch.setenv("SPLENT_APP", "shop_app")


def test_version_names_the_product_and_its_release(tmp_path, monkeypatch):
    _product(tmp_path, monkeypatch)
    app = _app(tmp_path)
    HealthManager.init_app(app)

    response = _get(app, "/version")

    assert response.status_code == 200
    assert response.json == {"product": "shop_app", "version": "0.3.2"}
    assert response.headers["Cache-Control"] == "no-store"
    assert "Set-Cookie" not in response.headers
    assert _get(app, "/version", method="POST").status_code == 405
    # The probes still say only yes or no.
    assert _get(app, "/healthz").json == {"status": "ok"}


def test_version_falls_back_to_the_installed_package(tmp_path, monkeypatch):
    from importlib import metadata

    monkeypatch.setenv("WORKING_DIR", str(tmp_path))
    monkeypatch.setenv("SPLENT_APP", "shop_app")
    monkeypatch.setattr(metadata, "version", lambda name: "1.4.0")
    app = _app(tmp_path)
    HealthManager.init_app(app)

    assert _get(app, "/version").json == {"product": "shop_app", "version": "1.4.0"}


def test_without_a_version_the_path_is_the_apps(tmp_path, monkeypatch):
    _product(tmp_path, monkeypatch, version="")
    app = _app(tmp_path)
    HealthManager.init_app(app)

    assert _get(app, "/version").status_code == 403


def test_version_can_move_or_be_turned_off(tmp_path, monkeypatch):
    _product(tmp_path, monkeypatch)
    monkeypatch.setenv(VERSION_PATH_KEY, "/about/version")
    app = _app(tmp_path)
    HealthManager.init_app(app)
    assert _get(app, "/about/version").json["version"] == "0.3.2"
    assert _get(app, "/version").status_code == 403

    monkeypatch.setenv(VERSION_PATH_KEY, "off")
    app = _app(tmp_path)
    HealthManager.init_app(app)
    assert _get(app, "/about/version").status_code == 403
