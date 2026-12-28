"""The budget of events every worker shares (splent_framework.ratelimit).

The store runs against an in-memory SQLite database. Time is passed in
explicitly, so the sliding window is exercised without waiting.
"""

import logging

import pytest
import sqlalchemy as sa
from flask import Flask
from sqlalchemy.pool import StaticPool

from splent_framework import ratelimit as throttle_module
from splent_framework.ratelimit import (
    DatabaseThrottleStore,
    SharedThrottle,
    SlidingWindowThrottle,
    bucket_key,
    client_ip,
    rate_limited,
    ratelimit_headers,
    use_table,
)

METADATA = sa.MetaData()
TABLE = sa.Table(
    "test_ratelimit_event",
    METADATA,
    sa.Column("id", sa.Integer, primary_key=True),
    sa.Column("bucket", sa.String(64), nullable=False),
    sa.Column("expires_at", sa.Integer, nullable=False),
    sa.Index("ix_test_ratelimit_bucket_expires", "bucket", "expires_at"),
)

SECRET = "test secret"
KEY = bucket_key("address", "10.0.0.1", "someone@example.com")


def _engine(with_table=True):
    engine = sa.create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    if with_table:
        TABLE.create(engine)
    return engine


def _rows(engine):
    with engine.connect() as connection:
        return connection.execute(sa.select(TABLE)).all()


@pytest.fixture
def engine():
    return _engine()


@pytest.fixture
def store(engine):
    return DatabaseThrottleStore(engine, SECRET, TABLE)


@pytest.fixture(autouse=True)
def warn_again(monkeypatch):
    """The fallback warns once per process; every test starts unwarned."""
    monkeypatch.setattr(throttle_module, "_fallback_warned", False)


def shared(store, max_attempts=3, window=60):
    return SharedThrottle(
        "test", max_attempts=max_attempts, window_seconds=window, store=store
    )


def spent(throttle, key, times, now):
    for _ in range(times):
        throttle.record_failure(key, now=now)


# ── The store keeps digests, never what the caller sent ──────────────


def test_the_store_keeps_a_digest_of_the_key_never_the_key(engine, store):
    address = "203.0.113.77"
    email = "victim@example.com"
    throttle = shared(store)

    throttle.record_failure(f"{address}|{email}", now=100.0)

    (row,) = _rows(engine)
    assert address not in row.bucket
    assert email not in row.bucket
    assert len(row.bucket) == 64


def test_the_digest_is_keyed_by_the_product_secret(engine):
    """A plain sha256 of an IPv4 address is reversed by trying all 2**32.

    Keyed with the purpose's key, a dump of the table says nothing about
    who did what.
    """
    one = DatabaseThrottleStore(engine, "one secret", TABLE).digest("test", KEY)
    other = DatabaseThrottleStore(engine, "another secret", TABLE).digest("test", KEY)

    assert one != other


def test_throttles_with_different_names_never_share_a_bucket(store):
    login = SharedThrottle("login", max_attempts=3, window_seconds=60, store=store)
    api = SharedThrottle("api", max_attempts=3, window_seconds=60, store=store)

    spent(login, KEY, 3, now=100.0)

    assert login.retry_after(KEY, now=100.0) > 0
    assert api.retry_after(KEY, now=100.0) == 0


# ── The sliding window, counted in the database ──────────────────────


def test_a_caller_with_no_history_is_allowed(store):
    assert shared(store).retry_after(KEY, now=100.0) == 0


def test_failures_below_the_budget_do_not_block(store):
    throttle = shared(store)
    spent(throttle, KEY, 2, now=100.0)
    assert throttle.retry_after(KEY, now=100.0) == 0


def test_spending_the_budget_blocks_the_caller(store):
    throttle = shared(store)
    spent(throttle, KEY, 3, now=100.0)
    assert throttle.retry_after(KEY, now=100.0) > 0


def test_the_block_names_how_long_to_wait(store):
    throttle = shared(store)
    spent(throttle, KEY, 3, now=100.0)
    # The failures leave the window at t=160.
    assert 30 <= throttle.retry_after(KEY, now=130.0) <= 31


