"""The test fixtures start every test on an empty test database.

_reset_db dropped and recreated the tables of the app under test only. The
test database is shared by a product's tests and by the neutral app a
feature's release gate builds, which loads a few features: the tables only
the product knows survived a neutral run with the rows their last test
left, pointing at the ids the reset hands out again. legal's test that
deletes an account failed on a user_profile row of user 1 left by the
product's run.

Run on SQLite with the app's db replaced, the MariaDB statements read as
SQLite's.
"""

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
