"""What makes a product's tests cheap: a fast password hash, a database of their own."""

import importlib

from werkzeug.security import check_password_hash, generate_password_hash


def test_the_fixtures_make_password_hashes_fast():
    from splent_framework.fixtures import fixtures

    importlib.reload(fixtures)

    assert generate_password_hash("secret").startswith("pbkdf2:sha256:1$")


def test_code_that_imported_the_function_by_name_hashes_fast_too():
    from werkzeug import security

    imported_before = security.generate_password_hash  # as `from ... import` binds it
    from splent_framework.fixtures import fixtures

    fixtures.fast_password_hashing()

    assert imported_before("x").startswith("pbkdf2:sha256:1$")


def test_a_real_hash_made_elsewhere_still_checks():
    real = (
        "scrypt:32768:8:1$"
        + generate_password_hash("x", method="scrypt").split("$", 1)[1]
    )

    assert check_password_hash(real, "x")


def test_the_tests_database_server_is_its_own_when_named(monkeypatch):
    from splent_framework.configuration.default_config import TestingConfig

    monkeypatch.setenv("MARIADB_HOSTNAME", "app_db")
    monkeypatch.setenv("MARIADB_TEST_HOSTNAME", "app_db_test")
    monkeypatch.setenv("MARIADB_TEST_DATABASE", "app_db_test")

    assert "@app_db_test:" in TestingConfig().SQLALCHEMY_DATABASE_URI


def test_without_it_the_tests_use_the_development_server(monkeypatch):
    from splent_framework.configuration.default_config import TestingConfig

    monkeypatch.setenv("MARIADB_HOSTNAME", "app_db")
    monkeypatch.delenv("MARIADB_TEST_HOSTNAME", raising=False)

    assert "@app_db:" in TestingConfig().SQLALCHEMY_DATABASE_URI
