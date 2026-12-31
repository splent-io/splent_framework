"""Which instances there are: a table of the product's own database."""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    MetaData,
    String,
    Table,
    create_engine,
    delete,
    insert,
    select,
    update,
)
from sqlalchemy.exc import IntegrityError

from splent_framework.dates import utcnow

PREPARING, READY, CLOSED, FAILED = "preparing", "ready", "closed", "failed"

NAME_LENGTH = 24
_NAME = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")

_metadata = MetaData()
_table = Table(
    "splent_instance",
    _metadata,
    Column("name", String(NAME_LENGTH), primary_key=True),
    Column("title", String(120), nullable=False),
    Column("state", String(16), nullable=False),
    # True in the one the front goes to, None in the rest: being unique
    # keeps two from being it.
    Column("current", Boolean, unique=True),
    Column("created_at", DateTime, nullable=False),
    Column("closed_at", DateTime),
    # What went wrong when it was made.
    Column("problem", String(500)),
)

_catalogs: dict[str, Catalog] = {}
_lock = threading.Lock()


class InstanceError(ValueError):
    """What is wrong, in words for whoever tried."""


@dataclass(frozen=True)
class Instance:
    name: str
    title: str
    state: str
    current: bool
    created_at: datetime
    closed_at: datetime | None = None
    problem: str | None = None

    @property
    def serves(self) -> bool:
        return self.state in (READY, CLOSED)


def check_name(name: str) -> str:
    """The name is its address, its folder and the end of its database's."""
    if len(name) > NAME_LENGTH or not _NAME.fullmatch(name):
        raise InstanceError(
            f"{name!r} is not a name for an instance: lower case letters, digits "
            f"and hyphens between them, {NAME_LENGTH} at most."
        )
    return name


class Catalog:
    def __init__(self, uri: str):
        self.engine = create_engine(uri, pool_pre_ping=True, pool_size=1)
        self._made = False

    @classmethod
    def at(cls, uri: str) -> Catalog:
        with _lock:
            if uri not in _catalogs:
                _catalogs[uri] = cls(uri)
            return _catalogs[uri]

    def _begin(self):
        if not self._made:
            _metadata.create_all(self.engine, checkfirst=True)
            self._made = True
        return self.engine.begin()

    def all(self) -> list[Instance]:
        """Every one, the latest first."""
        query = select(_table).order_by(_table.c.created_at.desc(), _table.c.name)
        with self._begin() as connection:
            return [
                Instance(**{**row, "current": bool(row["current"])})
                for row in connection.execute(query).mappings()
            ]

    def get(self, name: str) -> Instance | None:
        return next((one for one in self.all() if one.name == name), None)

    def current(self) -> Instance | None:
        return next((one for one in self.all() if one.current), None)

    def add(self, name: str, title: str) -> Instance:
        title = " ".join(title.split())
        if not title or len(title) > 120:
            raise InstanceError("An instance needs a title of 120 characters at most.")
        row = {"name": check_name(name), "title": title, "state": PREPARING}
        try:
            with self._begin() as connection:
                connection.execute(insert(_table).values(created_at=utcnow(), **row))
        except IntegrityError:
            raise InstanceError(f"There is a {name} already.") from None
        return self.get(name)

    def _set(self, name: str, **values) -> None:
        with self._begin() as connection:
            change = update(_table).where(_table.c.name == name).values(**values)
            if not connection.execute(change).rowcount:
                raise InstanceError(f"There is no {name}.")

    def ready(self, name: str) -> None:
        self._set(name, state=READY, problem=None)

    def failed(self, name: str, problem: str) -> None:
        self._set(name, state=FAILED, problem=problem[-500:])

    def again(self, name: str) -> None:
        self._set(name, state=PREPARING, problem=None)

    def make_current(self, name: str) -> None:
        """The one the front goes to."""
        one = self.get(name)
        if one is None or one.state != READY:
            raise InstanceError(f"{name} is not open.")
        with self._begin() as connection:
            connection.execute(update(_table).values(current=None))
            connection.execute(
                update(_table).where(_table.c.name == name).values(current=True)
            )

    def close(self, name: str) -> None:
        """From now on it is only read."""
        one = self.get(name)
        if one is None or one.state != READY:
            raise InstanceError(f"{name} is not open.")
        if one.current:
            raise InstanceError(f"{name} is the current one: make another it first.")
        self._set(name, state=CLOSED, closed_at=utcnow())

    def reopen(self, name: str) -> None:
        one = self.get(name)
        if one is None or one.state != CLOSED:
            raise InstanceError(f"{name} is not closed.")
        self._set(name, state=READY, closed_at=None)

    def forget(self, name: str) -> None:
        """Take one that never came to be off the list. Its database, if there
        is any, stays: nothing here deletes data."""
        one = self.get(name)
        if one is None or one.state != FAILED:
            raise InstanceError(f"{name} cannot be taken off the list.")
        with self._begin() as connection:
            connection.execute(delete(_table).where(_table.c.name == name))