def test_the_wait_is_for_the_slot_that_frees_first(store):
    """With failures spread out, the caller waits for the oldest one only."""
    throttle = shared(store)
    throttle.record_failure(KEY, now=100.0)
    throttle.record_failure(KEY, now=110.0)
    throttle.record_failure(KEY, now=120.0)

    # The one at t=100 leaves the window at t=160 and frees a slot.
    assert 39 <= throttle.retry_after(KEY, now=121.0) <= 40


def test_an_overshoot_still_names_the_right_wait(store):
    """Two workers can both pass the check and both record, so a bucket can
    hold more than the budget. The caller then waits until enough failures
    have left the window to bring it back under, not just the first."""
    throttle = shared(store)
    for at in (100.0, 110.0, 120.0, 130.0):
        throttle.record_failure(KEY, now=at)

    # Three must remain under a budget of three, so two have to leave: the
    # second one leaves at t=170.
    assert 39 <= throttle.retry_after(KEY, now=131.0) <= 40


def test_the_window_slides_and_frees_the_caller(store):
    throttle = shared(store)
    spent(throttle, KEY, 3, now=100.0)
    assert throttle.retry_after(KEY, now=161.0) == 0


# Clocks that are not on a whole second, as time.time() never is: the
# failures at one instant, and the refusal at that instant or a moment later.
FRACTIONAL = [
    (100.3, 100.3),
    (100.3, 100.35),
    (100.0, 100.001),
    (100.999, 100.999),
    (100.999, 101.2),
]


@pytest.mark.parametrize("failed_at, refused_at", FRACTIONAL)
def test_the_wait_is_never_longer_than_the_window(store, failed_at, refused_at):
    """The expiry stored rounded up and the wait rounded up again said 61
    seconds for a window of 60, and Retry-After: 901 on the login form."""
    throttle = shared(store, window=60)
    spent(throttle, KEY, 3, now=failed_at)

    assert 0 < throttle.retry_after(KEY, now=refused_at) <= 60


@pytest.mark.parametrize("failed_at, refused_at", FRACTIONAL)
def test_waiting_what_the_refusal_says_is_enough(store, failed_at, refused_at):
    throttle = shared(store, window=60)
    spent(throttle, KEY, 3, now=failed_at)

    wait = throttle.retry_after(KEY, now=refused_at)

    assert throttle.retry_after(KEY, now=refused_at + wait) == 0


def test_a_failure_counts_for_no_longer_than_the_window(store):
    throttle = shared(store, window=60)
    spent(throttle, KEY, 3, now=100.5)

    assert throttle.retry_after(KEY, now=159.9) > 0
    assert throttle.retry_after(KEY, now=160.5) == 0


def test_a_worker_whose_clock_lags_names_no_more_than_the_window(store):
    """Workers on other hosts read the time from their own clocks. One
    running five seconds behind the worker that recorded the failures still
    names a wait within the window."""
    throttle = shared(store, window=60)
    spent(throttle, KEY, 3, now=105.5)

    assert throttle.retry_after(KEY, now=100.0) == 60


def test_a_success_clears_the_history(store):
    throttle = shared(store)
    spent(throttle, KEY, 3, now=100.0)
    throttle.clear(KEY)
    assert throttle.retry_after(KEY, now=100.0) == 0


def test_clearing_one_caller_leaves_the_others(store):
    throttle = shared(store)
    other = bucket_key("address", "10.0.0.2", "someone@example.com")
    spent(throttle, KEY, 3, now=100.0)
    spent(throttle, other, 3, now=100.0)

    throttle.clear(KEY)

    assert throttle.retry_after(other, now=100.0) > 0


def test_callers_are_counted_apart(store):
    throttle = shared(store)
    spent(throttle, KEY, 3, now=100.0)
    assert throttle.retry_after(bucket_key("10.0.0.2"), now=100.0) == 0


