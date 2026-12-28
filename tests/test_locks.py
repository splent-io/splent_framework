"""``lock``: one at a time, for a block and for a function."""

import threading
from types import SimpleNamespace

import pytest

from splent_framework import locks
from splent_framework.db import db
from splent_framework.locks import LockBusy, lock


def _elsewhere(run):
    """``run`` in another thread, and what it returned or raised."""
    out = {}

    def target():
        try:
            out["value"] = run()
        except Exception as exc:  # noqa: BLE001 - handed to the test
            out["value"] = exc

    thread = threading.Thread(target=target)
    thread.start()
    thread.join(10)
    return out["value"]


def _taken(app, name):
    def attempt():
        with app.app_context(), lock(name, wait=0.05):
            return "in"

    return _elsewhere(attempt)


def test_a_second_one_waits_and_gives_up(flask_app):
    with lock("slots"):
        assert isinstance(_taken(flask_app, "slots"), LockBusy)
    assert _taken(flask_app, "slots") == "in"


def test_another_name_does_not_wait(flask_app):
    with lock("slots"):
        assert _taken(flask_app, "quota") == "in"


def test_it_is_free_again_after_an_error(flask_app):
    with pytest.raises(ValueError):
        with lock("slots"):
            raise ValueError
    assert _taken(flask_app, "slots") == "in"


def test_as_a_decorator_it_holds_every_call(flask_app):
    class Desk:
        @lock("slots")
        def book(self, who):
            """Books."""
            return who, _taken(flask_app, "slots")

    for who in ("ada", "grace"):
        booked, other = Desk().book(who)
        assert booked == who
        assert isinstance(other, LockBusy)
    assert Desk.book.__name__ == "book"
    assert _taken(flask_app, "slots") == "in"


def test_a_screen_answers_503_with_when_to_come_back(flask_app):
    @flask_app.route("/book")
    def book():
        raise LockBusy("slots", 10)

    answer = flask_app.test_client().get("/book")
    assert answer.status_code == 503
    assert answer.headers["Retry-After"] == "10"


def _bind(database):
    return SimpleNamespace(url=SimpleNamespace(database=database))


def test_two_products_on_one_server_have_their_own_locks():
    assert locks._full_name("slots", _bind("a")) != locks._full_name(
        "slots", _bind("b")
    )


def test_long_names_fit_and_stay_apart():
    names = {locks._full_name("x" * 80 + end, _bind("shop")) for end in "ab"}
    assert len(names) == 2
    assert all(len(name) <= locks.MAX_NAME for name in names)


class _Connection:
    """A server's connection that says what it was asked."""

    def __init__(self, taken=1, release_fails=False):
        self.taken, self.release_fails = taken, release_fails
        self.asked, self.thrown_away = [], False

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, statement, values):
        asked = str(statement).split("(")[0].removeprefix("SELECT ")
        self.asked.append(asked)
        if asked == "RELEASE_LOCK" and self.release_fails:
            raise ConnectionError
        return SimpleNamespace(scalar=lambda: self.taken)

    def invalidate(self):
        self.thrown_away = True


@pytest.fixture
def server(flask_app, monkeypatch):
    def use(connection):
        bind = SimpleNamespace(
            url=SimpleNamespace(database="shop"),
            dialect=SimpleNamespace(name="mysql"),
            connect=lambda: connection,
        )
        monkeypatch.setattr(db.session, "get_bind", lambda: bind)
        return connection

    return use


def test_the_server_lock_is_taken_and_given_back(server):
    connection = server(_Connection())
    with lock("slots"):
        assert connection.asked == ["GET_LOCK"]
    assert connection.asked == ["GET_LOCK", "RELEASE_LOCK"]


@pytest.mark.parametrize("answer", [0, None])
def test_a_server_lock_not_taken_runs_nothing(server, answer):
    connection = server(_Connection(taken=answer))
    with pytest.raises(LockBusy):
        with lock("slots"):
            raise AssertionError("it went in")
    assert connection.asked == ["GET_LOCK"]


def test_a_connection_that_cannot_release_is_thrown_away(server):
    connection = server(_Connection(release_fails=True))
    with lock("slots"):
        pass
    assert connection.thrown_away
