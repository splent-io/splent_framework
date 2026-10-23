"""default < product < environment, from the product's config.py to a feature.

The features load after the product's config, so a feature's inject_config
replaced whatever the product's config.py had chosen for the same key, and
the trace said "product" for every key the product's class inherited from
the framework. Now only the keys the product's classes set themselves are
the product's, they beat a feature's default, and a variable in the
environment beats them both.
"""

import sys
import textwrap
import types
import uuid

import pytest
from flask import Flask

from splent_framework.configuration import layers
from splent_framework.configuration.default_config import (
    DevelopmentConfig,
    ProductionConfig,
)
from splent_framework.managers.config_manager import ConfigManager
from splent_framework.managers.feature_loader import FeatureIntegrator


class TestProductDeclaredKeys:
    def test_only_what_the_product_class_sets(self):
        class Product(DevelopmentConfig):
            SITE_NAME = "Shop"

        keys = layers.product_declared_keys(Product, Product())
        assert keys == {"SITE_NAME"}

    def test_a_parent_class_of_the_product_counts_too(self):
        class Base(DevelopmentConfig):
            SITE_NAME = "Shop"

        class Product(Base):
            DEBUG_TB = False

        assert layers.product_declared_keys(Product, Product()) == {
            "SITE_NAME",
            "DEBUG_TB",
        }

    def test_what_its_init_changes_counts_and_what_the_framework_fills_does_not(
        self, monkeypatch
    ):
        monkeypatch.delenv("TIMEZONE", raising=False)

        class Product(DevelopmentConfig):
            def __init__(self):
                super().__init__()
                self.TIMEZONE = "UTC"
                self.BABEL_DEFAULT_LOCALE = self.BABEL_DEFAULT_LOCALE

        keys = layers.product_declared_keys(Product, Product())
        assert "TIMEZONE" in keys
        assert "BABEL_DEFAULT_LOCALE" not in keys
        assert "SQLALCHEMY_DATABASE_URI" not in keys

    def test_a_product_whose_base_cannot_be_built_alone(self, monkeypatch):
        monkeypatch.setenv("SECRET_KEY", "k" * 48)

        class Product(ProductionConfig):
            def __init__(self):
                self.SECRET_KEY = "s" * 48

        instance = Product()
        monkeypatch.delenv("SECRET_KEY")
        assert "SECRET_KEY" in layers.product_declared_keys(Product, instance)

    def test_a_config_that_does_not_inherit_from_the_framework(self):
        class Standalone:
            SITE_NAME = "Shop"

        assert layers.product_declared_keys(Standalone, Standalone()) == {"SITE_NAME"}