def test_a_new_budget_applies_at_once(store):
    """configure_from_app sets the budget after the throttle is built."""
    throttle = shared(store)
    spent(throttle, KEY, 3, now=100.0)

    throttle.max_attempts = 5

    assert throttle.retry_after(KEY, now=100.0) == 0


# ── Expired rows go without a cron ───────────────────────────────────


def test_expired_rows_are_removed_by_the_next_write(engine, store):
    throttle = shared(store)
    for index in range(50):
        throttle.record_failure(bucket_key(str(index)), now=100.0)
    assert len(_rows(engine)) == 50

    # One failure long after the window, and the stale rows go with it.
    throttle.record_failure(bucket_key("late"), now=1000.0)

    assert len(_rows(engine)) == 1


def test_rows_still_inside_the_window_are_kept(engine, store):
    throttle = shared(store)
    throttle.record_failure(bucket_key("recent"), now=100.0)

    throttle.record_failure(bucket_key("other"), now=130.0)

    assert len(_rows(engine)) == 2


def test_a_long_backlog_is_removed_a_batch_at_a_time(engine, store, monkeypatch):
    """Each write removes a bounded number of rows, so the request that
    happens to arrive after a flood is not the one that pays for all of it."""
    monkeypatch.setattr(throttle_module, "PURGE_BATCH", 10)
    throttle = shared(store)
    for index in range(35):
        throttle.record_failure(bucket_key(str(index)), now=100.0)

    throttle.record_failure(bucket_key("late"), now=1000.0)
    assert len(_rows(engine)) == 35 + 1 - 10

    for _ in range(3):
        throttle.record_failure(bucket_key("late"), now=1000.0)
    assert len(_rows(engine)) == 4


# ── When the table is not there yet ──────────────────────────────────


def test_a_missing_table_falls_back_to_this_process(caplog):
    """Code deployed before its migration ran must still log people in."""
    store = DatabaseThrottleStore(_engine(with_table=False), SECRET, TABLE)
    throttle = shared(store)

    with caplog.at_level(logging.WARNING, logger=throttle_module.__name__):
        spent(throttle, KEY, 3, now=100.0)
        blocked = throttle.retry_after(KEY, now=100.0)

    assert blocked > 0
    assert throttle.size() == 1
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1
    assert "db:upgrade" in warnings[0].getMessage()


def test_the_fallback_warns_once_for_every_throttle_in_the_process(caplog):
    store = DatabaseThrottleStore(_engine(with_table=False), SECRET, TABLE)
    first, second = shared(store), shared(store)

    with caplog.at_level(logging.WARNING, logger=throttle_module.__name__):
        spent(first, KEY, 2, now=100.0)
        spent(second, KEY, 2, now=100.0)
        second.clear(KEY)

    assert len([r for r in caplog.records if r.levelno == logging.WARNING]) == 1


def test_the_table_is_used_as_soon_as_it_appears():
    engine = _engine(with_table=False)
    throttle = shared(DatabaseThrottleStore(engine, SECRET, TABLE))
    throttle.record_failure(KEY, now=100.0)

    TABLE.create(engine)
    throttle.record_failure(KEY, now=100.0)

    assert len(_rows(engine)) == 1


def test_without_an_application_the_process_counts_alone():
    """Outside any app context there is no database to ask."""
    throttle = SharedThrottle("test", max_attempts=3, window_seconds=60)
    spent(throttle, KEY, 3, now=100.0)
    assert throttle.retry_after(KEY, now=100.0) > 0
    throttle.reset()
    assert throttle.retry_after(KEY, now=100.0) == 0


# ── The per process counter the fallback uses ────────────────────────


def test_the_process_counter_never_grows_past_its_ceiling():
    counter = SlidingWindowThrottle(max_attempts=3, window_seconds=60, max_keys=50)
    for index in range(5_000):
        counter.record_failure(bucket_key("10.0.0.1", f"{index}@x"), now=100.0)

    assert counter.size() <= 50


