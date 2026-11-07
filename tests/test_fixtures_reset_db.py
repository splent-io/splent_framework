"""The test fixtures start every test on an empty test database.

The full reset drops and creates every table once per process and database;
after that the tables are only emptied while the schema stays the one the
full reset left.

The full reset used to drop and recreate only the tables of the app under test. The
test database is shared by a product's tests and by the neutral app a
feature's release gate builds, which loads a few features: the tables only
the product knows survived a neutral run with the rows their last test
left, pointing at the ids the reset hands out again. legal's test that
deletes an account failed on a user_profile row of user 1 left by the
product's run.

Run on SQLite with the app's db replaced, the MariaDB statements read as
SQLite's.
"""

from contextlib import contextmanager
from types import SimpleNamespace

import sqlalchemy as sa
from sqlalchemy import text

from splent_framework.fixtures import fixtures
from splent_framework.managers.migration_manager import SPLENT_MIGRATIONS_TABLE


def _engine(path):
    engine = sa.create_engine(f"sqlite:///{path}")

    @sa.event.listens_for(engine, "before_cursor_execute", retval=True)
    def as_sqlite(conn, cursor, statement, parameters, context, executemany):
        if statement.startswith("SET FOREIGN_KEY_CHECKS"):
            state = "OFF" if statement.rstrip().endswith("0") else "ON"
            statement = f"PRAGMA foreign_keys={state}"
        return statement, parameters

    return engine


def test_the_tables_another_app_left_are_dropped(tmp_path, monkeypatch):
    engine = _engine(tmp_path / "test.db")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE user (id INTEGER PRIMARY KEY)"))
        conn.execute(
            text(
                "CREATE TABLE user_profile (id INTEGER PRIMARY KEY, "
                "user_id INTEGER REFERENCES user (id))"
            )
        )
        conn.execute(
            text(f"CREATE TABLE {SPLENT_MIGRATIONS_TABLE} (feature TEXT PRIMARY KEY)")
        )
        conn.execute(text("INSERT INTO user VALUES (1)"))
        conn.execute(text("INSERT INTO user_profile VALUES (1, 1)"))
    ours = sa.MetaData()
    sa.Table("user", ours, sa.Column("id", sa.Integer, primary_key=True))
    monkeypatch.setattr(
        fixtures,
        "db",
        SimpleNamespace(
            session=SimpleNamespace(remove=lambda: None), engine=engine, metadata=ours
        ),
    )

    fixtures._reset_db()

    # The app's tables, empty, and the table the app makes when it starts.
    assert sorted(sa.inspect(engine).get_table_names()) == sorted(
        [SPLENT_MIGRATIONS_TABLE, "user"]
    )
    with engine.connect() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM user")).scalar() == 0


class _Engine:
    """Just what _reset_db reads from an engine: dialect, url and begin()."""

    def __init__(self, name="mysql", url="mysql://test/db_test", mariadb=True):
        self.dialect = SimpleNamespace(name=name, is_mariadb=mariadb)
        self.url = url
        self.statements = []

    @contextmanager
    def begin(self):
        yield SimpleNamespace(execute=lambda st: self.statements.append(str(st)))

    connect = begin


def _wire(monkeypatch, engine, schema):
    calls = []
    monkeypatch.setattr(
        fixtures,
        "db",
        SimpleNamespace(session=SimpleNamespace(remove=lambda: None), engine=engine),
    )
    monkeypatch.setattr(fixtures, "_schema_after_reset", {})
    monkeypatch.setattr(fixtures, "_schema", lambda conn: schema[0])
    monkeypatch.setattr(fixtures, "_drop_and_create", lambda: calls.append("full"))
    monkeypatch.setattr(fixtures, "_empty_tables", lambda conn: calls.append("empty"))
    return calls


def test_the_tables_are_emptied_while_the_schema_stays(monkeypatch):
    schema = ["a"]
    calls = _wire(monkeypatch, _Engine(), schema)

    fixtures._reset_db()
    fixtures._reset_db()
    fixtures._reset_db()

    assert calls == ["full", "empty", "empty"]


def test_a_changed_schema_gets_the_full_reset_again(monkeypatch):
    schema = ["a"]
    calls = _wire(monkeypatch, _Engine(), schema)

    fixtures._reset_db()
    schema[0] = "b"  # a migration test altered a table
    fixtures._reset_db()
    fixtures._reset_db()

    assert calls == ["full", "full", "empty"]


def test_each_database_gets_its_own_first_full_reset(monkeypatch):
    schema = ["a"]
    first = _Engine(url="mysql://test/db_test")
    calls = _wire(monkeypatch, first, schema)

    fixtures._reset_db()
    fixtures.db.engine = _Engine(url="mysql://test/db_test_2")
    fixtures._reset_db()
    fixtures.db.engine = first
    fixtures._reset_db()

    assert calls == ["full", "full", "empty"]


def test_other_databases_always_get_the_full_reset(monkeypatch):
    calls = _wire(monkeypatch, _Engine(name="sqlite"), ["a"])

    fixtures._reset_db()
    fixtures._reset_db()

    assert calls == ["full", "full"]


def test_mysql_reads_the_id_counters_uncached(monkeypatch):
    mysql = _Engine(mariadb=False)
    _wire(monkeypatch, mysql, ["a"])

    fixtures._reset_db()

    assert "SET SESSION information_schema_stats_expiry = 0" in mysql.statements


def test_mariadb_needs_no_stats_setting(monkeypatch):
    mariadb = _Engine()
    _wire(monkeypatch, mariadb, ["a"])

    fixtures._reset_db()

    assert not any("stats_expiry" in st for st in mariadb.statements)
