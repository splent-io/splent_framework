"""Each request, to the app of its instance."""

from __future__ import annotations

import contextlib
import importlib
import logging
import threading
import time
from urllib.parse import quote

from werkzeug.wrappers import Response

from splent_framework.instances.catalog import Instance
from splent_framework.instances.settings import building, catalog

logger = logging.getLogger(__name__)

#: How long what the list says is good for, in seconds.
FRESH = 2
#: How long an app waits to be built for the requests that are being answered.
PATIENCE = 20


class _Turns:
    """Building an app fills again what the apps of the process share (what
    each feature registered), so nobody is answered meanwhile."""

    def __init__(self):
        self._free = threading.Condition()
        self._answering = 0
        self._building = False

    @contextlib.contextmanager
    def answering(self):
        with self._free:
            self._free.wait_for(lambda: not self._building)
            self._answering += 1
        try:
            yield
        finally:
            with self._free:
                self._answering -= 1
                self._free.notify_all()

    @contextlib.contextmanager
    def building(self):
        with self._free:
            self._free.wait_for(lambda: not self._building)
            self._building = True
            if not self._free.wait_for(lambda: not self._answering, PATIENCE):
                logger.warning("[instances] building one while others are answered")
        try:
            yield
        finally:
            with self._free:
                self._building = False
                self._free.notify_all()


class Front:
    def __init__(self, app, config_name: str | None, create=None):
        self.app, self.own, self.config_name = app, app.wsgi_app, config_name
        self.create = create or self._create_product
        self.apps: dict[str, object] = {}
        self.turns = _Turns()
        self._list: tuple[float, list[Instance]] = (0.0, [])

    def _create_product(self):
        product = importlib.import_module(self.app.import_name)
        return product.create_app(self.config_name)

    def instances(self, now: bool = False) -> list[Instance]:
        at, found = self._list
        if now or time.monotonic() - at > FRESH:
            found = catalog(self.app).all()
            self._list = time.monotonic(), found
        return found

    def app_of(self, name: str):
        if name not in self.apps:
            with self.turns.building():
                if name not in self.apps:
                    with building(name):
                        self.apps[name] = self.create()
        return self.apps[name]

    def __call__(self, environ, start_response):
        path = environ.get("PATH_INFO") or "/"
        name, _, rest = path.lstrip("/").partition("/")
        known = {one.name: one for one in self.instances()}
        one = known.get(name)
        if one is None or not one.serves:
            # It may be ready, or another the current one, since a moment ago.
            known = {one.name: one for one in self.instances(now=True)}
            one = known.get(name)
        if one is not None and one.serves:
            app = self.app_of(name)
            environ["SCRIPT_NAME"] = f"{environ.get('SCRIPT_NAME', '')}/{name}"
            environ["PATH_INFO"] = f"/{rest}"
            with self.turns.answering():
                return app.wsgi_app(environ, start_response)
        if one is not None:
            return _say(503, "It is being prepared.")(environ, start_response)
        return self._without_name(path, known, environ, start_response)

    def _without_name(self, path, known, environ, start_response):
        """What names no instance is of the current one: a link from before
        there were any, or somebody who typed the address of the site."""
        current = next((one for one in known.values() if one.current), None)
        if current is None:
            return _say(503, "There is nothing here yet.")(environ, start_response)
        if environ["REQUEST_METHOD"] not in ("GET", "HEAD"):
            return _say(404, "Not found.")(environ, start_response)
        where = f"{environ.get('SCRIPT_NAME', '')}/{current.name}{quote(path)}"
        if environ.get("QUERY_STRING"):
            where += "?" + environ["QUERY_STRING"]
        go = Response(status=302, headers={"Location": where})
        go.headers["Cache-Control"] = "no-store"
        return go(environ, start_response)


def _say(status: int, what: str) -> Response:
    return Response(what, status, {"Cache-Control": "no-store"}, "text/plain")


def init_front(app, config_name: str | None = None) -> None:
    """Under the health probes, which the front answers for them all."""
    from splent_framework.instances.settings import EXTENSION, VARIABLE

    if EXTENSION not in app.extensions or app.config.get(VARIABLE):
        return
    front = Front(app, config_name)
    app.extensions[EXTENSION]["front"] = front
    app.wsgi_app = front