@pytest.mark.parametrize("failed_at, refused_at", FRACTIONAL)
def test_the_process_counter_names_no_wait_longer_than_the_window(
    failed_at, refused_at
):
    """It truncated the wait and added a second, so a refusal at the instant
    of the last failure said 61 seconds for a window of 60."""
    counter = SlidingWindowThrottle(max_attempts=3, window_seconds=60)
    for _ in range(3):
        counter.record_failure(KEY, now=failed_at)

    wait = counter.retry_after(KEY, now=refused_at)

    assert 0 < wait <= 60
    assert counter.retry_after(KEY, now=refused_at + wait) == 0


def test_the_process_counter_sweeps_what_left_the_window():
    counter = SlidingWindowThrottle(max_attempts=3, window_seconds=60)
    for index in range(100):
        counter.record_failure(bucket_key("10.0.0.1", f"{index}@x"), now=100.0)

    counter.record_failure(bucket_key("10.0.0.1", "late@x"), now=1000.0)

    assert counter.size() == 1


def test_a_bucket_key_is_the_same_size_whatever_it_is_built_from():
    assert len(bucket_key("a")) == len(bucket_key("b" * 100_000)) == 32


def test_bucket_keys_do_not_collide_across_the_separator():
    assert bucket_key("a", "bc") != bucket_key("ab", "c")


# ── The warning, after the database answers again ───────────────────


def _warnings(caplog):
    return [r for r in caplog.records if r.levelno == logging.WARNING]


def test_the_warning_comes_back_after_the_database_answered_again(caplog):
    """A table missing at boot, then there, then gone again, says so twice.

    One warning per process used to be spent by the first hiccup, so a
    lasting fallback later in the life of the worker stayed silent.
    """
    engine = _engine(with_table=False)
    throttle = shared(DatabaseThrottleStore(engine, SECRET, TABLE))

    with caplog.at_level(logging.WARNING, logger=throttle_module.__name__):
        throttle.record_failure(KEY, now=100.0)
        TABLE.create(engine)
        throttle.record_failure(KEY, now=100.0)
        TABLE.drop(engine)
        throttle.record_failure(KEY, now=100.0)

    assert len(_warnings(caplog)) == 2


class _LockedStore(DatabaseThrottleStore):
    """A store whose every call meets a lock conflict, not a missing table."""

    def _conflict(self, *args, **kwargs):
        raise sa.exc.OperationalError(
            "DELETE ...", {}, Exception(1205, "Lock wait timeout exceeded")
        )

    live_expiries = add = clear = _conflict


def test_a_lock_conflict_does_not_send_the_operator_to_db_upgrade(caplog):
    throttle = shared(_LockedStore(_engine(), SECRET, TABLE))

    with caplog.at_level(logging.WARNING, logger=throttle_module.__name__):
        throttle.record_failure(KEY, now=100.0)
        throttle.retry_after(KEY, now=100.0)

    warnings = _warnings(caplog)
    assert len(warnings) == 1
    assert "db:upgrade" not in warnings[0].getMessage()


def test_a_clear_that_meets_a_lock_does_not_send_the_operator_to_db_upgrade(caplog):
    throttle = shared(_LockedStore(_engine(), SECRET, TABLE))

    with caplog.at_level(logging.WARNING, logger=throttle_module.__name__):
        throttle.clear(KEY)

    assert all("db:upgrade" not in r.getMessage() for r in _warnings(caplog))


def test_a_missing_table_is_told_apart_from_other_errors():
    missing_mariadb = sa.exc.ProgrammingError(
        "SELECT", {}, Exception(1146, "Table 'db.auth_throttle_failure' doesn't exist")
    )
    missing_sqlite = sa.exc.OperationalError(
        "SELECT", {}, Exception("no such table: auth_throttle_failure")
    )
    locked = sa.exc.OperationalError(
        "SELECT", {}, Exception(1205, "Lock wait timeout exceeded")
    )

    assert throttle_module.is_missing_table(missing_mariadb)
    assert throttle_module.is_missing_table(missing_sqlite)
    assert not throttle_module.is_missing_table(locked)


