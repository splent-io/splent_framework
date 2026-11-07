"""splent_migrations is created by whatever reads or writes it, not by
building the app, so an app builds while its database is down."""

import contextlib

import pytest
from flask import Flask
from sqlalchemy.engine import Engine

import splent_framework.managers.migration_manager as mm
from splent_framework.utils.path_utils import PathUtils


def test_building_the_app_does_not_reach_the_database(tmp_path, monkeypatch):
    def reached(*args, **kwargs):
        raise AssertionError("the database was reached")

    monkeypatch.setattr(Engine, "connect", reached)
    monkeypatch.setattr(Engine, "begin", reached)
    monkeypatch.setattr(PathUtils, "get_migrations_dir", lambda: str(tmp_path))
    app = Flask(__name__)
    app.config["SQLALCHEMY_DATABASE_URI"] = "mysql+pymysql://u:p@db.invalid/x"

    manager = mm.MigrationManager(app)

    assert manager.migrate is not None


class _Connection:
    def __init__(self, log):
        self.log = log

    def execute(self, statement, params=None):
        self.log.append(str(statement).split()[0].upper())

        class Rows:
            def fetchall(self):
                return []

        return Rows()


@pytest.fixture
def statements(monkeypatch):
    log = []

    class Engine_:
        @contextlib.contextmanager
        def begin(self):
            yield _Connection(log)

    class Db:
        engine = Engine_()

    monkeypatch.setattr(mm, "db", Db())
    return log


@pytest.mark.parametrize(
    "use",
    [
        lambda app: mm.MigrationManager.get_all_status(app),
        lambda app: mm.MigrationManager.update_feature_status(app, "f", "r1"),
        lambda app: mm.MigrationManager.delete_feature_status(app, "f"),
    ],
    ids=["read", "write", "delete"],
)
def test_each_use_creates_the_table_first(statements, use):
    use(Flask(__name__))
    assert statements[0] == "CREATE"
    assert len(statements) == 2
