import hashlib

import pytest
from sqlalchemy import inspect, text
from splent_framework.db import db
from splent_framework.decorators.decorators import isolated_access_policies
from splent_framework.managers.migration_manager import SPLENT_MIGRATIONS_TABLE
from splent_framework.utils.app_loader import get_create_app_in_testing_mode

# What the database looked like right after the last full reset, per
# database URL. While it still looks the same, emptying the tables is
# enough.
_schema_after_reset: dict[str, str] = {}

_SCHEMA_QUERIES = tuple(
    text(sql)
    for sql in (
        "SELECT TABLE_NAME, TABLE_COLLATION FROM information_schema.TABLES "
        "WHERE TABLE_SCHEMA = DATABASE() ORDER BY TABLE_NAME",
        "SELECT TABLE_NAME, COLUMN_NAME, COLUMN_TYPE, IS_NULLABLE, COLUMN_KEY, "
        "COLLATION_NAME, COLUMN_DEFAULT, EXTRA FROM information_schema.COLUMNS "
        "WHERE TABLE_SCHEMA = DATABASE() ORDER BY TABLE_NAME, ORDINAL_POSITION",
        "SELECT TABLE_NAME, INDEX_NAME, NON_UNIQUE, SEQ_IN_INDEX, COLUMN_NAME "
        "FROM information_schema.STATISTICS WHERE TABLE_SCHEMA = DATABASE() "
        "ORDER BY TABLE_NAME, INDEX_NAME, SEQ_IN_INDEX",
        "SELECT TABLE_NAME, CONSTRAINT_NAME, COLUMN_NAME, REFERENCED_TABLE_NAME, "
        "REFERENCED_COLUMN_NAME FROM information_schema.KEY_COLUMN_USAGE "
        "WHERE TABLE_SCHEMA = DATABASE() "
        "ORDER BY TABLE_NAME, CONSTRAINT_NAME, ORDINAL_POSITION",
        "SELECT TRIGGER_NAME, EVENT_OBJECT_TABLE, ACTION_TIMING, "
        "EVENT_MANIPULATION, ACTION_STATEMENT FROM information_schema.TRIGGERS "
        "WHERE TRIGGER_SCHEMA = DATABASE() ORDER BY TRIGGER_NAME",
    )
)

_TABLES_WITH_MOVED_COUNTER = text(
    "SELECT TABLE_NAME FROM information_schema.TABLES "
    "WHERE TABLE_SCHEMA = DATABASE() AND AUTO_INCREMENT > 1"
)


#: The password hash tests use. A real one is slow on purpose (scrypt takes
#: about 0.2 s and 32 MB per hash and per check), and every test that signs a
#: user in paid it twice: in one product's suite that was 13% of the whole run.
TEST_PASSWORD_HASH = "pbkdf2:sha256:1"


def fast_password_hashing() -> None:
    """Make werkzeug's generate_password_hash default to TEST_PASSWORD_HASH.

    Only in the process running the tests: this module is what every
    feature's conftest imports. The default lives on the function itself,
    so it holds for code that imported the function by name before. A hash
    names its method, so check_password_hash reads either kind.
    """
    try:
        from werkzeug import security
    except ImportError:  # pragma: no cover
        return
    fn = security.generate_password_hash
    defaults = list(fn.__defaults__ or ())
    if defaults and defaults[0] != TEST_PASSWORD_HASH:
        defaults[0] = TEST_PASSWORD_HASH
        fn.__defaults__ = tuple(defaults)


fast_password_hashing()


def _schema(conn):
    """A digest of the database's schema and of the tables the app declares."""
    rows = [conn.execute(query).all() for query in _SCHEMA_QUERIES]
    declared = [
        (table.name, [column.name for column in table.columns])
        for table in db.metadata.sorted_tables
    ]
    return hashlib.sha1(repr((rows, declared)).encode()).hexdigest()


