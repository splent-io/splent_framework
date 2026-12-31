"""
SPLENT App Factory, the canonical way to create a SPLENT product application.

Usage in a product's __init__.py::

    from splent_framework import create_splent_app

    def create_app(config_name=None):
        return create_splent_app(__name__, config_name)

``config_name`` may be left out: the profile then follows SPLENT_ENV
(``prod`` loads ProductionConfig, ``test`` TestingConfig, anything else
DevelopmentConfig). Pass a name only to force one, as the tests do.

The factory initialises all framework subsystems in the correct order.
Products should not import individual managers. The factory handles them.
"""

import logging
import os

from flask import Flask

from splent_framework.managers.namespace_manager import NamespaceManager
from splent_framework.managers.config_manager import ConfigManager
from splent_framework.managers.migration_manager import MigrationManager
from splent_framework.managers.csrf_manager import CSRFManager
from splent_framework.managers.session_manager import SessionManager
from splent_framework.managers.logging_manager import LoggingManager
from splent_framework.managers.error_handler_manager import ErrorHandlerManager
from splent_framework.managers.jinja_manager import JinjaManager
from splent_framework.managers.locale_manager import LocaleManager
from splent_framework.managers.feature_manager import FeatureManager
from splent_framework.managers.proxy_manager import ProxyManager
from splent_framework.managers.cookie_security_manager import CookieSecurityManager
from splent_framework.managers.security_headers_manager import SecurityHeadersManager
from splent_framework.managers.static_cache_manager import StaticCacheManager
from splent_framework.managers.health_manager import HealthManager
from splent_framework.managers.schedule_manager import ScheduleManager
from splent_framework.managers.task_manager import TaskManager
from splent_framework.managers.config_manager import resolve_config_name
from splent_framework.configuration.default_config import operator_settings
from splent_framework.configuration.product_environment import apply_product_config
from splent_framework.configuration.layers import ENVIRONMENT, carry_drift
from splent_framework.api import init_app as init_api
from splent_framework.instances.front import init_front
from splent_framework.instances.settings import move_data, move_sessions
from splent_framework.keys import init_app as init_keys
from splent_framework.sitemap import init_app as init_sitemap
from splent_framework.storage import init_app as init_storage
from splent_framework.ui import init_app as init_ui

logger = logging.getLogger(__name__)


def apply_operator_settings(app, config_name: str | None = None) -> None:
    """Apply the operator's environment again, after the features loaded.

    A feature's inject_config runs after the product's config, so without
    this a feature that raises MAX_CONTENT_LENGTH or sets the cookie flags
    would silently overrule what the deployment's .env says. A value that
    replaces the product's keeps it in the trace, as drift.
    """
    production = resolve_config_name(config_name) == "production"
    trace = app.extensions.setdefault("splent_config_trace", {})
    for key, value in operator_settings(production).items():
        app.config[key] = value
        entry = {
            "value": value,
            "source": "operator environment",
            "layer": ENVIRONMENT,
            "action": "set",
        }
        trace[key] = carry_drift(entry, trace.get(key))


# Initialisation pipeline. Order matters.
# Each step is a (label, callable) pair.  The callable receives (app, **kwargs).
def apply_product_environment(config_name: str | None = None) -> None:
    """The product's [tool.splent.config] under the environment, before
    anything reads it (configuration/product_environment.py). Not in the
    testing profile: tests run on the .env the merge wrote, and a variable
    one test's app put into the process would stay for the next."""
    if resolve_config_name(config_name) != "testing":
        apply_product_config()


