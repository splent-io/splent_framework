import pytest
from sqlalchemy import inspect, text
from splent_framework.db import db
from splent_framework.decorators.decorators import isolated_access_policies
from splent_framework.managers.migration_manager import SPLENT_MIGRATIONS_TABLE
from splent_framework.utils.app_loader import get_create_app_in_testing_mode


def _reset_db():
    """Drop every table of the test database and create the app's.
    Disables FK checks for MariaDB.

    The test database is shared: a product's tests and the neutral app of
    a feature's release gate, which loads a few features, run against the
    same one. Dropping only the app's own tables left the other apps'
    behind, with the rows their last test left, and those pointed at the
    ids the reset hands out again: a neutral app recreated ``user``, the
    user_profile row of the previous product run then named its new user
    1, and deleting that account failed on the foreign key. splent_migrations,
    which the app made when it started, stays.
    """
    db.session.remove()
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
