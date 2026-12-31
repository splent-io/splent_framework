"""What an app of an instance keeps apart, all of it from its name."""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import os
from contextvars import ContextVar

from flask import abort, current_app, g, has_app_context, request
from sqlalchemy.engine import make_url

from splent_framework.instances.catalog import CLOSED, Catalog, check_name

SWITCH = "SPLENT_INSTANCES"
VARIABLE = "SPLENT_INSTANCE"
EXTENSION = "splent_instances"
#: The blueprints that write in one that is closed, for whoever comes to read.
OPEN_WHEN_CLOSED = "SPLENT_INSTANCES_OPEN_WHEN_CLOSED"

_building: ContextVar[str | None] = ContextVar("splent_instance", default=None)


@contextlib.contextmanager
def building(name: str):
    """The apps built inside are of the instance ``name``."""
    token = _building.set(check_name(name))
    try:
        yield
    finally:
        _building.reset(token)


def _on(value) -> bool:
    return str(value or "").strip().lower() in ("1", "true", "yes", "on")


def instances_on(app=None) -> bool:
    app = app or (current_app if has_app_context() else None)
    if app is not None and app.config.get(SWITCH) is not None:
        return _on(app.config[SWITCH])
    return _on(os.getenv(SWITCH))


def current_instance() -> str | None:
    """The name of the instance of this app. None without them, and in the front."""
    return current_app.config.get(VARIABLE) if has_app_context() else None


def instance_here():
    """The instance this request is of, for a page to say which: its
    ``title``, and ``state``. None without them."""
    name = current_instance()
    if not name:
        return None
    if "splent_instance" not in g:
        g.splent_instance = catalog().get(name)
    return g.splent_instance


def catalog(app=None) -> Catalog:
    app = app or current_app
    return Catalog.at(app.extensions[EXTENSION]["uri"])


def scoped(name: str) -> str:
    """``name``, of this instance, for what every app of the process shares."""
    instance = current_instance()
    return f"{instance}/{name}" if instance else name


def database_of(uri: str, name: str) -> str:
    url = make_url(uri)
    end = "_" + name.replace("-", "_")
    return url.set(database=f"{url.database}{end}").render_as_string(False)


def move_data(app) -> None:
    """Right after the config: its database, its files and its keys."""
    app.jinja_env.globals["instance_here"] = instance_here
    name = _building.get() or (os.getenv(VARIABLE) or "").strip() or None
    app.config[VARIABLE] = None
    if not instances_on(app):
        if name:
            raise RuntimeError(f"{VARIABLE} is {name}, and {SWITCH} is off.")
        return
    config = app.config
    uri = config["SQLALCHEMY_DATABASE_URI"]
    app.extensions[EXTENSION] = {"uri": uri}
    if name is None:
        return
    config[VARIABLE] = check_name(name)
    config["SQLALCHEMY_DATABASE_URI"] = database_of(uri, name)
    from splent_framework.storage import storage_root

    config["SPLENT_STORAGE_DIR"] = os.path.join(storage_root(app), "instances", name)
    app.instance_path = os.path.join(app.instance_path, "instances", name)
    protected = config.get("PROTECTED_UPLOADS_DIR") or os.getenv(
        "PROTECTED_UPLOADS_DIR"
    )
    if protected:
        config["PROTECTED_UPLOADS_DIR"] = os.path.join(protected, "instances", name)
    key = config.get("SECRET_KEY")
    if key:
        key = key.encode() if isinstance(key, str) else key
        config["SECRET_KEY"] = hmac.new(
            key, f"splent instance {name}".encode(), hashlib.sha256
        ).hexdigest()
    app.before_request(lambda: _only_read(app, name))


def move_sessions(app) -> None:
    """Before the sessions start, once the feature that keeps them has spoken:
    a cookie goes only to the address of its instance."""
    name = app.config.get(VARIABLE)
    if not name:
        return
    config = app.config
    config["APPLICATION_ROOT"] = f"/{name}"
    end = "_" + name.replace("-", "_")
    for cookie, default in (("SESSION", "session"), ("REMEMBER", "remember_token")):
        config[f"{cookie}_COOKIE_PATH"] = f"/{name}"
        config[f"{cookie}_COOKIE_NAME"] = (
            config.get(f"{cookie}_COOKIE_NAME") or default
        ) + end
    prefix = config.get("SESSION_KEY_PREFIX") or "session:"
    config["SESSION_KEY_PREFIX"] = f"{prefix}{name}:"
    if config.get("SESSION_FILE_DIR"):
        config["SESSION_FILE_DIR"] = os.path.join(config["SESSION_FILE_DIR"], name)


def _only_read(app, name: str) -> None:
    """One that is closed is read, by whoever could: they still sign in."""
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return
    open_ones = app.config.get(OPEN_WHEN_CLOSED) or ("auth", "two_factor", "reset")
    if isinstance(open_ones, str):
        open_ones = [one.strip() for one in open_ones.split(",")]
    if request.blueprint in open_ones:
        return
    one = catalog(app).get(name)
    if one is not None and one.state == CLOSED:
        from splent_framework.managers.error_handler_manager import _translate

        said = _translate("%(title)s is closed. It can only be read.")
        abort(403, description=said % {"title": one.title})
