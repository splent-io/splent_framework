"""LoggingManager: the product's configure_logging, and the default.

The default path added a file handler (and, in debug, a console handler on
top of Flask's own) to the shared app.logger on every create_app, so lines
were printed two or three times and file descriptors leaked.
"""

import logging
import sys
import textwrap
import uuid

import pytest
from flask import Flask
from flask.logging import default_handler
from logging.handlers import RotatingFileHandler

from splent_framework.managers.logging_manager import LoggingManager


@pytest.fixture
def import_name():
    name = f"u1_logging_{uuid.uuid4().hex[:8]}"
    yield name
    logger = logging.getLogger(name)
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        if handler is not default_handler:
            handler.close()


@pytest.fixture
def no_product(monkeypatch):
    monkeypatch.setenv("SPLENT_APP", "nonexistent_product_xyz")


@pytest.fixture
def make_product(tmp_path, monkeypatch):
    created = []

    def _make(logging_source):
        name = f"u1_logprod_{uuid.uuid4().hex[:8]}"
        pkg = tmp_path / name
        pkg.mkdir()
        (pkg / "__init__.py").write_text("")
        (pkg / "logging.py").write_text(textwrap.dedent(logging_source))
        monkeypatch.syspath_prepend(str(tmp_path))
        monkeypatch.setenv("SPLENT_APP", name)
        created.append(name)
        return name

    yield _make
    for name in created:
        for mod in [m for m in sys.modules if m == name or m.startswith(name + ".")]:
            sys.modules.pop(mod, None)


def _app(import_name, tmp_path, debug=False):
    app = Flask(import_name)
    app.config["LOG_FILE"] = str(tmp_path / "app.log")
    app.debug = debug
    return app


def test_product_configure_logging_replaces_the_default(
    make_product, import_name, tmp_path
):
    make_product(
        """
        def configure_logging(app):
            app.extensions["configured_by_product"] = True
        """
    )
    app = _app(import_name, tmp_path)

    LoggingManager(app).setup_logging()

    assert app.extensions["configured_by_product"] is True
    assert not any(isinstance(h, RotatingFileHandler) for h in app.logger.handlers)


def test_a_product_logging_module_that_fails_to_import_is_reported(
    make_product, import_name, tmp_path
):
    make_product("import missing_logging_dep_u1_xyz  # noqa: F401\n")
    app = _app(import_name, tmp_path)

    with pytest.raises(RuntimeError, match="missing_logging_dep_u1_xyz"):
        LoggingManager(app)


def test_log_file_handler_takes_errors_only(no_product, import_name, tmp_path):
    app = _app(import_name, tmp_path)

    LoggingManager(app).setup_logging()

    files = [h for h in app.logger.handlers if isinstance(h, RotatingFileHandler)]
    assert len(files) == 1
    assert files[0].level == logging.ERROR
    assert files[0].baseFilename == str(tmp_path / "app.log")
    assert app.logger.level == logging.INFO


def test_debug_adds_one_console_handler_instead_of_flasks(
    no_product, import_name, tmp_path
):
    app = _app(import_name, tmp_path, debug=True)
    # Flask attaches its default_handler when no handler above the app's
    # logger takes the record; under pytest the capture handler does, so
    # attach it here as a plain run would.
    app.logger.addHandler(default_handler)

    LoggingManager(app).setup_logging()

    consoles = [h for h in app.logger.handlers if type(h) is logging.StreamHandler]
    assert len(consoles) == 1
    assert consoles[0] is not default_handler
    assert consoles[0].level == logging.INFO


def test_handlers_are_not_duplicated(no_product, import_name, tmp_path):
    first = _app(import_name, tmp_path, debug=True)
    LoggingManager(first).setup_logging()
    count = len(first.logger.handlers)

    # A second app with the same import name shares the same logger.
    second = _app(import_name, tmp_path, debug=True)
    LoggingManager(second).setup_logging()
    LoggingManager(second).setup_logging()

    assert second.logger is first.logger
    assert len(second.logger.handlers) == count == 2


def test_a_different_log_file_still_gets_its_handler(no_product, import_name, tmp_path):
    first = _app(import_name, tmp_path)
    LoggingManager(first).setup_logging()

    second = _app(import_name, tmp_path)
    second.config["LOG_FILE"] = str(tmp_path / "other.log")
    LoggingManager(second).setup_logging()

    files = sorted(
        h.baseFilename
        for h in second.logger.handlers
        if isinstance(h, RotatingFileHandler)
    )
    assert files == sorted([str(tmp_path / "app.log"), str(tmp_path / "other.log")])
