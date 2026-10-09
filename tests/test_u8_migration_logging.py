"""A migration's error reaches splent db:upgrade.

Alembic's env.py applies alembic.ini with logging.config.fileConfig, which by
default disables every logger that already exists. flask_migrate reports a
migration's RuntimeError through its own logger, so that logger going silent
left db:upgrade saying only that the migration failed.
"""

import logging

from splent_framework.migrations import feature_env

INI = """
[loggers]
keys = root,sqlalchemy,alembic

[handlers]
keys = console

[formatters]
keys = generic

[logger_root]
level = WARN
handlers = console
qualname =

[logger_sqlalchemy]
level = WARN
handlers =
qualname = sqlalchemy.engine

[logger_alembic]
level = INFO
handlers =
qualname = alembic

[handler_console]
class = StreamHandler
args = (sys.stderr,)
level = NOTSET
formatter = generic

[formatter_generic]
format = %(levelname)-5.5s [%(name)s] %(message)s
"""


def test_applying_alembic_ini_keeps_existing_loggers_enabled(tmp_path):
    ini = tmp_path / "alembic.ini"
    ini.write_text(INI)
    reporter = logging.getLogger("flask_migrate")
    reporter.disabled = False
    feature_env.configure_migration_logging(str(ini))
    assert reporter.disabled is False


def test_no_ini_means_no_logging_change():
    feature_env.configure_migration_logging(None)
