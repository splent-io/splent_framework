"""
Tests for splent_framework.configuration.default_config

Covers:
- _build_db_uri(): URI construction from env vars
- db_port(): MARIADB_PORT, 3306 by default
- DevelopmentConfig: DEBUG=True, picks MARIADB_DATABASE
- TestingConfig: TESTING=True, picks MARIADB_TEST_DATABASE
- ProductionConfig: DEBUG=False, picks MARIADB_DATABASE
- Config base: SECRET_KEY, static class attributes
"""

import pytest
from splent_framework.configuration.default_config import (
    _build_db_uri,
    db_port,
    Config,
    DevelopmentConfig,
    TestingConfig,
    ProductionConfig,
)


@pytest.fixture(autouse=True)
def _no_port_from_the_environment(monkeypatch):
    # The suite also runs in a product's web container, whose environment
    # may name a port. Every test here starts from the default.
    monkeypatch.delenv("MARIADB_PORT", raising=False)


class TestBuildDbUri:
    def test_uses_env_vars(self, monkeypatch):
        monkeypatch.setenv("MARIADB_USER", "myuser")
        monkeypatch.setenv("MARIADB_PASSWORD", "mypass")
        monkeypatch.setenv("MARIADB_HOSTNAME", "myhost")
        monkeypatch.setenv("MY_DB", "mydb")

        uri = _build_db_uri("MY_DB", "fallback_db")

        assert uri == "mysql+pymysql://myuser:mypass@myhost:3306/mydb"

    def test_falls_back_to_default_when_env_missing(self, monkeypatch):
        monkeypatch.delenv("MARIADB_USER", raising=False)
        monkeypatch.delenv("MARIADB_PASSWORD", raising=False)
        monkeypatch.delenv("MARIADB_HOSTNAME", raising=False)
        monkeypatch.delenv("MISSING_DB_VAR", raising=False)

        uri = _build_db_uri("MISSING_DB_VAR", "fallback_db")

        assert "fallback_db" in uri
        assert "mysql+pymysql://" in uri

    def test_hostname_used_in_uri(self, monkeypatch):
        monkeypatch.setenv("MARIADB_HOSTNAME", "db.internal")
        monkeypatch.setenv("TEST_DB", "mydb")

        uri = _build_db_uri("TEST_DB", "x")

        assert "db.internal:3306" in uri

    def test_database_name_at_end_of_uri(self, monkeypatch):
        monkeypatch.setenv("MY_DB_NAME", "orders_db")

        uri = _build_db_uri("MY_DB_NAME", "fallback")

        assert uri.endswith("/orders_db")

    def test_different_db_env_vars_produce_different_uris(self, monkeypatch):
        monkeypatch.setenv("DB_ONE", "db_one")
        monkeypatch.setenv("DB_TWO", "db_two")

        assert _build_db_uri("DB_ONE", "x") != _build_db_uri("DB_TWO", "x")


class TestDbPort:
    """MARIADB_PORT reaches every URI the config classes build."""

    def test_defaults_to_3306(self):
        assert db_port() == 3306

    @pytest.mark.parametrize("raw", ["", "   "])
    def test_blank_is_the_default(self, monkeypatch, raw):
        monkeypatch.setenv("MARIADB_PORT", raw)
        assert db_port() == 3306

    def test_reads_the_variable(self, monkeypatch):
        monkeypatch.setenv("MARIADB_PORT", " 3307 ")
        assert db_port() == 3307

    @pytest.mark.parametrize("raw", ["abc", "33o6", "-1", "0", "65536", "3306.0"])
    def test_refuses_what_is_not_a_port(self, monkeypatch, raw):
        monkeypatch.setenv("MARIADB_PORT", raw)
        with pytest.raises(ValueError, match="MARIADB_PORT"):
            db_port()

    def test_in_the_uri(self, monkeypatch):
        from sqlalchemy.engine import make_url

        monkeypatch.setenv("MARIADB_HOSTNAME", "db")
        monkeypatch.setenv("MARIADB_PORT", "3307")
        monkeypatch.setenv("MY_DB", "mydb")

        url = make_url(_build_db_uri("MY_DB", "x"))

        assert (url.host, url.port, url.database) == ("db", 3307, "mydb")

    @pytest.mark.parametrize(
        "config_class, database_env",
        [
            (DevelopmentConfig, "MARIADB_DATABASE"),
            (TestingConfig, "MARIADB_TEST_DATABASE"),
            (ProductionConfig, "MARIADB_DATABASE"),
        ],
    )
    def test_every_config_class(self, monkeypatch, config_class, database_env):
        from sqlalchemy.engine import make_url

        monkeypatch.setenv("SECRET_KEY", "k" * 48)
        monkeypatch.setenv("MARIADB_PORT", "3317")
        monkeypatch.setenv(database_env, "some_db")

        url = make_url(config_class().SQLALCHEMY_DATABASE_URI)

        assert (url.port, url.database) == (3317, "some_db")


