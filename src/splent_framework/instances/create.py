"""Making one: its database, its tables and what it starts with."""

from __future__ import annotations

import importlib
import json
import logging
import os
import re
import subprocess
import sys
from collections.abc import Callable

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from splent_framework.instances.catalog import Instance, InstanceError
from splent_framework.instances.settings import (
    VARIABLE,
    building,
    catalog,
    database_of,
    instances_on,
)

logger = logging.getLogger(__name__)

_setups: dict[str, Callable] = {}


def on_instance_created(key: str, setup: Callable) -> None:
    """``setup(instance, given)`` runs once in the app of each new instance,
    with its tables made. ``given`` is what ``create_instance`` was told."""
    _setups[key] = setup


def create_instance(app, name: str, title: str, given: dict | None = None) -> Instance:
    """Put it on the list and prepare it in a process of its own, which takes
    longer than a request should."""
    one = catalog(app).add(name, title)
    start_preparing(name, given)
    return one


def start_preparing(name: str, given: dict | None = None) -> None:
    env = {key: value for key, value in os.environ.items() if key != VARIABLE}
    process = subprocess.Popen(
        [sys.executable, "-m", "splent_framework.instances", "prepare", name],
        stdin=subprocess.PIPE,
        start_new_session=True,
        env=env,
        text=True,
    )
    # Not in the arguments, where every process of the machine would read it.
    process.stdin.write(json.dumps(given or {}))
    process.stdin.close()


def front_app():
    name = os.getenv("SPLENT_APP")
    if not name:
        raise InstanceError("SPLENT_APP does not say which product this is.")
    os.environ.pop(VARIABLE, None)
    return importlib.import_module(name).create_app()


def prepare(app, name: str, given: dict) -> None:
    known = catalog(app)
    try:
        one = known.get(name)
        make_database(app, name)
        upgrade(name)
        with building(name):
            theirs = importlib.import_module(app.import_name).create_app()
        with theirs.app_context():
            for setup in _setups.values():
                setup(one, given)
        known.ready(name)
        if known.current() is None:
            known.make_current(name)
    except Exception as error:
        logger.exception("[instances] %s could not be prepared", name)
        known.failed(name, str(error))
        raise


def make_database(app, name: str) -> None:
    """Empty. One that has something already is not taken: it may be the data
    of somebody."""
    from splent_framework.instances.settings import EXTENSION

    base = app.extensions[EXTENSION]["uri"]
    url = make_url(database_of(base, name))
    if url.get_backend_name() == "sqlite":
        return
    if not re.fullmatch(r"\w{1,64}", url.database):
        raise InstanceError(f"{url.database} cannot be the name of a database.")
    engine = create_engine(base)
    try:
        with engine.connect() as connection:
            connection.execute(
                text(
                    f"CREATE DATABASE IF NOT EXISTS `{url.database}` "
                    "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
                )
            )
            tables = connection.execute(
                text(
                    "SELECT COUNT(*) FROM information_schema.tables "
                    "WHERE table_schema = :name AND table_name = 'user'"
                ),
                {"name": url.database},
            ).scalar()
            if tables:
                users = connection.execute(
                    text(f"SELECT COUNT(*) FROM `{url.database}`.`user`")
                ).scalar()
                if users:
                    raise InstanceError(
                        f"The database {url.database} has accounts already."
                    )
    finally:
        engine.dispose()


def command_in(name: str, *command: str):
    """A command of the CLI, in one instance: a process of its own."""
    from splent_framework.schedule.runner import splent_command

    return subprocess.run(
        [*splent_command(), *command],
        env={**os.environ, VARIABLE: name},
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )


def upgrade(name: str) -> None:
    done = command_in(name, "db:upgrade")
    if done.returncode:
        raise InstanceError(f"Its tables could not be made: {done.stdout[-400:]}")


def in_each(app, *command: str) -> dict[str, str]:
    """The command in every instance that people use, from the front, one
    after another: what each one that failed said. Nothing without them."""
    if not instances_on(app) or app.config.get(VARIABLE):
        return {}
    said = {}
    for one in catalog(app).all():
        if one.serves:
            done = command_in(one.name, *command)
            if done.returncode:
                said[one.name] = done.stdout
    return said
