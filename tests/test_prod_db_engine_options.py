"""Pooled database connections survive a database restart and an idle night.

The production rehearsal of the marketplace restarted MariaDB and got one 500
per gunicorn worker, each worker's first request failing with "Lost
connection to MySQL server during query". The same happens to a worker that
sits idle longer than MariaDB's wait_timeout (eight hours). The base config
now pings a connection as it leaves the pool and recycles connections well
before the server drops them.
"""

import pytest
from flask import Flask
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from splent_framework.configuration.default_config import (
    DEFAULT_ENGINE_OPTIONS,
    Config,
    DevelopmentConfig,
    ProductionConfig,
    TestingConfig,
)

MARIADB_WAIT_TIMEOUT = 28800


@pytest.fixture(autouse=True)
def _production_key(monkeypatch):
    monkeypatch.setenv("SECRET_KEY", "k" * 48)
    monkeypatch.delenv("MAX_CONTENT_LENGTH", raising=False)


@pytest.mark.parametrize(
    "config_class", [DevelopmentConfig, TestingConfig, ProductionConfig]
)
def test_every_profile_pings_and_recycles_below_wait_timeout(config_class):
    options = config_class().SQLALCHEMY_ENGINE_OPTIONS
    assert options["pool_pre_ping"] is True
    assert 0 < options["pool_recycle"] < MARIADB_WAIT_TIMEOUT


def test_a_product_overrides_the_options_in_its_config():
    class ProductProd(ProductionConfig):
        SQLALCHEMY_ENGINE_OPTIONS = {
            **ProductionConfig.SQLALCHEMY_ENGINE_OPTIONS,
            "pool_recycle": 600,
            "pool_size": 20,
        }

    options = ProductProd().SQLALCHEMY_ENGINE_OPTIONS
    assert options == {"pool_pre_ping": True, "pool_recycle": 600, "pool_size": 20}


def test_editing_one_apps_options_leaves_the_default_alone():
    options = Config().SQLALCHEMY_ENGINE_OPTIONS
    options["pool_recycle"] = 1
    assert DEFAULT_ENGINE_OPTIONS["pool_recycle"] == 3600
    assert Config().SQLALCHEMY_ENGINE_OPTIONS["pool_recycle"] == 3600


def _app(tmp_path, engine_options):
    app = Flask(__name__)
    app.config["SQLALCHEMY_DATABASE_URI"] = f"sqlite:///{tmp_path / 'pool.db'}"
    app.config["SQLALCHEMY_ENGINE_OPTIONS"] = engine_options
    db = SQLAlchemy(app)
    return app, db


def _kill_the_pooled_connection(engine):
    """What a database restart does to a connection waiting in the pool.

    The connection goes back to the pool looking healthy, and the server
    side of it is then gone. Closing the DBAPI connection under the pool
    reproduces that without a server to restart.
    """
    connection = engine.connect()
    dbapi_connection = connection.connection.dbapi_connection
    connection.close()
    dbapi_connection.close()


def test_the_config_reaches_the_engine(tmp_path):
    app, db = _app(tmp_path, Config().SQLALCHEMY_ENGINE_OPTIONS)
    with app.app_context():
        pool = db.engine.pool
        assert pool._pre_ping is True
        assert pool._recycle == 3600


def test_a_stale_connection_is_replaced_instead_of_failing_the_request(tmp_path):
    app, db = _app(tmp_path, Config().SQLALCHEMY_ENGINE_OPTIONS)
    with app.app_context():
        engine = db.engine
        _kill_the_pooled_connection(engine)

        with engine.connect() as connection:
            assert connection.execute(text("SELECT 1")).scalar() == 1


def test_without_the_ping_the_same_stale_connection_fails(tmp_path):
    """The control: what every worker answered before the default existed."""
    app, db = _app(tmp_path, {})
    with app.app_context():
        engine = db.engine
        _kill_the_pooled_connection(engine)

        with pytest.raises(DBAPIError):
            with engine.connect() as connection:
                connection.execute(text("SELECT 1"))
