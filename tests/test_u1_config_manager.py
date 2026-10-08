"""ConfigManager with a real product package on sys.path.

Every other test points SPLENT_APP at a product that does not exist, so
only the fallback was covered. A product's config.py whose own import
fails was mistaken for a missing one: the framework defaults loaded with a
'No product config.py found' warning, and in production the site ran on
insecure defaults.
"""

import sys
import textwrap
import uuid

import pytest
from flask import Flask

from splent_framework.managers.config_manager import ConfigManager


@pytest.fixture
def make_product(tmp_path, monkeypatch):
    """Write a product package with the given config.py and return its name."""

    def _make(config_source=None):
        name = f"u1_product_{uuid.uuid4().hex[:8]}"
        pkg = tmp_path / name
        pkg.mkdir()
        (pkg / "__init__.py").write_text("")
        if config_source is not None:
            (pkg / "config.py").write_text(textwrap.dedent(config_source))
        monkeypatch.syspath_prepend(str(tmp_path))
        monkeypatch.setenv("SPLENT_APP", name)
        yield_names.append(name)
        return name

    yield_names = []
    yield _make
    for name in yield_names:
        for mod in [m for m in sys.modules if m == name or m.startswith(name + ".")]:
            sys.modules.pop(mod, None)


PRODUCT_CONFIG = """
from splent_framework.configuration.default_config import (
    DevelopmentConfig as _Dev,
    TestingConfig as _Test,
)


class DevelopmentConfig(_Dev):
    PRODUCT_MARKER = "from the product"
    SESSION_COOKIE_SECURE = True


class TestingConfig(_Test):
    PRODUCT_MARKER = "testing product"
"""


def test_product_config_module_is_loaded_and_traced(make_product):
    name = make_product(PRODUCT_CONFIG)
    app = Flask(__name__)

    ConfigManager.init_app(app, "development")

    assert app.config["PRODUCT_MARKER"] == "from the product"
    assert app.config["SESSION_COOKIE_SECURE"] is True
    assert app.config["DEBUG"] is True
    trace = app.extensions["splent_config_trace"]
    assert trace["PRODUCT_MARKER"]["source"] == f"product ({name})"
    assert trace["PRODUCT_MARKER"]["value"] == "from the product"


def test_a_config_that_fails_to_import_is_not_mistaken_for_a_missing_one(
    make_product,
):
    name = make_product(
        """
        import missing_dependency_u1_xyz  # noqa: F401

        from splent_framework.configuration.default_config import DevelopmentConfig
        """
    )
    app = Flask(__name__)

    with pytest.raises(RuntimeError) as excinfo:
        ConfigManager.init_app(app, "development")

    message = str(excinfo.value)
    assert "missing_dependency_u1_xyz" in message
    assert f"{name}.config" in message
    assert isinstance(excinfo.value.__cause__, ModuleNotFoundError)
    assert "PRODUCT_MARKER" not in app.config


def test_a_product_without_config_falls_back_and_says_so(make_product):
    make_product(None)
    app = Flask(__name__)

    ConfigManager.init_app(app, "development")

    assert app.config["DEBUG"] is True
    trace = app.extensions["splent_config_trace"]
    assert trace["SECRET_KEY"]["source"] == "framework default"


def test_a_missing_product_package_still_falls_back(monkeypatch):
    monkeypatch.setenv("SPLENT_APP", "nonexistent_product_xyz")
    app = Flask(__name__)

    ConfigManager.init_app(app, "testing")

    assert app.config["TESTING"] is True
    trace = app.extensions["splent_config_trace"]
    assert trace["TESTING"]["source"] == "framework default"


def test_missing_class_names_the_module_actually_searched(monkeypatch, make_product):
    monkeypatch.setenv("SPLENT_APP", "nonexistent_product_xyz")
    with pytest.raises(RuntimeError) as excinfo:
        ConfigManager.init_app(Flask(__name__), "unknown_env")
    assert "splent_framework.configuration.default_config" in str(excinfo.value)
    assert "nonexistent_product_xyz.config" not in str(excinfo.value)

    name = make_product(PRODUCT_CONFIG)
    with pytest.raises(RuntimeError) as excinfo:
        ConfigManager.init_app(Flask(__name__), "unknown_env")
    assert f"{name}.config" in str(excinfo.value)