_PIPELINE = [
    # First: the framework's config reads TIMEZONE, and the features their
    # keys, from the environment.
    (
        "product_environment",
        lambda app, **kw: apply_product_environment(kw.get("config_name")),
    ),
    ("namespaces", lambda app, **kw: NamespaceManager.init_app(app)),
    (
        "config",
        lambda app, **kw: ConfigManager.init_app(app, kw.get("config_name")),
    ),
    # The database, the files and the key of the instance the app is of,
    # before anything opens them (instances/__init__.py).
    ("instance", lambda app, **kw: move_data(app)),
    # Straight after config, because everything that reads a client address
    # (rate limits, audit trails, logs) has to see the same answer, and the
    # answer is decided by the WSGI middleware rather than by any of them.
    ("proxies", lambda app, **kw: ProxyManager.init_app(app)),
    # Registered before any feature, so their after-request hooks run first
    # and a header a feature sets is kept. The static cache comes second, so
    # its hook runs before the security one and a versioned asset already
    # carries its caching when the no-store rule looks at it.
    ("security_headers", lambda app, **kw: SecurityHeadersManager.init_app(app)),
    # Before the features too, so its hook sees the cookies they set
    # (Flask-Login's remember-me) and marks them Secure over HTTPS.
    ("cookie_security", lambda app, **kw: CookieSecurityManager.init_app(app)),
    ("static_cache", lambda app, **kw: StaticCacheManager.init_app(app)),
    ("database", lambda app, **kw: MigrationManager(app)),
    ("logging", lambda app, **kw: LoggingManager(app).setup_logging()),
    (
        "error_handlers",
        lambda app, **kw: ErrorHandlerManager(app).register_error_handlers(),
    ),
    # Under /api an error is problem+json, not the HTML page of the handlers
    # above nor of a feature that replaces them (api/__init__.py).
    ("api", lambda app, **kw: init_api(app)),
    ("locale", lambda app, **kw: LocaleManager(app)),
    ("jinja_context", lambda app, **kw: JinjaManager(app, kw.get("context", {}))),
    # Before the features, so a feature that needs to exempt an endpoint (a
    # token-authenticated API) finds CSRFProtect in app.extensions while it
    # loads. Only created here; it is bound to the app in the last step.
    ("csrf_prepare", lambda app, **kw: CSRFManager.prepare(app)),
    (
        "features",
        lambda app, **kw: FeatureManager(
            app, strict=kw.get("strict", False)
        ).register_features(),
    ),
    # After the features, so its script comes first in the layout.scripts
    # slot they fill, on every shell (ui/__init__.py).
    ("ui", lambda app, **kw: init_ui(app)),
    # After the features, which say in init_feature where their files were:
    # the route of the public files and `flask storage migrate`.
    ("storage", lambda app, **kw: init_storage(app)),
    # After the features, which register their public pages in init_feature.
    ("sitemap", lambda app, **kw: init_sitemap(app)),
    ("instance_sessions", lambda app, **kw: move_sessions(app)),
    ("sessions", lambda app, **kw: SessionManager(app)),
    # The session cookie is written by the interface the session feature
    # installed, after every after-request hook, so it is wrapped here.
    (
        "session_cookies",
        lambda app, **kw: CookieSecurityManager.follow_the_request(app),
    ),
    # The deployment's own settings have the last word, after the product's
    # config and every feature's inject_config.
    (
        "operator_settings",
        lambda app, **kw: apply_operator_settings(app, kw.get("config_name")),
    ),
    # Once every layer has said what SECRET_KEY and SPLENT_DERIVED_KEYS
    # are: with the switch on, each purpose gets a key of its own derived
    # from SECRET_KEY, and SECRET_KEY becomes the sessions' (keys/__init__.py).
    ("keys", lambda app, **kw: init_keys(app)),
    # Once every layer has had its say: a SameSite=None cookie that may go
    # out without Secure is refused by browsers, and says so at start.
    (
        "cookie_policy",
        lambda app, **kw: CookieSecurityManager.check_samesite(app),
    ),
    # Also once every layer is in, so TASKS_MODE is the one the deployment
    # chose. A mode that cannot work stops the app here (task_manager.py).
    ("tasks", lambda app, **kw: TaskManager.init_app(app)),
    # Once the features' commands are registered and the config is whole:
    # the jobs features declare, checked, and the scheduler the serving
    # processes start (schedule/__init__.py).
    (
        "schedule",
        lambda app, **kw: ScheduleManager.init_app(app, kw.get("config_name")),
    ),
    # Last, after the features and the session. Binds the instance prepared
    # before the features, with their exemptions. The cookie keys it
    # defaults (SameSite, HttpOnly) come from Config already; its fallback
    # only matters for a product config that does not inherit from it.
    ("csrf", lambda app, **kw: CSRFManager(app)),
    # Under the probes, which are of the product and not of an instance.
    ("instances", lambda app, **kw: init_front(app, kw.get("config_name"))),
    # The very last, so its middleware wraps every other one and a probe
    # reaches neither a feature's hook nor the session (health_manager.py).
    ("health", lambda app, **kw: HealthManager.init_app(app)),
]


def create_splent_app(
    import_name: str,
    config_name: str | None = None,
    *,
    strict: bool = False,
    extra_context: dict | None = None,
) -> Flask:
    """Create and fully initialise a SPLENT Flask application.

    Parameters
    ----------
    import_name : str
        The ``__name__`` of the calling product package.
    config_name : str | None
        Configuration profile: ``"development"``, ``"testing"``, or
        ``"production"``. None follows SPLENT_ENV (see
        ``managers.config_manager.resolve_config_name``).
    strict : bool
        If True, missing features raise errors instead of warnings.
    extra_context : dict | None
        Additional Jinja context variables injected into every template.

    Returns
    -------
    Flask
        A fully configured Flask application with all features loaded.
    """
    app = Flask(import_name)

    context = {"SPLENT_APP": os.getenv("SPLENT_APP", "")}
    if extra_context:
        context.update(extra_context)

    kwargs = {
        "config_name": config_name,
        "context": context,
        "strict": strict,
    }

    for label, init_fn in _PIPELINE:
        try:
            init_fn(app, **kwargs)
            logger.debug("Initialised: %s", label)
        except Exception:
            logger.exception("Failed to initialise: %s", label)
            raise

    return app
