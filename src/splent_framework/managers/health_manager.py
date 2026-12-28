"""Liveness and readiness probes, ``/healthz`` and ``/readyz``, and ``/version``.

A deployment needs to ask two questions of a container. Is the process
alive (``/healthz``), and can it serve, with the database and the services
the product declares reachable (``/readyz``). autodeploy migrates, waits
for ``/readyz`` and rolls back when it never says yes. Until now the only
probe was ``GET /`` below 500, which a broken database answered with a
200 from a cached page and a healthy app answered with a 500 when the home
page had a bug.

Both are answered by a WSGI middleware wrapped around the whole app, the
last step of the factory. A probe therefore runs no feature's
before-request hook, opens no session, sets no cookie and is never subject
to CSRF, and a feature that redirects every request (a setup wizard, a
maintenance page) cannot make the process look dead. GET and HEAD only.

The body says ``{"status": "ok"}`` or ``{"status": "unavailable"}`` and
nothing else: which check failed and why goes to the log, not to whoever
can reach the port.

``/readyz`` runs every check registered with
:func:`register_readiness_check`. The framework registers ``database``
(``SELECT 1``) when the app has one, ``sessions`` when the session store
the session feature installed answers a ping (Redis: every page reads the
session, so with it down nothing works), and the task executor registers
``tasks`` when it queues work in Redis. A feature registers its own
service in ``init_feature``::

    from splent_framework.health import register_readiness_check

    register_readiness_check("search", lambda: client.ping(), app)

A check is ready when it returns anything but False and raises nothing.
The checks run in an app context, in a thread of their own, and a probe
that has not finished in ``SPLENT_READY_TIMEOUT`` seconds (3 by default)
answers 503. Probes that arrive together share one run of the checks and
its answer. Once a run is past its time, the next probes answer 503 at once
instead of piling up more threads on the same hung service.

Whoever probes (the container's healthcheck, autodeploy, an outside
monitor) learns only yes or no. A feature that wants to know which check
failed, to alert someone, registers a listener, told after every probe
with the names of the checks that failed, an empty list when the app is
ready::

    from splent_framework.health import register_readiness_listener

    register_readiness_listener("alerts", lambda failed: ..., app)

A check that had not finished when the probe gave up counts as failed. The
listener runs in the probe's thread, in an app context, so it returns at
once and hands anything slow (a message to send) to a thread of its own; a
listener that raises is logged and changes nothing in the answer.

``/version`` says which product and which release of it is running, read
once at start from the product's ``pyproject.toml`` (or the installed
package when there is none)::

    {"product": "splent_marketplace_app", "version": "0.3.2"}

so whoever deployed it can tell the new release is live. Only the product's
own version, never the framework's or the features', and nothing when the
version cannot be read.

Settings, read from the environment first and the product config second:

``SPLENT_HEALTH_PATH``, ``SPLENT_READY_PATH``, ``SPLENT_VERSION_PATH``
    Where each answers, ``/healthz``, ``/readyz`` and ``/version`` by
    default. ``off`` turns one off.
``SPLENT_READY_TIMEOUT``
    Seconds a readiness probe may take.
"""

import json
import logging
import os
import threading
import time

logger = logging.getLogger(__name__)

HEALTH_PATH_KEY = "SPLENT_HEALTH_PATH"
READY_PATH_KEY = "SPLENT_READY_PATH"
READY_TIMEOUT_KEY = "SPLENT_READY_TIMEOUT"
VERSION_PATH_KEY = "SPLENT_VERSION_PATH"
DEFAULT_HEALTH_PATH = "/healthz"
DEFAULT_READY_PATH = "/readyz"
DEFAULT_VERSION_PATH = "/version"
DEFAULT_READY_TIMEOUT = 3.0

CHECKS_KEY = "splent_readiness_checks"
LISTENERS_KEY = "splent_readiness_listeners"
_OFF = {"off", "false", "0", "none"}


def register_readiness_check(name: str, check, app=None) -> None:
    """Make ``/readyz`` depend on ``check()``. A second call with the same
    name replaces the first."""
    if app is None:
        from flask import current_app

        app = current_app._get_current_object()
    app.extensions.setdefault(CHECKS_KEY, {})[name] = check