# ── clear() deletes by primary key, like the purge ───────────────────


def _statements(engine):
    seen = []
    sa.event.listen(
        engine,
        "before_cursor_execute",
        lambda conn, cursor, statement, *rest: seen.append(statement),
    )
    return seen


def test_a_clear_deletes_by_primary_key_never_by_range(engine, store):
    """A range DELETE on the bucket index takes gap locks, which is what the
    purge already avoids so concurrent INSERTs do not deadlock against it."""
    throttle = shared(store)
    spent(throttle, KEY, 3, now=100.0)
    seen = _statements(engine)

    throttle.clear(KEY)

    deletes = [s for s in seen if s.lstrip().upper().startswith("DELETE")]
    assert deletes
    for statement in deletes:
        where = statement.upper().split("WHERE", 1)[1]
        assert "BUCKET" not in where
        assert "ID IN" in where
    assert _rows(engine) == []


def test_a_clear_removes_more_rows_than_one_batch(engine, store, monkeypatch):
    monkeypatch.setattr(throttle_module, "PURGE_BATCH", 4)
    throttle = shared(store, max_attempts=100)
    spent(throttle, KEY, 11, now=100.0)

    throttle.clear(KEY)

    assert _rows(engine) == []


# ── The table a feature names ────────────────────────────────────────


@pytest.fixture
def app():
    app = Flask(__name__)
    app.config.update(
        SECRET_KEY="test",
        SQLALCHEMY_DATABASE_URI="sqlite://",
        SQLALCHEMY_ENGINE_OPTIONS={
            "connect_args": {"check_same_thread": False},
            "poolclass": StaticPool,
        },
    )
    from splent_framework.api import init_app as init_api
    from splent_framework.db import db

    db.init_app(app)
    init_api(app)
    with app.app_context():
        TABLE.create(db.engine)
        yield app


def test_a_product_with_the_table_counts_in_it(app):
    from splent_framework.db import db

    use_table(app, TABLE)
    throttle = SharedThrottle("test", max_attempts=2, window_seconds=60)
    spent(throttle, KEY, 2, now=100.0)

    assert throttle.retry_after(KEY, now=100.0) > 0
    assert throttle.size() == 0
    assert len(_rows(db.engine)) == 2


def test_a_product_without_one_counts_in_each_process(app):
    from splent_framework.db import db

    throttle = SharedThrottle("test", max_attempts=2, window_seconds=60)
    spent(throttle, KEY, 2, now=100.0)

    assert throttle.retry_after(KEY, now=100.0) > 0
    assert throttle.size() == 1
    assert _rows(db.engine) == []


# ── What a caller is told ────────────────────────────────────────────


def test_the_state_says_what_counts_and_when_the_oldest_leaves(store):
    throttle = shared(store, max_attempts=5, window=60)
    assert throttle.state(KEY, now=100.0) == (0, 0)
    throttle.record(KEY, now=100.0)
    throttle.record(KEY, now=110.0)

    assert throttle.state(KEY, now=120.0) == (2, 40)


def test_the_process_counter_says_the_same(store):
    counter = SlidingWindowThrottle(max_attempts=5, window_seconds=60)
    counter.record(KEY, now=100.0)
    counter.record(KEY, now=110.0)

    assert counter.state(KEY, now=120.0) == (2, 40)


def test_the_headers_say_the_budget_and_what_is_left(app):
    throttle = SharedThrottle("search", max_attempts=10, window_seconds=60)
    throttle.record(KEY)
    throttle.record(KEY)

    headers = ratelimit_headers(throttle, KEY)

    assert headers["RateLimit-Policy"] == '"search";q=10;w=60'
    assert headers["RateLimit"].startswith('"search";r=8;t=')


def _limited_app(app, **options):
    throttle = SharedThrottle("contact", max_attempts=2, window_seconds=60)

    @app.route("/contact", methods=["POST"])
    @rate_limited(throttle, **options)
    def contact():
        return "sent"

    @app.route("/api/v2/things", methods=["POST"])
    @rate_limited(throttle, headers=True)
    def things():
        return {"ok": True}

    return throttle


