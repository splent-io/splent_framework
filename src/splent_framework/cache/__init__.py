"""A cache for what is costly to make and cheap to keep.

citation kept its QR images and statistics its dashboard in Redis, each
with its own copy of the same client code; zenodo and elasticsearch kept
dictionaries with an expiry. A feature asks here::

    cache = feature_cache(__name__)          # keys under "citation:"
    image = cache.get(key)
    if image is None:
        image = draw()
        cache.set(key, image, ttl=86400)

- **Where.** The product's Redis cache (REDIS_CACHE_URL, which the redis
  feature sets) when it has one, shared by every worker; otherwise a bounded
  dictionary in each process, which is what a product with one worker
  needs. In the tests (TESTING) always the dictionary, so nothing leaks from
  one test to the next through Redis.
- **Never an error.** A cache that cannot be read is a miss and one that
  cannot be written is skipped, logged once: what is cached can always be
  made again.
- **Values.** bytes or text with get/set; anything JSON can hold with
  get_json/set_json.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections import OrderedDict

from flask import current_app, has_app_context

logger = logging.getLogger(__name__)

#: How many entries the dictionary of each process keeps, the coldest first
#: out.
MEMORY_ENTRIES = 1000

_clients: dict = {}
_warned: set = set()
_lock = threading.Lock()


class _Memory:
    def __init__(self, entries: int = MEMORY_ENTRIES):
        self.entries = entries
        self._items: OrderedDict[str, tuple[float | None, bytes]] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: str) -> bytes | None:
        with self._lock:
            item = self._items.get(key)
            if item is None:
                return None
            expires, value = item
            if expires is not None and expires <= time.monotonic():
                del self._items[key]
                return None
            self._items.move_to_end(key)
            return value

    def set(self, key: str, value: bytes, ttl: int | None) -> None:
        expires = time.monotonic() + ttl if ttl else None
        with self._lock:
            self._items[key] = (expires, value)
            self._items.move_to_end(key)
            while len(self._items) > self.entries:
                self._items.popitem(last=False)

    def delete(self, key: str) -> None:
        with self._lock:
            self._items.pop(key, None)

    def clear(self) -> None:
        with self._lock:
            self._items.clear()


_memory = _Memory()


def _warn(what: str, error: Exception) -> None:
    with _lock:
        if what in _warned:
            return
        _warned.add(what)
    logger.warning("The cache could not %s (%s); carrying on without it.", what, error)


def _redis():
    if not has_app_context():
        return None
    config = current_app.config
    url = config.get("REDIS_CACHE_URL")
    if config.get("TESTING") or not url:
        return None
    client = _clients.get(url)
    if client is None:
        try:
            import redis

            client = _clients[url] = redis.Redis.from_url(url)
        except Exception as error:  # noqa: BLE001 - a miss, never a failure
            _warn("connect to Redis", error)
            return None
    return client


class FeatureCache:
    """The keys of one feature, under ``<feature>:``."""

    def __init__(self, namespace: str):
        self.namespace = namespace

    def _key(self, key: str) -> str:
        return f"{self.namespace}:{key}"

    def get(self, key: str) -> bytes | None:
        client = _redis()
        if client is not None:
            try:
                return client.get(self._key(key))
            except Exception as error:  # noqa: BLE001
                _warn("read from Redis", error)
                return None
        return _memory.get(self._key(key))

    def set(self, key: str, value, ttl: int | None = None) -> None:
        if isinstance(value, str):
            value = value.encode("utf-8")
        client = _redis()
        if client is not None:
            try:
                client.set(self._key(key), value, ex=ttl or None)
            except Exception as error:  # noqa: BLE001
                _warn("write to Redis", error)
            return
        _memory.set(self._key(key), value, ttl)

    def delete(self, key: str) -> None:
        client = _redis()
        if client is not None:
            try:
                client.delete(self._key(key))
            except Exception as error:  # noqa: BLE001
                _warn("delete from Redis", error)
            return
        _memory.delete(self._key(key))

    def get_json(self, key: str):
        raw = self.get(key)
        if raw is None:
            return None
        try:
            return json.loads(raw)
        except ValueError:
            return None

    def set_json(self, key: str, value, ttl: int | None = None) -> None:
        self.set(key, json.dumps(value, separators=(",", ":")), ttl)


def feature_cache(import_name: str) -> FeatureCache:
    """The cache of the feature ``import_name`` (its ``__name__``) names."""
    from splent_framework.storage import feature_name

    return FeatureCache(feature_name(import_name))


def clear_memory() -> None:
    """Forget what this process keeps. For tests."""
    _memory.clear()