def readiness_checks(app) -> dict:
    return dict(app.extensions.get(CHECKS_KEY, {}))


def register_readiness_listener(name: str, listener, app=None) -> None:
    """Call ``listener(failed)`` after every readiness probe, with the names
    of the checks that failed (empty when the app is ready). A second call
    with the same name replaces the first."""
    if app is None:
        from flask import current_app

        app = current_app._get_current_object()
    app.extensions.setdefault(LISTENERS_KEY, {})[name] = listener


def readiness_listeners(app) -> dict:
    return dict(app.extensions.get(LISTENERS_KEY, {}))


def run_readiness_checks(app, finished=None, failed=None) -> list[str]:
    """Run every check in an app context. Returns the names that failed.

    ``finished`` and ``failed``, when given, are lists filled as the checks
    run, so whoever stops waiting knows which ones never answered.
    """
    finished = [] if finished is None else finished
    failed = [] if failed is None else failed
    with app.app_context():
        for name, check in readiness_checks(app).items():
            try:
                ok = check() is not False
            except Exception:
                logger.warning("Readiness check %r failed.", name, exc_info=True)
                ok = False
            else:
                if not ok:
                    logger.warning("Readiness check %r said not ready.", name)
            if not ok:
                failed.append(name)
            finished.append(name)
    return list(failed)


def tell_readiness_listeners(app, failed) -> None:
    """Give every listener the outcome of a probe. Never raises."""
    listeners = readiness_listeners(app)
    if not listeners:
        return
    with app.app_context():
        for name, listener in listeners.items():
            try:
                listener(list(failed))
            except Exception:
                logger.exception("The readiness listener %r failed.", name)


def _database_check():
    from sqlalchemy import text

    from splent_framework.db import db

    db.session.execute(text("SELECT 1"))
    return True


def _session_store_check(app):
    """A ping of the session store, when its client answers one.

    Flask-Session keeps the client of a Redis store as ``client``. A store
    that answers no ping (the filesystem) has nothing to check here.
    """
    client = getattr(getattr(app, "session_interface", None), "client", None)
    ping = getattr(client, "ping", None)
    if not callable(ping):
        return None

    def sessions():
        return bool(ping())

    return sessions


def _setting(app, key: str, default):
    raw = (os.getenv(key) or "").strip()
    if raw:
        return raw
    value = app.config.get(key)
    return default if value in (None, "") else value


def _path(app, key: str, default: str) -> str | None:
    value = str(_setting(app, key, default)).strip()
    if value.lower() in _OFF:
        return None
    return value if value.startswith("/") else f"/{value}"


def _timeout(app) -> float:
    raw = _setting(app, READY_TIMEOUT_KEY, DEFAULT_READY_TIMEOUT)
    try:
        value = float(raw)
    except (TypeError, ValueError):
        logger.warning(
            "%s is %r, which is not a number of seconds. Using %s.",
            READY_TIMEOUT_KEY,
            raw,
            DEFAULT_READY_TIMEOUT,
        )
        return DEFAULT_READY_TIMEOUT
    return value if value > 0 else DEFAULT_READY_TIMEOUT


def product_version() -> dict | None:
    """``{"product": ..., "version": ...}`` of the running product, or None.

    The product's ``pyproject.toml`` first, which ``product:release`` writes
    before it builds the image, then the installed package's metadata.
    """
    from importlib import metadata

    from splent_framework.utils.pyproject_reader import PyprojectReader

    product = os.getenv("SPLENT_APP") or None
    version = None
    try:
        reader = PyprojectReader.for_active_app()
        product = reader.name or product
        version = reader.version
    except (FileNotFoundError, RuntimeError):
        pass
    if not version and product:
        try:
            version = metadata.version(product)
        except (metadata.PackageNotFoundError, ValueError):
            pass
    if not product or not version:
        return None
    return {"product": product, "version": str(version)}