def test_a_caller_past_the_budget_is_told_when_to_come_back(app):
    _limited_app(app)
    client = app.test_client()

    assert client.post("/contact").status_code == 200
    assert client.post("/contact").status_code == 200
    refused = client.post("/contact")

    assert refused.status_code == 429
    assert 0 < int(refused.headers["Retry-After"]) <= 60


def test_a_refusal_under_an_api_is_a_problem(app):
    _limited_app(app)
    client = app.test_client()
    first = client.post("/api/v2/things")
    assert first.headers["RateLimit"] == '"contact";r=1;t=60'
    client.post("/api/v2/things")

    refused = client.post("/api/v2/things")

    assert refused.status_code == 429
    assert refused.mimetype == "application/problem+json"
    assert refused.json["code"] == "too_many_requests"
    assert "Retry-After" in refused.headers


def test_a_form_answers_a_refusal_its_own_way(app):
    _limited_app(app, answer=lambda wait: (f"wait {wait}", 429))
    client = app.test_client()
    client.post("/contact")
    client.post("/contact")

    refused = client.post("/contact")

    assert refused.status_code == 429
    assert refused.get_data(as_text=True).startswith("wait ")


def test_the_address_is_the_peer_never_a_forwarded_header(app):
    with app.test_request_context(
        "/",
        environ_base={"REMOTE_ADDR": "198.51.100.7"},
        headers={"X-Forwarded-For": "203.0.113.1"},
    ):
        assert client_ip() == "198.51.100.7"
    assert client_ip() == "unknown"


# ── Calls that arrive together ──────────────────────────────────────────


def _everyone_sees_room(monkeypatch):
    """Every call has looked at the budget before any of them counted."""
    monkeypatch.setattr(SharedThrottle, "retry_after", lambda self, key, now=None: 0)


def test_taking_counts_up_to_the_budget_and_then_says_how_long_to_wait(engine, store):
    throttle = shared(store)
    assert [throttle.take(KEY, now=100.0 + at) for at in range(5)] == [0, 0, 0, 57, 56]
    assert len(_rows(engine)) == 3
    assert throttle.take(KEY, now=161.0) == 0


def test_calls_that_all_saw_room_do_not_all_pass(engine, store, monkeypatch):
    _everyone_sees_room(monkeypatch)
    throttle = shared(store)
    waits = [throttle.take(KEY, now=100.0) for _ in range(6)]
    assert waits == [0, 0, 0, 60, 60, 60]
    assert len(_rows(engine)) == 3


def test_a_limited_view_and_a_form_hold_against_them_too(app, store, monkeypatch):
    from splent_framework.guard import form_guard

    _everyone_sees_room(monkeypatch)
    view = rate_limited(shared(store), answer=lambda wait: "wait")(lambda: "sent")
    guard = form_guard("race", "tests", per_address=3)
    guard.throttle._store = store
    with app.test_request_context("/", method="POST"):
        sent = [view() for _ in range(5)]
        refused = [guard.check() for _ in range(5)]
    assert [getattr(answer, "data", answer) for answer in sent].count(b"sent") == 3
    assert [r is None for r in refused] == [True] * 3 + [False] * 2


def test_the_process_counter_gives_each_slot_once():
    import threading

    counter = SlidingWindowThrottle(max_attempts=3, window_seconds=60)
    together, waits = threading.Barrier(12), []

    def call():
        together.wait()
        waits.append(counter.take(KEY))

    threads = [threading.Thread(target=call) for _ in range(12)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert waits.count(0) == 3


def test_taking_without_a_budget_counts_nothing(engine, store):
    assert shared(store, max_attempts=0).take(KEY) == 0
    assert _rows(engine) == []


def test_taking_with_the_table_missing_counts_in_the_process():
    throttle = shared(DatabaseThrottleStore(_engine(False), SECRET, TABLE), 2)
    assert [throttle.take(KEY, now=100.0) for _ in range(3)] == [0, 0, 60]