@pytest.fixture
def product(tmp_path, monkeypatch):
    name = f"layers_product_{uuid.uuid4().hex[:8]}"
    pkg = tmp_path / name
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    (pkg / "config.py").write_text(
        textwrap.dedent(
            """
        from splent_framework.configuration.default_config import (
            DevelopmentConfig as _Dev,
        )


        class DevelopmentConfig(_Dev):
            SHOP_PAGE_SIZE = 50
            SHOP_TITLE = "Our shop"
        """
        )
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setenv("SPLENT_APP", name)
    for key in ("SHOP_PAGE_SIZE", "SHOP_TITLE", "SHOP_CURRENCY"):
        monkeypatch.delenv(key, raising=False)
    yield name
    for mod in [m for m in sys.modules if m == name or m.startswith(name + ".")]:
        sys.modules.pop(mod, None)


def _feature(name, inject):
    package = types.ModuleType(name)
    package.__path__ = []
    config = types.ModuleType(f"{name}.config")
    config.inject_config = inject
    sys.modules[name] = package
    sys.modules[f"{name}.config"] = config
    return name


@pytest.fixture(autouse=True)
def _clean_features():
    yield
    for name in list(sys.modules):
        if name.startswith("layers_feature_"):
            del sys.modules[name]


def _shop_feature(app):
    import os

    app.config.update(
        {
            "SHOP_PAGE_SIZE": int(os.getenv("SHOP_PAGE_SIZE", "20")),
            "SHOP_TITLE": os.getenv("SHOP_TITLE", "Shop"),
            "SHOP_CURRENCY": os.getenv("SHOP_CURRENCY", "EUR"),
        }
    )


def _boot():
    app = Flask(__name__)
    ConfigManager.init_app(app, "development")
    FeatureIntegrator(app, strict=False)._inject_config(
        _feature("layers_feature_shop", _shop_feature)
    )
    return app, app.extensions["splent_config_trace"]


def test_the_product_beats_the_feature_default(product):
    app, trace = _boot()

    assert app.config["SHOP_PAGE_SIZE"] == 50
    assert app.config["SHOP_TITLE"] == "Our shop"
    assert trace["SHOP_PAGE_SIZE"]["action"] == "kept"
    assert trace["SHOP_PAGE_SIZE"]["layer"] == "product"
    assert trace["SHOP_PAGE_SIZE"]["overruled_value"] == 20
    # What the product says nothing about is the feature's.
    assert app.config["SHOP_CURRENCY"] == "EUR"
    assert trace["SHOP_CURRENCY"]["layer"] == "feature"


def test_the_environment_beats_the_product(product, monkeypatch):
    monkeypatch.setenv("SHOP_PAGE_SIZE", "10")
    monkeypatch.setenv("SHOP_CURRENCY", "USD")
    app, trace = _boot()

    assert app.config["SHOP_PAGE_SIZE"] == 10
    assert trace["SHOP_PAGE_SIZE"]["layer"] == "environment"
    assert trace["SHOP_PAGE_SIZE"]["prev_source"] == f"product ({product})"
    # Accepted, and marked as drift from what the product chose.
    assert trace["SHOP_PAGE_SIZE"]["drift"] is True
    assert trace["SHOP_PAGE_SIZE"]["overruled_source"] == f"product ({product})"
    assert trace["SHOP_PAGE_SIZE"]["overruled_value"] == 50
    assert "drift" not in trace["SHOP_CURRENCY"]
    assert app.config["SHOP_CURRENCY"] == "USD"
    assert trace["SHOP_CURRENCY"]["layer"] == "environment"
    # The key the environment left alone keeps the product's value.
    assert app.config["SHOP_TITLE"] == "Our shop"


def test_inherited_keys_are_traced_as_the_framework_s(product):
    app, trace = _boot()

    assert trace["SECRET_KEY"]["source"] == "framework default"
    assert trace["SECRET_KEY"]["layer"] == "framework"
    assert trace["SHOP_TITLE"]["source"] == f"product ({product})"
    assert app.extensions[layers.PRODUCT_VALUES] == {
        "SHOP_PAGE_SIZE": 50,
        "SHOP_TITLE": "Our shop",
    }


def test_a_later_feature_cannot_undo_the_product_either(product):
    app, _ = _boot()
    FeatureIntegrator(app, strict=False)._inject_config(
        _feature(
            "layers_feature_theme", lambda app: app.config.update(SHOP_TITLE="Theme")
        )
    )

    assert app.config["SHOP_TITLE"] == "Our shop"


def test_layer_of_reads_entries_without_a_layer():
    assert layers.layer_of({"source": "framework default"}) == "framework"
    assert layers.layer_of({"source": "product (shop)"}) == "product"
    assert layers.layer_of({"source": "operator environment"}) == "environment"
    assert layers.layer_of({"source": "splent_io.splent_feature_x"}) == "feature"
    assert layers.layer_of(None) is None


def test_a_framework_key_read_from_the_environment_says_so(product, monkeypatch):
    # The framework's config reads these from a variable of the same name;
    # the trace said "framework default" for an .env that chose rq.
    monkeypatch.setenv("TASKS_MODE", "rq")
    monkeypatch.setenv("TIMEZONE", "UTC")
    monkeypatch.delenv("BABEL_DEFAULT_LOCALE", raising=False)
    app, trace = _boot()

    assert app.config["TASKS_MODE"] == "rq"
    assert trace["TASKS_MODE"]["layer"] == "environment"
    assert trace["TASKS_MODE"]["source"] == "operator environment"
    assert trace["TIMEZONE"]["layer"] == "environment"
    assert trace["BABEL_DEFAULT_LOCALE"]["layer"] == "framework"


def test_the_product_s_init_after_the_environment_is_the_product_s(
    tmp_path, monkeypatch
):
    name = f"layers_product_{uuid.uuid4().hex[:8]}"
    pkg = tmp_path / name
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    (pkg / "config.py").write_text(
        textwrap.dedent(
            """
        from splent_framework.configuration.default_config import (
            DevelopmentConfig as _Dev,
        )


        class DevelopmentConfig(_Dev):
            TASKS_QUEUE = "shop"

            def __init__(self):
                super().__init__()
                self.TIMEZONE = "Atlantic/Canary"
        """
        )
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setenv("SPLENT_APP", name)
    monkeypatch.setenv("TIMEZONE", "UTC")
    monkeypatch.setenv("TASKS_QUEUE", "from_env")
    try:
        app = Flask(__name__)
        ConfigManager.init_app(app, "development")
    finally:
        sys.modules.pop(name, None)
        sys.modules.pop(f"{name}.config", None)
    trace = app.extensions["splent_config_trace"]

    # The product's __init__ wrote after the framework read the variable.
    assert app.config["TIMEZONE"] == "Atlantic/Canary"
    assert trace["TIMEZONE"]["layer"] == "product"
    # The variable won over the product's class attribute.
    assert app.config["TASKS_QUEUE"] == "from_env"
    assert trace["TASKS_QUEUE"]["layer"] == "environment"


def test_testing_runs_its_tasks_in_sync_whatever_the_environment(monkeypatch):
    from splent_framework.configuration.default_config import TestingConfig

    monkeypatch.setenv("TASKS_MODE", "rq")
    monkeypatch.delenv("SPLENT_APP", raising=False)
    app = Flask(__name__)
    ConfigManager.init_app(app, "testing")
    trace = app.extensions["splent_config_trace"]

    assert TestingConfig().TASKS_MODE == "sync"
    assert app.config["TASKS_MODE"] == "sync"
    assert trace["TASKS_MODE"]["layer"] == "framework"


def _product_with(tmp_path, monkeypatch, body: str) -> str:
    name = f"layers_product_{uuid.uuid4().hex[:8]}"
    pkg = tmp_path / name
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    (pkg / "config.py").write_text(
        "from splent_framework.configuration.default_config import (\n"
        "    DevelopmentConfig as _Dev,\n"
        ")\n\n\n" + textwrap.dedent(body)
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setenv("SPLENT_APP", name)
    return name


def _load(name):
    try:
        app = Flask(__name__)
        ConfigManager.init_app(app, "development")
    finally:
        sys.modules.pop(name, None)
        sys.modules.pop(f"{name}.config", None)
    return app, app.extensions["splent_config_trace"]


_LOCALE_KEYS = (
    "TIMEZONE",
    "BABEL_DEFAULT_LOCALE",
    "BABEL_SUPPORTED_LOCALES",
    "BABEL_NEGOTIATE_FROM_HEADER",
)


def test_the_product_s_timezone_and_languages_are_not_the_framework_s(
    tmp_path, monkeypatch
):
    # The framework set these on the instance in __init__, which hides a
    # class attribute: diversolab_app declared ["en", "es"] and got ["en"],
    # and the trace said the product had chosen it.
    for key in _LOCALE_KEYS:
        monkeypatch.delenv(key, raising=False)
    name = _product_with(
        tmp_path,
        monkeypatch,
        """
        class DevelopmentConfig(_Dev):
            TIMEZONE = "UTC"
            BABEL_DEFAULT_LOCALE = "es"
            BABEL_SUPPORTED_LOCALES = ["es", "en"]
            BABEL_NEGOTIATE_FROM_HEADER = True
        """,
    )
    app, trace = _load(name)

    assert app.config["TIMEZONE"] == "UTC"
    assert app.config["BABEL_DEFAULT_LOCALE"] == "es"
    assert app.config["BABEL_SUPPORTED_LOCALES"] == ["es", "en"]
    assert app.config["BABEL_NEGOTIATE_FROM_HEADER"] is True
    for key in _LOCALE_KEYS:
        assert trace[key]["layer"] == "product", key


def test_a_product_s_default_locale_is_among_its_supported_ones(tmp_path, monkeypatch):
    for key in _LOCALE_KEYS:
        monkeypatch.delenv(key, raising=False)
    name = _product_with(
        tmp_path,
        monkeypatch,
        """
        class DevelopmentConfig(_Dev):
            BABEL_DEFAULT_LOCALE = "es"
        """,
    )
    app, _ = _load(name)

    assert app.config["BABEL_SUPPORTED_LOCALES"] == ["es"]
    assert app.config["TIMEZONE"] == "Europe/Madrid"
    assert app.config["BABEL_NEGOTIATE_FROM_HEADER"] is False


def test_the_environment_still_beats_the_product_s_languages(tmp_path, monkeypatch):
    monkeypatch.setenv("TIMEZONE", "Atlantic/Canary")
    monkeypatch.setenv("BABEL_DEFAULT_LOCALE", "en")
    monkeypatch.setenv("BABEL_SUPPORTED_LOCALES", "en,fr")
    monkeypatch.setenv("BABEL_NEGOTIATE_FROM_HEADER", "no")
    name = _product_with(
        tmp_path,
        monkeypatch,
        """
        class DevelopmentConfig(_Dev):
            TIMEZONE = "UTC"
            BABEL_DEFAULT_LOCALE = "es"
            BABEL_SUPPORTED_LOCALES = ["es", "en"]
            BABEL_NEGOTIATE_FROM_HEADER = True
        """,
    )
    app, trace = _load(name)

    assert app.config["TIMEZONE"] == "Atlantic/Canary"
    assert app.config["BABEL_DEFAULT_LOCALE"] == "en"
    assert app.config["BABEL_SUPPORTED_LOCALES"] == ["en", "fr"]
    assert app.config["BABEL_NEGOTIATE_FROM_HEADER"] is False
    for key in _LOCALE_KEYS:
        assert trace[key]["layer"] == "environment", key


def test_the_environment_over_the_product_is_drift_to_the_end(tmp_path, monkeypatch):
    # The trace said only "operator environment, set", and the value the
    # product had chosen was nowhere (01 §5.2 P3 asks for it as drift).
    from splent_framework.app_factory import apply_operator_settings

    monkeypatch.setenv("TASKS_MODE", "thread")
    monkeypatch.setenv("MAX_CONTENT_LENGTH", "2M")
    monkeypatch.setenv("SESSION_COOKIE_SAMESITE", "lax")
    monkeypatch.delenv("TIMEZONE", raising=False)
    name = _product_with(
        tmp_path,
        monkeypatch,
        """
        class DevelopmentConfig(_Dev):
            TASKS_MODE = "rq"
            MAX_CONTENT_LENGTH = 1024
            SESSION_COOKIE_SAMESITE = "Strict"
            TIMEZONE = "UTC"
        """,
    )
    app, trace = _load(name)
    apply_operator_settings(app, "development")

    product = f"product ({name})"
    expected = {
        "TASKS_MODE": ("thread", "rq"),
        "MAX_CONTENT_LENGTH": (2 * 1024 * 1024, 1024),
        "SESSION_COOKIE_SAMESITE": ("Lax", "Strict"),
    }
    for key, (value, chosen) in expected.items():
        entry = trace[key]
        assert app.config[key] == value, key
        assert entry["layer"] == "environment", key
        assert entry["drift"] is True, key
        assert entry["overruled_source"] == product, key
        assert entry["overruled_value"] == chosen, key
        assert app.extensions[layers.PRODUCT_VALUES][key] == chosen, key
    # What the environment left alone is the product's, with no drift.
    assert trace["TIMEZONE"]["layer"] == "product"
    assert "drift" not in trace["TIMEZONE"]


def test_the_environment_that_agrees_with_the_product_is_no_drift(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("TASKS_MODE", "rq")
    name = _product_with(
        tmp_path,
        monkeypatch,
        """
        class DevelopmentConfig(_Dev):
            TASKS_MODE = "rq"
        """,
    )
    _, trace = _load(name)

    assert trace["TASKS_MODE"]["layer"] == "environment"
    assert "drift" not in trace["TASKS_MODE"]
