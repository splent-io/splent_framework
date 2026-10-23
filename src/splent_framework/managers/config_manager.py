import importlib
import logging
import os

from splent_framework.configuration.layers import (
    ENVIRONMENT,
    FRAMEWORK,
    MISSING,
    PRODUCT,
    PRODUCT_VALUES,
    drift,
    product_declared_keys,
    product_value,
)

logger = logging.getLogger(__name__)


# SPLENT_ENV is what the CLI and the entrypoints already agree on ("dev" in
# development, "prod" in every deploy artifact, "test" under the runner).
# The Flask config profile follows it, so a product never has to say which
# profile it wants: the environment it runs in already says so.
_PROFILE_BY_ENV = {
    "dev": "development",
    "development": "development",
    "prod": "production",
    "production": "production",
    "test": "testing",
    "testing": "testing",
}


def resolve_config_name(config_name: str | None = None) -> str:
    """The configuration profile to load.

    An explicit name wins, which keeps tests on ``testing`` and lets an
    entrypoint force ``production``. Without one, SPLENT_ENV decides, then
    FLASK_ENV, and development is the fallback. Before this the factory
    defaulted to ``development`` unconditionally, so gunicorn in a deploy
    ran DevelopmentConfig: DEBUG on and the framework's placeholder
    SECRET_KEY signing every session, CSRF token and reset link.
    """
    if config_name:
        return config_name
    for var in ("SPLENT_ENV", "FLASK_ENV"):
        value = os.getenv(var, "").strip().lower()
        if value in _PROFILE_BY_ENV:
            return _PROFILE_BY_ENV[value]
    return "development"


def import_product_module(splent_app: str, module: str):
    """Import ``<splent_app>.<module>``, or None when the product has none.

    Only the module itself (or the product package) being absent counts as
    "none". A ModuleNotFoundError raised by an import inside the module is
    a broken product, not a missing file: falling back to the framework
    defaults then would hide it, and in production run the site on the
    defaults (insecure cookies, no trusted proxies). That is re-raised as a
    RuntimeError naming the dependency that is missing.
    """
    qualified = f"{splent_app}.{module}"
    try:
        return importlib.import_module(qualified)
    except ModuleNotFoundError as exc:
        if exc.name in (splent_app, qualified):
            return None
        raise RuntimeError(
            f"Product module '{qualified}' exists but could not be imported "
            f"because it needs '{exc.name}', which is not installed."
        ) from exc


class ConfigManager:
    def __init__(self, app):
        self.app = app

    @classmethod
    def init_app(cls, app, config_name=None):
        """Factory method to initialize and load configuration."""
        manager = cls(app)
        manager.load_config(config_name)
        return manager

    def load_config(self, config_name: str | None = None) -> None:
        config_name = resolve_config_name(config_name)
        splent_app = os.getenv("SPLENT_APP", "splent_app")

        config_module = import_product_module(splent_app, "config")
        if config_module is None:
            from splent_framework.configuration import default_config as config_module

            logger.warning(
                "No product config.py found for '%s', using SPLENT default config.",
                splent_app,
            )
            source = "framework default"
        else:
            source = f"product ({splent_app})"

        config_class_name = f"{config_name.capitalize()}Config"
        config_class = getattr(config_module, config_class_name, None)

        if config_class is None:
            raise RuntimeError(
                f"Could not find class '{config_class_name}' in "
                f"'{config_module.__name__}'"
            )

        config_instance = config_class()

        # Combine instance attributes (set in __init__) with class-level uppercase attrs
        config_data = {k: v for k, v in config_instance.__dict__.items() if k.isupper()}
        for k in dir(config_instance):
            if k.isupper() and k not in config_data:
                config_data[k] = getattr(config_instance, k)

        self.app.config.from_mapping(config_data)

        # The keys the product's own classes set, as opposed to the ones
        # they inherit. Those beat a feature's default later on
        # (configuration/layers.py), so their values are kept aside: the
        # product's own, also when a variable replaced it.
        declared = (
            set()
            if source == "framework default"
            else product_declared_keys(config_class, config_instance)
        )
        from_env = getattr(config_instance, "environment_values", None) or {}

        def taken_from_env(key, value):
            return key in from_env and from_env[key] == value

        chosen = {}
        for key in declared:
            if key not in config_data:
                continue
            value = config_data[key]
            if taken_from_env(key, value):
                own = product_value(config_class, key)
                value = value if own is MISSING else own
            chosen[key] = value
        self.app.extensions[PRODUCT_VALUES] = chosen

        # Trace: mark every key with where it came from, the product's
        # config.py or the framework defaults it inherits or fell back to,
        # unless the framework's config took it from a variable of the
        # same name and nothing changed it after: then the environment,
        # marked as drift when it replaced what the product chose.
        trace = self.app.extensions.setdefault("splent_config_trace", {})
        for key, value in config_data.items():
            if taken_from_env(key, value):
                origin, layer = "operator environment", ENVIRONMENT
            elif key in declared:
                origin, layer = source, PRODUCT
            else:
                origin, layer = "framework default", FRAMEWORK
            entry = {
                "value": value,
                "source": origin,
                "layer": layer,
                "action": "set",
            }
            if layer == ENVIRONMENT and key in chosen and chosen[key] != value:
                entry = drift(entry, source, chosen[key])
            trace[key] = entry