class TestConfig:
    def test_has_secret_key(self):
        assert Config.SECRET_KEY is not None
        assert len(Config.SECRET_KEY) > 0

    def test_track_modifications_disabled(self):
        assert Config.SQLALCHEMY_TRACK_MODIFICATIONS is False

    def test_session_type_not_in_base_config(self):
        assert not hasattr(Config, "SESSION_TYPE")

    def test_templates_auto_reload(self):
        assert Config.TEMPLATES_AUTO_RELOAD is True


class TestDevelopmentConfig:
    def test_debug_is_true(self):
        assert DevelopmentConfig.DEBUG is True

    def test_database_uri_present(self, monkeypatch):
        monkeypatch.setenv("MARIADB_DATABASE", "dev_db")
        cfg = DevelopmentConfig()
        assert "dev_db" in cfg.SQLALCHEMY_DATABASE_URI

    def test_database_uri_uses_mariadb_database_not_test(self, monkeypatch):
        monkeypatch.setenv("MARIADB_DATABASE", "prod_like_db")
        monkeypatch.setenv("MARIADB_TEST_DATABASE", "test_db")
        cfg = DevelopmentConfig()
        assert "prod_like_db" in cfg.SQLALCHEMY_DATABASE_URI
        assert "test_db" not in cfg.SQLALCHEMY_DATABASE_URI


class TestTestingConfig:
    def test_testing_is_true(self):
        assert TestingConfig.TESTING is True

    def test_csrf_disabled(self):
        assert TestingConfig.WTF_CSRF_ENABLED is False

    def test_uses_test_database(self, monkeypatch):
        monkeypatch.setenv("MARIADB_TEST_DATABASE", "my_test_db")
        cfg = TestingConfig()
        assert "my_test_db" in cfg.SQLALCHEMY_DATABASE_URI

    def test_does_not_use_production_database(self, monkeypatch):
        monkeypatch.setenv("MARIADB_DATABASE", "prod_db")
        monkeypatch.setenv("MARIADB_TEST_DATABASE", "test_db")
        cfg = TestingConfig()
        assert "prod_db" not in cfg.SQLALCHEMY_DATABASE_URI

    def test_session_type_not_in_testing_config(self):
        # SESSION_TYPE comes from a session feature, never from the profile.
        cfg = TestingConfig()
        assert not hasattr(cfg, "SESSION_TYPE")
        assert not hasattr(cfg, "SESSION_FILE_DIR")


class TestProductionConfig:
    def test_debug_is_false(self):
        assert ProductionConfig.DEBUG is False

    def test_raises_without_secret_key(self, monkeypatch):
        monkeypatch.delenv("SECRET_KEY", raising=False)
        with pytest.raises(RuntimeError, match="SECRET_KEY"):
            ProductionConfig()

    def test_database_uri_present(self, monkeypatch):
        monkeypatch.setenv("SECRET_KEY", "a-real-secret")
        monkeypatch.setenv("MARIADB_DATABASE", "prod_db")
        cfg = ProductionConfig()
        assert "prod_db" in cfg.SQLALCHEMY_DATABASE_URI

    def test_uses_mariadb_database_not_test(self, monkeypatch):
        monkeypatch.setenv("SECRET_KEY", "a-real-secret")
        monkeypatch.setenv("MARIADB_DATABASE", "prod_db")
        monkeypatch.setenv("MARIADB_TEST_DATABASE", "test_db")
        cfg = ProductionConfig()
        assert "test_db" not in cfg.SQLALCHEMY_DATABASE_URI