def _drop_and_create():
    """Drop every table of the test database and create the app's.

    The test database is shared: a product's tests and the neutral app of
    a feature's release gate, which loads a few features, run against the
    same one. Dropping only the app's own tables left the other apps'
    behind, with the rows their last test left, and those pointed at the
    ids the reset hands out again: a neutral app recreated ``user``, the
    user_profile row of the previous product run then named its new user
    1, and deleting that account failed on the foreign key. splent_migrations,
    which the app made when it started, stays.
    """
    with db.engine.connect() as conn:
        conn.execute(text("SET FOREIGN_KEY_CHECKS=0"))
        db.metadata.drop_all(bind=conn)
        quote = conn.dialect.identifier_preparer.quote
        for name in inspect(conn).get_table_names():
            if name != SPLENT_MIGRATIONS_TABLE:
                conn.execute(
                    text(f"DROP TABLE {quote(name)}")
                )  # splent: allow sql-from-string
        conn.execute(text("SET FOREIGN_KEY_CHECKS=1"))
        db.metadata.create_all(bind=conn)
        conn.commit()


def _empty_tables(conn):
    """Delete every row of the app's tables and restart the id counters
    that moved, so the next test sees what a fresh create_all leaves."""
    quote = conn.dialect.identifier_preparer.quote
    conn.execute(text("SET FOREIGN_KEY_CHECKS=0"))
    for table in db.metadata.sorted_tables:
        conn.execute(
            text(f"DELETE FROM {quote(table.name)}")
        )  # splent: allow sql-from-string
    for (name,) in conn.execute(_TABLES_WITH_MOVED_COUNTER).all():
        conn.execute(
            text(f"ALTER TABLE {quote(name)} AUTO_INCREMENT = 1")
        )  # splent: allow sql-from-string
    conn.execute(text("SET FOREIGN_KEY_CHECKS=1"))


def _reset_db():
    """Leave the test database with the app's tables, empty.

    Dropping and creating every table costs most of a short test, so it
    happens once per process and database. After that the tables are only
    emptied, as long as the schema still matches the one the full reset
    left: if a migration test, another app sharing the database or a model
    declared later changed it, the tables are dropped and created again.
    Databases other than MariaDB and MySQL always get the full reset.
    """
    db.session.remove()
    engine = db.engine
    if engine.dialect.name != "mysql":
        _drop_and_create()
        return
    key = str(engine.url)
    with engine.begin() as conn:
        if not getattr(engine.dialect, "is_mariadb", False):
            # MySQL 8 caches AUTO_INCREMENT in information_schema for a day.
            conn.execute(text("SET SESSION information_schema_stats_expiry = 0"))
        if _schema_after_reset.get(key) == _schema(conn):
            _empty_tables(conn)
            return
    _drop_and_create()
    with engine.connect() as conn:
        _schema_after_reset[key] = _schema(conn)


@pytest.fixture(scope="session")
def test_app():
    """
    Creates and initializes the Flask app for the test session.
    Drops and creates all tables once per session.
    """
    app = get_create_app_in_testing_mode()
    with app.app_context():
        _reset_db()
    yield app


@pytest.fixture(scope="function")
def test_client(test_app):
    """
    Provides a test client with a clean database for each test.
    Tables are dropped and recreated before the test runs.
    """
    with test_app.app_context():
        _reset_db()
    with test_app.test_client() as client:
        yield client


@pytest.fixture(scope="module")
def test_client_module(test_app):
    """
    Shared test client for the entire module.
    Resets the database once at the start of the module.
    Tests within the module share database state.
    """
    with test_app.app_context():
        _reset_db()

        with test_app.test_client() as client:
            yield client


@pytest.fixture(scope="function")
def clean_database(test_app):
    """
    Manually resets the database within a test.
    Combine with test_client_module when you need a selective
    reset inside a module-scoped session.
    """
    with test_app.app_context():
        _reset_db()
        yield


@pytest.fixture(scope="function")
def no_access_policies():
    """
    Runs the test with no access policies registered, and restores the ones
    other features registered at startup when it ends. Use it to test a
    feature's own role gate, or register a policy inside the test.
    """
    with isolated_access_policies():
        yield
