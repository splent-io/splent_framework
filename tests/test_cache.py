"""A cache for what is costly to make (splent_framework.cache)."""

from unittest.mock import MagicMock, patch

import pytest
from flask import Flask

from splent_framework import cache as cache_module
from splent_framework.cache import clear_memory, feature_cache


@pytest.fixture(autouse=True)
def fresh():
    clear_memory()
    cache_module._clients.clear()
    cache_module._warned.clear()
    yield
    clear_memory()
    cache_module._clients.clear()


@pytest.fixture
def app():
    return Flask(__name__)


def test_each_feature_keeps_its_own_keys(app):
    with app.app_context():
        citation = feature_cache("splent_io.splent_feature_citation.qr")
        statistics = feature_cache("splent_io.splent_feature_statistics.services")
        citation.set("k", b"qr")
        assert citation.get("k") == b"qr"
        assert statistics.get("k") is None


def test_text_and_json_go_in_and_come_out(app):
    with app.app_context():
        cache = feature_cache("statistics")
        cache.set("t", "hola")
        assert cache.get("t") == "hola".encode()
        cache.set_json("j", {"version": 2, "rows": [1, 2]})
        assert cache.get_json("j") == {"version": 2, "rows": [1, 2]}
        cache.set("broken", b"{not json")
        assert cache.get_json("broken") is None


def test_an_entry_leaves_with_its_time(app):
    clock = iter([100.0, 100.0, 200.0])
    with (
        app.app_context(),
        patch.object(cache_module.time, "monotonic", lambda: next(clock)),
    ):
        cache = feature_cache("citation")
        cache.set("k", b"v", ttl=10)
        assert cache.get("k") == b"v"
        assert cache.get("k") is None


def test_the_memory_of_a_process_has_a_ceiling(app, monkeypatch):
    monkeypatch.setattr(cache_module._memory, "entries", 3)
    with app.app_context():
        cache = feature_cache("citation")
        for n in range(10):
            cache.set(str(n), b"x")
        assert [cache.get(str(n)) for n in range(10)].count(b"x") == 3


def test_a_product_with_redis_shares_it(app):
    app.config["REDIS_CACHE_URL"] = "redis://cache:6379/1"
    client = MagicMock()
    client.get.return_value = b"from redis"
    with app.app_context(), patch("redis.Redis.from_url", return_value=client):
        cache = feature_cache("citation")
        cache.set("k", b"v", ttl=60)
        assert cache.get("k") == b"from redis"

    client.set.assert_called_once_with("citation:k", b"v", ex=60)


def test_a_redis_that_fails_is_a_miss_never_an_error(app, caplog):
    app.config["REDIS_CACHE_URL"] = "redis://cache:6379/1"
    client = MagicMock()
    client.get.side_effect = ConnectionError("down")
    client.set.side_effect = ConnectionError("down")
    with app.app_context(), patch("redis.Redis.from_url", return_value=client):
        cache = feature_cache("citation")
        assert cache.get("k") is None
        assert cache.get("k") is None
        cache.set("k", b"v")

    warnings = [r for r in caplog.records if "cache could not" in r.getMessage()]
    assert len(warnings) == 2  # once for reading, once for writing


def test_the_tests_never_use_redis(app):
    app.config.update(REDIS_CACHE_URL="redis://cache:6379/1", TESTING=True)
    with app.app_context(), patch("redis.Redis.from_url") as connect:
        feature_cache("citation").set("k", b"v")
    connect.assert_not_called()


def test_add_is_a_lock_only_one_takes(app):
    with app.app_context():
        cache = feature_cache("statistics")
        assert cache.add("lock", "1", ttl=60) is True
        assert cache.add("lock", "1", ttl=60) is False
        cache.delete("lock")
        assert cache.add("lock", "1", ttl=60) is True


def test_add_on_redis_is_set_if_not_there(app):
    app.config["REDIS_CACHE_URL"] = "redis://cache:6379/1"
    client = MagicMock()
    client.set.return_value = None
    with app.app_context(), patch("redis.Redis.from_url", return_value=client):
        assert feature_cache("statistics").add("lock", "1", ttl=60) is False

    client.set.assert_called_once_with("statistics:lock", b"1", nx=True, ex=60)


def test_a_shared_cache_without_redis_keeps_nothing(app):
    with app.app_context():
        cache = feature_cache("statistics", shared=True)
        assert cache.available is False
        cache.set("k", b"v")
        assert cache.get("k") is None
        assert cache.add("lock", "1") is True
        assert cache.add("lock", "1") is True
