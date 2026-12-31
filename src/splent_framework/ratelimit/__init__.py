"""How often a caller may do something, counted for the whole product.

A login form counts failed passwords, an API counts calls without a token,
a contact form counts messages: each is a budget of events per key (an
address, an account) and window, and a caller past it is told to wait.
This is that budget, once, for every feature.

``SharedThrottle(namespace, max_attempts, window_seconds)``:

- ``retry_after(key)``: 0 while the key is under budget, otherwise the
  seconds until it is again.
- ``take(key)``: count one event when the key is under budget and answer 0,
  or answer the seconds to wait and count nothing. For what is counted
  every time: calls that arrive together do not all see the same free slot.
- ``record(key)``: one event (``record_failure`` is the same, the name a
  login reads best with), for what is only counted once it went wrong.
- ``clear(key)``: forget the key's events (a login that succeeded).
- ``state(key)``: how many events count now and when the oldest leaves,
  for the ``RateLimit`` headers.

ONE COUNT FOR THE WHOLE PRODUCT. Behind gunicorn every worker is a process,
and a count kept in each would spread a guesser's attempts over as many
budgets. The events live in a table every worker shares, one row each,
inserted and never updated, so two workers counting at once lose nothing.
The framework owns no tables: the feature that owns the table says so
(``use_table``; auth does, with ``auth_throttle_failure``), and a product
without it counts in each process, which is what a product with one worker
needs anyway. A database error (the table not migrated yet) makes the count
fall back to the process, with one warning, and it goes back to the table
as soon as it answers.

NOTHING THE CALLER SENT IS STORED. A bucket is an HMAC-SHA256 of the
namespace and the key, with the key of the purpose ``ratelimit``
(``splent_framework.keys``): a dump of the table says nothing about who
did what.

NO CRON. Every row carries the moment it leaves its window, and every write
removes a bounded batch of the expired ones, read first and deleted by
primary key, so two workers cleaning at once never deadlock on gap locks.

The address is ``client_ip()``, ``request.remote_addr``: behind a reverse
proxy that is the proxy unless the product sets SPLENT_TRUSTED_PROXIES,
which makes the framework install ProxyFix. Nothing here reads
X-Forwarded-For, which any caller can write.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import math
import threading
import time
from collections import OrderedDict
from functools import wraps

import sqlalchemy as sa
from flask import current_app, has_app_context, has_request_context, request
from sqlalchemy.exc import SQLAlchemyError
from werkzeug.exceptions import TooManyRequests

logger = logging.getLogger(__name__)

#: The purpose whose key the buckets are signed with (splent_framework.keys).
PURPOSE = "ratelimit"
#: Where use_table leaves the table in app.extensions.
EXTENSION = "splent_ratelimit_table"

#: Hard ceiling on how many buckets the per process count keeps: the only
#: thing a caller without an account can make this process allocate.
DEFAULT_MAX_KEYS = 10_000
#: Most expired rows one write removes, so the request after a flood does
#: not pay for all of it.
PURGE_BATCH = 200

_KEY_LENGTH = 32
_MISSING_TABLE_CODES = (1146,)
_MISSING_TABLE_TEXT = ("no such table", "doesn't exist", "does not exist")

_fallback_warned = False
_fallback_lock = threading.Lock()


def client_ip() -> str:
    """The address a budget counts against: the peer as ProxyFix left it."""
    if not has_request_context():
        return "unknown"
    return request.remote_addr or "unknown"


def _of_here(key: str) -> str:
    """The memory of the process is of every instance it serves."""
    from splent_framework.instances.settings import scoped

    return scoped(key)


def bucket_key(*parts) -> str:
    """A fixed length key from what the caller sent, never the text itself,
    so what a caller can make this module hold does not depend on it. The
    parts are joined so that (a, bc) and (ab, c) differ."""
    joined = "\x00".join(str(part or "") for part in parts)
    return hashlib.sha256(joined.encode("utf-8", "replace")).hexdigest()[:_KEY_LENGTH]


def use_table(app, table) -> None:
    """Count in ``table`` (a SQLAlchemy Table with ``id``, ``bucket`` and
    ``expires_at``), shared by every worker. Called by the feature that owns
    it, in its init_feature."""
    app.extensions[EXTENSION] = table


def _detail(error: Exception) -> str:
    return (str(getattr(error, "orig", None) or error).splitlines() or [""])[0][:200]


def is_missing_table(error: Exception) -> bool:
    """Whether a database error says the table is not there."""
    original = getattr(error, "orig", None) or error
    args = getattr(original, "args", ()) or ()
    if args and args[0] in _MISSING_TABLE_CODES:
        return True
    text = str(original).lower()
    return any(phrase in text for phrase in _MISSING_TABLE_TEXT)


def _warn_fallback(error: Exception, table: str = "rate limit") -> None:
    global _fallback_warned
    with _fallback_lock:
        if _fallback_warned:
            return
        _fallback_warned = True
    if is_missing_table(error):
        logger.warning(
            "The rate limit cannot find the %s table (%s), so each worker "
            "counts on its own until it exists. Run splent db:upgrade.",
            table,
            _detail(error),
        )
    else:
        logger.warning(
            "The rate limit could not reach the %s table (%s), so this worker "
            "counts on its own until the database answers again.",
            table,
            _detail(error),
        )


def _database_answered(table: str = "rate limit") -> None:
    global _fallback_warned
    if not _fallback_warned:
        return
    with _fallback_lock:
        _fallback_warned = False
    logger.info("The rate limit counts in the %s table again.", table)


# ── The count of one process ────────────────────────────────────────────


class SlidingWindowThrottle:
    """The events of a window, kept in this process.

    An ``OrderedDict`` used as an LRU: every touch moves a key to the end,
    so the coldest bucket goes first when the ceiling is reached. Expired
    buckets are swept on every write.
    """

    def __init__(
        self,
        max_attempts: int = 5,
        window_seconds: int = 300,
        max_keys: int = DEFAULT_MAX_KEYS,
    ):
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self.max_keys = max_keys
        self._events: OrderedDict[str, list[float]] = OrderedDict()
        self._lock = threading.Lock()

    def _recent(self, key: str, now: float) -> list[float]:
        cutoff = now - self.window_seconds
        recent = [at for at in self._events.get(key, []) if at > cutoff]
        if recent:
            self._events[key] = recent
            self._events.move_to_end(key)
        else:
            self._events.pop(key, None)
        return recent

    def _sweep(self, now: float) -> None:
        cutoff = now - self.window_seconds
        dead = [
            key
            for key, stamps in self._events.items()
            if not stamps or stamps[-1] <= cutoff
        ]
        for key in dead:
            del self._events[key]

    def retry_after(self, key: str, now: float | None = None) -> int:
        """Seconds the caller must wait, or 0 when the call is allowed."""
        now = time.monotonic() if now is None else now
        with self._lock:
            recent = self._recent(key, now)
            if len(recent) < self.max_attempts:
                return 0
            # A slot frees when enough events have left the window to bring
            # the count under budget; rounded up, never past the window.
            return self._wait(recent, now)

    def _wait(self, recent: list[float], now: float) -> int:
        freeing = recent[len(recent) - self.max_attempts]
        return max(1, math.ceil(self.window_seconds - (now - freeing)))

    def take(self, key: str, now: float | None = None) -> int:
        """Count one event and answer 0, or the seconds to wait."""
        now = time.monotonic() if now is None else now
        with self._lock:
            recent = self._recent(key, now)
            if len(recent) >= self.max_attempts:
                return self._wait(recent, now)
            self._add(key, now)
            return 0

    def state(self, key: str, now: float | None = None) -> tuple[int, int]:
        """(events that count, seconds until the oldest of them leaves)."""
        now = time.monotonic() if now is None else now
        with self._lock:
            recent = self._recent(key, now)
        if not recent:
            return 0, 0
        return len(recent), max(1, math.ceil(self.window_seconds - (now - recent[0])))

    def record(self, key: str, now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        with self._lock:
            self._add(key, now)

    def _add(self, key: str, now: float) -> None:
        self._sweep(now)
        recent = self._recent(key, now)
        recent.append(now)
        self._events[key] = recent
        self._events.move_to_end(key)
        while len(self._events) > self.max_keys:
            self._events.popitem(last=False)

    record_failure = record

    def clear(self, key: str) -> None:
        with self._lock:
            self._events.pop(key, None)

    def reset(self) -> None:
        """Forget every count. For tests."""
        with self._lock:
            self._events.clear()

    def size(self) -> int:
        with self._lock:
            return len(self._events)


# ── The count every worker shares ───────────────────────────────────────


class DatabaseThrottleStore:
    """Events as rows of ``table``, one row each.

    Every method opens its own short transaction on ``engine`` and commits
    it before returning, so the request's ORM session is never touched.
    """

    def __init__(self, engine, secret, table):
        self.engine = engine
        self._secret = (
            secret if isinstance(secret, bytes) else str(secret or "").encode()
        )
        self.table = table

    def digest(self, namespace: str, key: str) -> str:
        message = f"{namespace}\x00{key}".encode("utf-8", "replace")
        return hmac.new(self._secret, message, hashlib.sha256).hexdigest()

    def live_expiries(
        self, bucket: str, now: float, limit: int, before: int | None = None
    ) -> list[int]:
        """When the newest ``limit`` live events of a bucket expire, newest
        first: one indexed range read of at most ``limit`` rows. With
        ``before``, only of the events counted before that one."""
        table = self.table
        query = (
            sa.select(table.c.expires_at)
            .where(table.c.bucket == bucket, table.c.expires_at > math.floor(now))
            .order_by(table.c.expires_at.desc())
            .limit(limit)
        )
        if before is not None:
            query = query.where(table.c.id < before)
        with self.engine.connect() as connection:
            return [row[0] for row in connection.execute(query)]

    def add(self, bucket: str, expires_at: int, now: float) -> int:
        """Keep one event, and answer its id."""
        with self.engine.begin() as connection:
            result = connection.execute(
                self.table.insert().values(bucket=bucket, expires_at=expires_at)
            )
            event = result.inserted_primary_key[0]
        self.purge_expired(now)
        return event

    def remove(self, event: int) -> None:
        with self.engine.begin() as connection:
            connection.execute(self.table.delete().where(self.table.c.id == event))

    def _delete_batches(self, condition) -> int:
        table, removed = self.table, 0
        while True:
            with self.engine.begin() as connection:
                ids = (
                    connection.execute(
                        sa.select(table.c.id).where(condition).limit(PURGE_BATCH)
                    )
                    .scalars()
                    .all()
                )
                if ids:
                    connection.execute(table.delete().where(table.c.id.in_(ids)))
            removed += len(ids)
            if len(ids) < PURGE_BATCH:
                return removed

    def clear(self, bucket: str) -> None:
        self._delete_batches(self.table.c.bucket == bucket)

    def purge_expired(self, now: float) -> int:
        """Remove up to PURGE_BATCH rows past their window, read first and
        deleted by primary key: a range DELETE takes gap locks, and two
        workers each holding one is how InnoDB deadlocks."""
        table = self.table
        try:
            with self.engine.begin() as connection:
                ids = (
                    connection.execute(
                        sa.select(table.c.id)
                        .where(table.c.expires_at <= math.floor(now))
                        .limit(PURGE_BATCH)
                    )
                    .scalars()
                    .all()
                )
                if ids:
                    connection.execute(table.delete().where(table.c.id.in_(ids)))
        except SQLAlchemyError as error:
            # The expired rows count for nothing and the next write retries.
            logger.debug("Expired rate limit rows were not removed: %s", error)
            return 0
        return len(ids)


class SharedThrottle:
    """A budget of events per key and window, shared by every worker.

    ``namespace`` keeps budgets with the same keys apart (the login form and
    the token endpoint both count against an address). ``store`` is for
    tests; in a product it is the table use_table named. A budget of 0
    turns the throttle off.
    """

    def __init__(
        self,
        namespace: str,
        max_attempts: int = 5,
        window_seconds: int = 300,
        max_keys: int = DEFAULT_MAX_KEYS,
        store: DatabaseThrottleStore | None = None,
    ):
        self.namespace = namespace
        self._store = store
        self._memory = SlidingWindowThrottle(max_attempts, window_seconds, max_keys)

    # The budget lives on the per process count, so a change applies to
    # both ways of counting at once.

    @property
    def max_attempts(self) -> int:
        return self._memory.max_attempts

    @max_attempts.setter
    def max_attempts(self, value: int) -> None:
        self._memory.max_attempts = int(value)

    @property
    def window_seconds(self) -> int:
        return self._memory.window_seconds

    @window_seconds.setter
    def window_seconds(self, value: int) -> None:
        self._memory.window_seconds = int(value)

    @property
    def max_keys(self) -> int:
        return self._memory.max_keys

    @max_keys.setter
    def max_keys(self, value: int) -> None:
        self._memory.max_keys = int(value)

    def _database(self) -> DatabaseThrottleStore | None:
        if self._store is not None:
            return self._store
        if not has_app_context():
            return None
        table = current_app.extensions.get(EXTENSION)
        if table is None:
            return None
        from splent_framework.db import db
        from splent_framework.keys import purpose_key

        try:
            engine = db.engine
        except Exception as error:  # an app with no database configured
            _warn_fallback(error, table.name)
            return None
        return DatabaseThrottleStore(engine, purpose_key(PURPOSE), table)

    def _expiries(self, store, key: str, now: float, limit: int) -> list[int] | None:
        try:
            expiries = store.live_expiries(
                store.digest(self.namespace, key), now, limit
            )
        except SQLAlchemyError as error:
            _warn_fallback(error, store.table.name)
            return None
        _database_answered(store.table.name)
        return expiries

    def retry_after(self, key: str, now: float | None = None) -> int:
        """Seconds the caller must wait, or 0 when the call is allowed."""
        if self.max_attempts <= 0:
            return 0
        now = time.time() if now is None else now
        store = self._database()
        if store is not None:
            expiries = self._expiries(store, key, now, self.max_attempts)
            if expiries is not None:
                if len(expiries) < self.max_attempts:
                    return 0
                return self._wait(expiries, now)
        return self._memory.retry_after(_of_here(key), now)

    def _wait(self, expiries: list[int], now: float) -> int:
        # The newest max_attempts events, newest first: when the last of them
        # expires the bucket is under budget again. Held to the window in
        # case another worker's clock runs ahead.
        return max(1, min(math.ceil(expiries[-1] - now), self.window_seconds))

    def take(self, key: str, now: float | None = None) -> int:
        """Count one event and answer 0, or, past the budget, the seconds to
        wait, counting nothing.

        Calls that arrive together all see the same free slot, so each
        counts itself first and stays only if the budget had room for it
        after the ones counted before.
        """
        if self.max_attempts <= 0:
            return 0
        now = time.time() if now is None else now
        wait = self.retry_after(key, now)
        if wait:
            return wait
        store = self._database()
        if store is not None:
            bucket = store.digest(self.namespace, key)
            try:
                event = store.add(bucket, math.floor(now + self.window_seconds), now)
                ahead = store.live_expiries(
                    bucket, now, self.max_attempts, before=event
                )
                if len(ahead) >= self.max_attempts:
                    store.remove(event)
                    wait = self._wait(ahead, now)
            except SQLAlchemyError as error:
                _warn_fallback(error, store.table.name)
            else:
                _database_answered(store.table.name)
                return wait
        return self._memory.take(_of_here(key), now)

    def state(self, key: str, now: float | None = None) -> tuple[int, int]:
        """(events that count, at most max_attempts; seconds until the
        oldest of them leaves the window)."""
        if self.max_attempts <= 0:
            return 0, 0
        now = time.time() if now is None else now
        store = self._database()
        if store is not None:
            expiries = self._expiries(store, key, now, self.max_attempts)
            if expiries is not None:
                if not expiries:
                    return 0, 0
                return len(expiries), max(
                    1, min(math.ceil(expiries[-1] - now), self.window_seconds)
                )
        return self._memory.state(_of_here(key), now)

    def record(self, key: str, now: float | None = None) -> None:
        if self.max_attempts <= 0:
            return
        now = time.time() if now is None else now
        store = self._database()
        if store is not None:
            # In whole seconds, rounded down, so an event counts for at most
            # the window.
            try:
                store.add(
                    store.digest(self.namespace, key),
                    math.floor(now + self.window_seconds),
                    now,
                )
            except SQLAlchemyError as error:
                _warn_fallback(error, store.table.name)
            else:
                _database_answered(store.table.name)
                return
        self._memory.record(_of_here(key), now)

    record_failure = record

    def clear(self, key: str) -> None:
        store = self._database()
        if store is not None:
            try:
                store.clear(store.digest(self.namespace, key))
            except SQLAlchemyError as error:
                if is_missing_table(error):
                    _warn_fallback(error, store.table.name)
                else:
                    logger.warning(
                        "A rate limit bucket was not cleared (%s). Its events "
                        "expire with their window.",
                        _detail(error),
                    )
            else:
                _database_answered(store.table.name)
        self._memory.clear(_of_here(key))

    def reset(self) -> None:
        """Forget what this process counted on its own. For tests."""
        self._memory.reset()

    def size(self) -> int:
        return self._memory.size()


# ── Answers ─────────────────────────────────────────────────────────────


def ratelimit_headers(
    throttle: SharedThrottle, key: str, policy: str | None = None
) -> dict:
    """The ``RateLimit-Policy`` and ``RateLimit`` headers of ``key``
    (draft-ietf-httpapi-ratelimit-headers): the budget, what is left of it
    and when the oldest event that counts leaves the window."""
    if throttle.max_attempts <= 0:
        return {}
    name = policy or throttle.namespace
    used, reset = throttle.state(key)
    left = max(0, throttle.max_attempts - used)
    return {
        "RateLimit-Policy": f'"{name}";q={throttle.max_attempts};w={throttle.window_seconds}',
        "RateLimit": f'"{name}";r={left};t={reset}',
    }


def too_many_requests(retry_after: int, detail: str = ""):
    """The 429 of a caller past its budget, with Retry-After, for the caller
    to raise: under an API it answers problem+json (splent_framework.api),
    elsewhere the app's page for it."""
    error = TooManyRequests(description=detail or None, retry_after=int(retry_after))
    return error


def rate_limited(
    throttle: SharedThrottle, key=client_ip, answer=None, headers: bool = False
):
    """Count every call of the view against ``throttle`` per ``key()`` (the
    caller's address by default), and refuse one past the budget: with
    ``answer(retry_after)`` when given, else a 429 with Retry-After. With
    ``headers`` the answers carry the RateLimit headers.

        contact_throttle = SharedThrottle("contact.send", 5, 3600)

        @bp.route("/contact", methods=["POST"])
        @rate_limited(contact_throttle)
        def send():
            ...
    """

    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            who = key()
            wait = throttle.take(who)
            if wait:
                if answer is not None:
                    return answer(wait)
                raise too_many_requests(wait)
            response = current_app.make_response(view(*args, **kwargs))
            if headers:
                response.headers.update(ratelimit_headers(throttle, who))
            return response

        return wrapped

    return decorator