class TestLocales:
    """What language a product speaks is configuration of the product.

    LocaleManager has always read these two keys from app.config, and until
    now nothing put them there, so BABEL_DEFAULT_LOCALE=es in a product's
    .env changed nothing and every product answered in English.
    """

    def test_the_default_locale_comes_from_the_environment(self, monkeypatch):
        monkeypatch.setenv("BABEL_DEFAULT_LOCALE", "es")
        assert Config().BABEL_DEFAULT_LOCALE == "es"

    def test_english_when_the_product_says_nothing(self, monkeypatch):
        monkeypatch.delenv("BABEL_DEFAULT_LOCALE", raising=False)
        monkeypatch.delenv("BABEL_SUPPORTED_LOCALES", raising=False)
        cfg = Config()
        assert cfg.BABEL_DEFAULT_LOCALE == "en"
        assert cfg.BABEL_SUPPORTED_LOCALES == ["en"]

    def test_the_supported_list_keeps_the_order_it_was_written_in(self, monkeypatch):
        """A switcher renders them in this order, and the first is what a
        reader who asked for nothing gets."""
        monkeypatch.setenv("BABEL_DEFAULT_LOCALE", "es")
        monkeypatch.setenv("BABEL_SUPPORTED_LOCALES", "es, en")
        assert Config().BABEL_SUPPORTED_LOCALES == ["es", "en"]

    def test_the_default_is_always_among_the_supported_ones(self, monkeypatch):
        """A product that names a default and forgets the list still works."""
        monkeypatch.setenv("BABEL_DEFAULT_LOCALE", "es")
        monkeypatch.setenv("BABEL_SUPPORTED_LOCALES", "en")
        assert Config().BABEL_SUPPORTED_LOCALES == ["es", "en"]

    def test_an_empty_list_falls_back_to_the_default_alone(self, monkeypatch):
        monkeypatch.setenv("BABEL_DEFAULT_LOCALE", "es")
        monkeypatch.setenv("BABEL_SUPPORTED_LOCALES", "  ,  ")
        assert Config().BABEL_SUPPORTED_LOCALES == ["es"]


class TestCredentialsInTheUri:
    """A password is text the operator chose, not part of the URI syntax."""

    @pytest.mark.parametrize(
        "password", ["p@ss/w#rd", "Ab3@xY9", "ab%41cd", "a:b?c d+e&f=g"]
    )
    def test_password_with_reserved_characters_round_trips(self, monkeypatch, password):
        from sqlalchemy.engine import make_url

        monkeypatch.setenv("MARIADB_USER", "us@er:x")
        monkeypatch.setenv("MARIADB_PASSWORD", password)
        monkeypatch.setenv("MARIADB_HOSTNAME", "db")
        monkeypatch.setenv("MY_DB", "prod_db")

        uri = _build_db_uri("MY_DB", "x")

        assert isinstance(uri, str)
        url = make_url(uri)
        assert url.username == "us@er:x"
        assert url.password == password
        assert url.host == "db"
        assert url.port == 3306
        assert url.database == "prod_db"
        assert password not in uri.split("@")[-1]


class TestProductionSecretKey:
    @pytest.mark.parametrize(
        "value",
        ["", "   ", "<SET>", " <SET> ", "dev_test_key_1234567890abcdefghijklmnopqrstu"],
    )
    def test_rejects_placeholder_secrets(self, monkeypatch, value):
        monkeypatch.setenv("SECRET_KEY", value)
        with pytest.raises(RuntimeError, match="SECRET_KEY"):
            ProductionConfig()

    def test_a_short_key_only_warns(self, monkeypatch, caplog):
        monkeypatch.setenv("SECRET_KEY", "a-real-secret")
        with caplog.at_level("WARNING"):
            cfg = ProductionConfig()
        assert cfg.SECRET_KEY == "a-real-secret"
        assert "SECRET_KEY" in caplog.text

    def test_a_long_key_is_taken_as_is_and_quietly(self, monkeypatch, caplog):
        key = "k" * 48
        monkeypatch.setenv("SECRET_KEY", key)
        with caplog.at_level("WARNING"):
            cfg = ProductionConfig()
        assert cfg.SECRET_KEY == key
        assert "SECRET_KEY" not in caplog.text


class TestLocaleEdgeCases:
    @pytest.mark.parametrize("value", ["", "   "])
    def test_blank_default_locale_means_en(self, monkeypatch, value):
        monkeypatch.setenv("BABEL_DEFAULT_LOCALE", value)
        monkeypatch.delenv("BABEL_SUPPORTED_LOCALES", raising=False)
        cfg = Config()
        assert cfg.BABEL_DEFAULT_LOCALE == "en"
        assert cfg.BABEL_SUPPORTED_LOCALES == ["en"]

    @pytest.mark.parametrize(
        "value", ["1", "true", "yes", "on", "TRUE", "Yes", "On", "  true  ", " 1\n"]
    )
    def test_negotiate_from_header_accepts_the_documented_spellings(
        self, monkeypatch, value
    ):
        monkeypatch.setenv("BABEL_NEGOTIATE_FROM_HEADER", value)
        assert Config().BABEL_NEGOTIATE_FROM_HEADER is True

    @pytest.mark.parametrize(
        "value", [None, "", "0", "false", "no", "off", "FALSE", "nope", "2"]
    )
    def test_negotiate_from_header_is_off_otherwise(self, monkeypatch, value):
        if value is None:
            monkeypatch.delenv("BABEL_NEGOTIATE_FROM_HEADER", raising=False)
        else:
            monkeypatch.setenv("BABEL_NEGOTIATE_FROM_HEADER", value)
        assert Config().BABEL_NEGOTIATE_FROM_HEADER is False