class _Run:
    """One run of the checks, in a thread of its own, that any number of
    probes can wait for."""

    def __init__(self, app):
        self.app = app
        self.started = time.monotonic()
        self.finished, self.failed = [], []
        self.outcome = None
        self._thread = threading.Thread(
            target=self._check, name="splent-readyz", daemon=True
        )
        self._thread.start()

    def _check(self):
        self.outcome = run_readiness_checks(self.app, self.finished, self.failed)

    @property
    def is_running(self) -> bool:
        return self._thread.is_alive()

    def wait(self, timeout: float) -> list[str]:
        """The checks that failed, those without an answer ``timeout``
        seconds after the run began included."""
        self._thread.join(max(self.started + timeout - time.monotonic(), 0))
        if self.outcome is not None:
            return self.outcome
        if self.is_running:
            logger.warning(
                "Readiness probe: the checks did not finish in %ss.", timeout
            )
        unfinished = [n for n in readiness_checks(self.app) if n not in self.finished]
        return [*self.failed, *unfinished]


class HealthMiddleware:
    """Answers the probes and ``/version`` before the request reaches Flask."""

    def __init__(
        self,
        app,
        wsgi_app,
        health_path,
        ready_path,
        timeout,
        version_path=None,
        version=None,
    ):
        self.app = app
        self.wsgi_app = wsgi_app
        self.health_path = health_path
        self.ready_path = ready_path
        self.timeout = timeout
        self.version_path = version_path if version else None
        self._version_body = json.dumps(version).encode() if version else b""
        self._run = None
        self._starting = threading.Lock()

    def __call__(self, environ, start_response):
        path = environ.get("PATH_INFO") or "/"
        if path == self.health_path:
            return self._answer(environ, start_response, True)
        if path == self.version_path:
            return self._answer(environ, start_response, True, self._version_body)
        if path == self.ready_path:
            if environ.get("REQUEST_METHOD", "GET") not in ("GET", "HEAD"):
                return self._answer(environ, start_response, None)
            return self._answer(environ, start_response, self.ready())
        return self.wsgi_app(environ, start_response)

    def ready(self) -> bool:
        with self._starting:
            mine = self._run is None or not self._run.is_running
            if mine:
                self._run = _Run(self.app)
            run = self._run
        failed = run.wait(self.timeout)
        if mine:
            tell_readiness_listeners(self.app, failed)
        return run.outcome is not None and not failed

    @staticmethod
    def _answer(environ, start_response, ok, body=None):
        method = environ.get("REQUEST_METHOD", "GET")
        headers = [("Cache-Control", "no-store")]
        if ok is None or method not in ("GET", "HEAD"):
            status, body = "405 METHOD NOT ALLOWED", b""
            headers.append(("Allow", "GET, HEAD"))
        else:
            status = "200 OK" if ok else "503 SERVICE UNAVAILABLE"
            if body is None:
                body = json.dumps({"status": "ok" if ok else "unavailable"}).encode()
            headers.append(("Content-Type", "application/json"))
        headers.append(("Content-Length", str(len(body))))
        start_response(status, headers)
        return [b""] if method == "HEAD" else [body]


class HealthManager:
    @staticmethod
    def init_app(app) -> HealthMiddleware | None:
        health_path = _path(app, HEALTH_PATH_KEY, DEFAULT_HEALTH_PATH)
        ready_path = _path(app, READY_PATH_KEY, DEFAULT_READY_PATH)
        version_path = _path(app, VERSION_PATH_KEY, DEFAULT_VERSION_PATH)
        version = product_version() if version_path else None
        if version_path and version is None:
            logger.info(
                "%s is not served: the product's version could not be read.",
                version_path,
            )
            version_path = None
        if health_path is None and ready_path is None and version_path is None:
            return None
        checks = app.extensions.setdefault(CHECKS_KEY, {})
        if "sqlalchemy" in app.extensions:
            checks.setdefault("database", _database_check)
        sessions = _session_store_check(app)
        if sessions is not None:
            checks.setdefault("sessions", sessions)
        taken = {rule.rule for rule in app.url_map.iter_rules()}
        for path, key in (
            (health_path, HEALTH_PATH_KEY),
            (ready_path, READY_PATH_KEY),
            (version_path, VERSION_PATH_KEY),
        ):
            if path is not None and path in taken:
                logger.warning(
                    "A route of the app answers %s, and the health probe now "
                    "answers it first. Move the route or set %s.",
                    path,
                    key,
                )
        middleware = HealthMiddleware(
            app,
            app.wsgi_app,
            health_path,
            ready_path,
            _timeout(app),
            version_path,
            version,
        )
        app.wsgi_app = middleware
        return middleware
