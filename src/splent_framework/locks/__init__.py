"""One at a time, across every worker of the product.

A booking looks for a free slot and then writes itself into it. A quota
counts and then writes the row that makes the next count larger. Two requests
that arrive together both look before either writes, both see room, and both
write. ``lock`` closes that gap: whoever takes a name first goes through, and
the rest wait for it to finish and look again.

    from splent_framework.locks import lock

    @lock("reservations")
    def book(self, user, start, end):
        ...                      # look, decide, write, commit

    with lock("reservations"):   # the same, for part of a function
        ...

The name says what must not happen twice at once. Everything that takes the
same name waits in the same queue, so the function that books and the one that
moves a booking share it. ``wait`` is how many seconds one waits for its turn
before giving up with ``LockBusy``, which a screen that does not catch it
answers as a 503 that says to try again.

COMMIT INSIDE. The next one in the queue sees what is committed when the lock
is left, and nothing else.

TAKE IT FIRST. Taking the lock commits the session, so that what is read
inside is what the previous holder left and not the snapshot of a transaction
that began before. Changes pending from before are saved by that commit.

KEEP IT SHORT. What takes long and can be done outside (a call to another
service, an email) goes outside. The same name cannot be taken again inside:
it would wait for itself.

The lock is one of the database server's (``GET_LOCK``), on a connection of
its own, because a commit gives the session's connection back. If the worker
dies, its connection does too and the lock is free. A database without such
locks (SQLite) is serialised within the process, with one warning: with
several workers it is not enough.
"""

from __future__ import annotations

import contextlib
import hashlib
import logging
import threading
from collections import defaultdict

from sqlalchemy import text
from werkzeug.exceptions import ServiceUnavailable

from splent_framework.db import db

logger = logging.getLogger(__name__)

DEFAULT_WAIT_SECONDS = 10

#: The server takes no longer name.
MAX_NAME = 64

_process_locks: dict[str, threading.Lock] = defaultdict(threading.Lock)
_warned: set[str] = set()


class LockBusy(ServiceUnavailable):
    """Its turn did not come in time. Nothing inside the lock has run."""

    def __init__(self, name: str, wait: float):
        self.lock_name = name
        super().__init__(
            description="The server is busy with this. Try again in a moment.",
            retry_after=max(int(wait), 1),
        )


def _full_name(name: str, bind) -> str:
    """``name`` for this database only: two products on one server do not
    wait for each other. A long one is cut and told apart by its hash."""
    full = f"{bind.url.database or ''}:{name}"
    if len(full) <= MAX_NAME:
        return full
    digest = hashlib.sha256(full.encode()).hexdigest()[:16]
    return f"{full[: MAX_NAME - 17]}:{digest}"


@contextlib.contextmanager
def lock(name: str, wait: float = DEFAULT_WAIT_SECONDS):
    """Hold ``name`` while the block, or the decorated function, runs."""
    bind = db.session.get_bind()
    # Ends the open transaction (its snapshot is from before) and gives its
    # connection back, so that waiting takes up one connection and not two.
    db.session.commit()
    full = _full_name(name, bind)
    if bind.dialect.name in ("mysql", "mariadb"):
        held = _server_lock(full, name, wait, bind)
    else:
        held = _process_lock(full, name, wait, bind.dialect.name)
    with held:
        yield


@contextlib.contextmanager
def _server_lock(full: str, name: str, wait: float, bind):
    with bind.connect() as connection:
        taken = connection.execute(
            text("SELECT GET_LOCK(:name, :wait)"), {"name": full, "wait": wait}
        ).scalar()
        if not taken:
            raise LockBusy(name, wait)
        try:
            yield
        finally:
            _release(connection, full)


def _release(connection, full: str) -> None:
    """Free the lock. If the server cannot be told, the connection is thrown
    away: back in the pool it would keep the lock."""
    try:
        connection.execute(text("SELECT RELEASE_LOCK(:name)"), {"name": full})
    except Exception:
        logger.exception("The lock %s could not be released", full)
        connection.invalidate()


@contextlib.contextmanager
def _process_lock(full: str, name: str, wait: float, dialect: str):
    if dialect not in _warned:
        _warned.add(dialect)
        logger.warning(
            "'%s' has no locks of its own: they hold within one process only.",
            dialect,
        )
    held = _process_locks[full]
    if not held.acquire(timeout=wait):
        raise LockBusy(name, wait)
    try:
        yield
    finally:
        held.release()
