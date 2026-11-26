import logging
import os
from urllib.parse import quote

logger = logging.getLogger(__name__)

# The key development runs with. Production must never sign with it.
DEV_SECRET_KEY = "dev_test_key_1234567890abcdefghijklmnopqrstu"
# What the shipped .env examples carry until a real key replaces it.
SECRET_KEY_PLACEHOLDER = "<SET>"
MIN_SECRET_KEY_LENGTH = 32
# Where MariaDB listens unless MARIADB_PORT says otherwise.
DEFAULT_DB_PORT = 3306


def db_port() -> int:
    """The port of the database server: MARIADB_PORT, or DEFAULT_DB_PORT
    when it is unset or blank.

    Anything but a port number raises ValueError, like an unreadable size,
    so a typo is reported instead of the app quietly reaching for 3306.
    """
    raw = (os.getenv("MARIADB_PORT") or "").strip()
    if not raw:
        return DEFAULT_DB_PORT
    if not raw.isdigit() or not 0 < int(raw) < 65536:
        raise ValueError(f"MARIADB_PORT is {raw!r}, which is not a port number")
    return int(raw)


def _build_db_uri(
    db_name_env: str, db_name_default: str, host_env: str = "MARIADB_HOSTNAME"
) -> str:
    # The user and password are quoted so that a character with a meaning in
    # a URI (@ / # : ? %) stays part of the credential instead of moving the
    # rest of it into the host or the database name. The result is still a
    # plain string, which is what everything reading the config expects.
    # quote rather than quote_plus: SQLAlchemy decodes with unquote, which
    # would read a quote_plus space ("+") back as a literal plus sign.
    user = quote(os.getenv("MARIADB_USER", "default_user"), safe="")
    password = quote(os.getenv("MARIADB_PASSWORD", "default_password"), safe="")
    return (
        f"mysql+pymysql://{user}:{password}@"
        f"{os.getenv(host_env) or os.getenv('MARIADB_HOSTNAME', 'localhost')}"
        f":{db_port()}/"
        f"{os.getenv(db_name_env, db_name_default)}"
    )


# MariaDB closes a connection that has been idle for wait_timeout seconds
# (28800, eight hours, by default) and forgets every connection when it
# restarts. A pooled connection does not know that until it is used, so each
# gunicorn worker answered its first request after a database restart, or
# after a quiet night, with a 500. pool_pre_ping tests a connection when it
# leaves the pool and replaces it if it is dead. pool_recycle retires a
# connection well before the server would drop it, so the ping rarely has
# anything to replace.
DEFAULT_ENGINE_OPTIONS = {"pool_pre_ping": True, "pool_recycle": 3600}

# The largest request body the app reads. Werkzeug answers 413 to anything
# bigger before a view sees it, so a stranger cannot make a worker hold an
# arbitrary upload in memory. Raise it in the product (or with the
# MAX_CONTENT_LENGTH variable) when a feature takes larger files.
DEFAULT_MAX_CONTENT_LENGTH = 16 * 1024 * 1024

_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off"}
_SAMESITE = {"lax": "Lax", "strict": "Strict", "none": "None"}
_SIZE_UNITS = {"": 1, "B": 1, "K": 1024, "KB": 1024, "M": 1024**2, "MB": 1024**2}
_SIZE_UNITS.update({"G": 1024**3, "GB": 1024**3})

# The settings of splent_framework.tasks (TaskSettings in tasks/dispatch.py).
TASK_SETTINGS = (
    "TASKS_MODE",
    "TASKS_THREAD_WORKERS",
    "TASKS_DEFAULT_TIMEOUT",
    "TASKS_REDIS_URL",
    "TASKS_QUEUE",
    "TASKS_RUN_TTL",
)


def env_flag(name: str, default: bool | None = None) -> bool | None:
    """A yes or no variable, or ``default`` when it is unset, blank or unclear."""
    raw = (os.getenv(name) or "").strip().lower()
    if raw in _TRUE:
        return True
    if raw in _FALSE:
        return False
    if raw:
        logger.warning(
            "%s is %r, which is neither true nor false. Ignoring it.", name, raw
        )
    return default


def parse_size(raw) -> int | None:
    """A size in bytes from ``16777216``, ``16M`` or ``16 MB``.

    ``0``, ``none`` and ``unlimited`` mean no limit and give None. Anything
    unreadable raises ValueError, so a typo is reported instead of silently
    removing the limit.
    """
    if raw is None:
        return None
    if isinstance(raw, int):
        return raw or None
    text = str(raw).strip().upper().replace(" ", "")
    if text in ("0", "NONE", "UNLIMITED"):
        return None
    number = text.rstrip("KMGB")
    unit = text[len(number) :]
    if not number.isdigit() or unit not in _SIZE_UNITS:
        raise ValueError(f"{raw!r} is not a size such as 16777216, 16M or 16MB")
    return int(number) * _SIZE_UNITS[unit] or None


def parse_samesite(raw: str, name: str = "SameSite") -> str:
    """``Lax``, ``Strict`` or ``None`` from a variable written in any case.

    Anything else raises ValueError, like an unreadable size: a typo that
    quietly kept Lax would leave a cross-site client signed out with
    nothing in the log to say why.
    """
    value = _SAMESITE.get(str(raw).strip().lower())
    if value is None:
        raise ValueError(f"{name} is {raw!r}; use Lax, Strict or None")
    return value


def _cookie_settings() -> dict:
    """SameSite and Secure for the session and remember-me cookies.

    Read from the variables a product's .env has long used, under the same
    names. The remember-me cookie follows the session cookie unless its own
    variable says otherwise, so one line moves both.
    ``SESSION_COOKIE_SECURE=true`` marks the session cookie Secure on every
    request; ``false`` leaves it to SPLENT_COOKIE_SECURE, whose ``auto``
    still marks it over HTTPS.
    """
    settings = {}
    for prefix in ("SESSION", "REMEMBER"):
        raw = (os.getenv(f"{prefix}_COOKIE_SAMESITE") or "").strip()
        if raw:
            name = f"{prefix}_COOKIE_SAMESITE"
            settings[name] = parse_samesite(raw, name)
        secure = env_flag(f"{prefix}_COOKIE_SECURE")
        if secure is not None:
            settings[f"{prefix}_COOKIE_SECURE"] = secure
    for key in ("SAMESITE", "SECURE"):
        if f"SESSION_COOKIE_{key}" in settings:
            settings.setdefault(
                f"REMEMBER_COOKIE_{key}", settings[f"SESSION_COOKIE_{key}"]
            )
    return settings


def operator_settings(production: bool) -> dict:
    """The settings the operator's environment fixes for this deployment.

    They describe the deployment rather than the product, so they win over
    the product's config.py and over a feature's inject_config. The config
    classes apply them, and the factory applies them again once the features
    have loaded.
    """
    settings = {}
    if os.getenv("MAX_CONTENT_LENGTH", "").strip():
        settings["MAX_CONTENT_LENGTH"] = parse_size(os.environ["MAX_CONTENT_LENGTH"])
    if production:
        secure = env_flag("SPLENT_COOKIE_SECURE")
        if secure is not None:
            settings["SPLENT_COOKIE_SECURE"] = secure
            settings["SESSION_COOKIE_SECURE"] = secure
            settings["REMEMBER_COOKIE_SECURE"] = secure
            settings["PREFERRED_URL_SCHEME"] = "https" if secure else "http"
    # After SPLENT_COOKIE_SECURE, so the variable that names one cookie
    # wins over the switch for all of them.
    settings.update(_cookie_settings())
    return settings


def _locales(raw, default: str) -> list[str]:
    """The languages a product offers, from a comma separated list or a list.

    The default locale is always among them, first, so a product that names
    a default and forgets the list still works and the language it says it
    speaks is the one it falls back to. Order is kept as written, because a
    switcher renders it in that order and the first is the one a reader who
    asked for nothing gets.
    """
    if isinstance(raw, str) or raw is None:
        raw = (raw or "").split(",")
    codes = [str(code).strip() for code in raw if str(code).strip()]
    if default and default not in codes:
        codes.insert(0, default)
    return codes or ["en"]


class Config:
    # WARNING: override SECRET_KEY via env var in all non-development environments
    SECRET_KEY = os.getenv("SECRET_KEY", DEV_SECRET_KEY)
    # Whether each purpose signs with a key of its own derived from
    # SECRET_KEY (sessions, CSRF, one-time tokens, signed URLs), instead of
    # SECRET_KEY signing everything (splent_framework.keys, PL-9). Off keeps
    # what a product always did; turning it on ends every session and every
    # link signed before, as a rotation of the key does. The environment's
    # SPLENT_DERIVED_KEYS wins over the product's config.py.
    SPLENT_DERIVED_KEYS = False
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    TEMPLATES_AUTO_RELOAD = True
    UPLOAD_FOLDER = "uploads"
    # SESSION_TYPE is NOT set here: it comes from the feature that keeps the
    # sessions, which sets it in its inject_config (SessionManager says so
    # when no feature does)

    # Overridable in the product's config.py. To change one option and keep
    # the others, spread the default:
    #     SQLALCHEMY_ENGINE_OPTIONS = {**BaseProd.SQLALCHEMY_ENGINE_OPTIONS,
    #                                  "pool_size": 20}
    SQLALCHEMY_ENGINE_OPTIONS = DEFAULT_ENGINE_OPTIONS
    MAX_CONTENT_LENGTH = DEFAULT_MAX_CONTENT_LENGTH

    # Neither cookie is readable from JavaScript, and a browser leaves both
    # off a cross site POST. They are Secure whenever the request arrived
    # over HTTPS (managers/cookie_security_manager.py); SPLENT_COOKIE_SECURE
    # forces it on or off in production.
    # Lax is the default, not a rule: SESSION_COOKIE_SAMESITE and
    # REMEMBER_COOKIE_SAMESITE in the environment (or the product's
    # config.py) set Strict or None. None is for a client on another site
    # that signs in with the cookie, and the factory warns when such a
    # cookie may go out without Secure, which browsers refuse.
    SPLENT_COOKIE_SECURE = "auto"
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    REMEMBER_COOKIE_HTTPONLY = True
    REMEMBER_COOKIE_SAMESITE = "Lax"

    # Background tasks (splent_framework.tasks): empty runs them in threads
    # of the web process. TaskSettings in tasks/dispatch.py says what each
    # one means; the environment overrides any of them.
    TASKS_MODE = ""
    TASKS_THREAD_WORKERS = 2
    TASKS_DEFAULT_TIMEOUT = 180
    TASKS_REDIS_URL = ""
    TASKS_QUEUE = ""
    TASKS_RUN_TTL = 86400

    # The timezone and the languages of the product. A product's config.py
    # sets them as class attributes like any other key, and a variable of
    # the same name in the environment wins over both (see __init__).
    # BABEL_SUPPORTED_LOCALES left as None is the default locale alone.
    # UTC unless the product names its own (TIMEZONE in its
    # [tool.splent.config]): nothing in the framework assumes a country.
    TIMEZONE = "UTC"
    BABEL_DEFAULT_LOCALE = "en"
    BABEL_SUPPORTED_LOCALES = None
    BABEL_NEGOTIATE_FROM_HEADER = False

    def __init__(self):
        # The values below that a variable of the same name chose, so the
        # trace says the environment set them and not the framework
        # (configuration/layers.py). Lowercase: not a config key.
        self.environment_values = {}

        # Resolved at instantiation time so runtime env changes are picked
        # up. Only a variable that is set: otherwise the value is the class
        # attribute, the product's when its config.py sets one. Before, the
        # framework's own default always landed on the instance, which hides
        # a class attribute, so a product that chose UTC ran on Madrid time.
        timezone = (os.getenv("TIMEZONE") or "").strip()
        self.TIMEZONE = timezone or self.TIMEZONE or "UTC"

        # A copy, so a product or a feature that edits the options in place
        # changes its own app and not the framework default every other app
        # in the process starts from.
        self.SQLALCHEMY_ENGINE_OPTIONS = dict(self.SQLALCHEMY_ENGINE_OPTIONS or {})

        # The operator's word wins over the product's: a deployment that
        # takes large uploads says so in its .env without a new release.
        self._from_environment(operator_settings(production=False))

        # What language the product speaks. LocaleManager has always read
        # these from app.config and nothing ever put them there, so every
        # product answered in English no matter what its .env said, and the
        # theme's language switcher never appeared because it only shows
        # with more than one locale. The language a wiki is taught in is
        # configuration of the product, not of a feature, so it belongs
        # here next to the timezone.
        # A line left blank in an .env means the class attribute (the
        # product's, or "en"), not a locale with no name, which Flask-Babel
        # refuses on every page it renders. As with the timezone, the class
        # attribute a product sets is kept when no variable is set: the
        # supported list a product declared in its config.py used to come
        # out as the framework's ["en"].
        self.BABEL_DEFAULT_LOCALE = (
            (os.getenv("BABEL_DEFAULT_LOCALE") or "").strip()
            or str(self.BABEL_DEFAULT_LOCALE or "").strip()
            or "en"
        )
        self.BABEL_SUPPORTED_LOCALES = _locales(
            (os.getenv("BABEL_SUPPORTED_LOCALES") or "").strip()
            or self.BABEL_SUPPORTED_LOCALES,
            self.BABEL_DEFAULT_LOCALE,
        )
        # Whether a reader's browser gets to override the language above.
        # Off by default: a site built for an institution speaks that
        # institution's language, and the switcher is how a reader asks for
        # another one.
        negotiate = (os.getenv("BABEL_NEGOTIATE_FROM_HEADER") or "").strip()
        if negotiate:
            self.BABEL_NEGOTIATE_FROM_HEADER = negotiate.lower() in _TRUE

        # Where background tasks run (splent_framework.tasks). Whether a
        # worker container exists is the deployment's to say, so a variable
        # wins over the class attribute a product's config.py may set.
        for key in TASK_SETTINGS:
            value = (os.getenv(key) or "").strip()
            if value:
                setattr(self, key, value)

        derived_keys = env_flag("SPLENT_DERIVED_KEYS")
        if derived_keys is not None:
            self.SPLENT_DERIVED_KEYS = derived_keys

        self.environment_values.update(
            (key, getattr(self, key))
            for key in (
                "TIMEZONE",
                "BABEL_DEFAULT_LOCALE",
                "BABEL_SUPPORTED_LOCALES",
                "BABEL_NEGOTIATE_FROM_HEADER",
                *TASK_SETTINGS,
            )
            if (os.getenv(key) or "").strip()
        )
        if derived_keys is not None:
            self.environment_values["SPLENT_DERIVED_KEYS"] = derived_keys

    def _from_environment(self, settings: dict) -> None:
        for key, value in settings.items():
            setattr(self, key, value)
            self.environment_values[key] = value


class DevelopmentConfig(Config):
    DEBUG = True

    def __init__(self):
        super().__init__()
        self.SQLALCHEMY_DATABASE_URI = _build_db_uri("MARIADB_DATABASE", "default_db")


class TestingConfig(Config):
    TESTING = True
    WTF_CSRF_ENABLED = False

    def __init__(self):
        super().__init__()
        # Tests run their tasks in the caller, whatever the .env they share
        # with development says. The mode is read once, when the app is
        # built, so a test that wants another one builds its own app.
        self.TASKS_MODE = "sync"
        self.environment_values.pop("TASKS_MODE", None)
        # And their isolated work too (tasks/isolated.py): a child process
        # per model made a suite wait an hour for imports.
        self.ISOLATED_INLINE = True
        # The tests may have a database server of their own
        # (MARIADB_TEST_HOSTNAME): one in memory that does not wait for the
        # disk on every commit, which development's must.
        self.SQLALCHEMY_DATABASE_URI = _build_db_uri(
            "MARIADB_TEST_DATABASE", "default_test_db", "MARIADB_TEST_HOSTNAME"
        )


class ProductionConfig(Config):
    DEBUG = False

    # Every SPLENT product in production is reached over HTTPS, with a
    # reverse proxy terminating TLS in front of it. A cookie without Secure
    # would also be sent over plain HTTP, where anyone on the path can read
    # the session and take it over. The cookies are marked Secure whenever
    # the request arrived over HTTPS, so behind the proxy
    # SPLENT_TRUSTED_PROXIES=1 is what makes them Secure (it also makes the
    # app see the https the proxy was reached on, so the links it builds
    # start with https:// too). Over plain HTTP they stay usable, because a
    # browser drops a Secure cookie that arrives over HTTP. An operator
    # forces either way with SPLENT_COOKIE_SECURE=true or false.
    # For URLs built outside a request (a CLI command that sends a mail).
    # Inside a request the scheme the request arrived on is used.
    PREFERRED_URL_SCHEME = "https"

    def __init__(self):
        super().__init__()
        self._from_environment(operator_settings(production=True))
        secret_key = os.getenv("SECRET_KEY")
        if not secret_key or not secret_key.strip():
            raise RuntimeError(
                "SECRET_KEY environment variable must be set in production."
            )
        if secret_key.strip() in (SECRET_KEY_PLACEHOLDER, DEV_SECRET_KEY):
            raise RuntimeError(
                "SECRET_KEY is still the placeholder or the development key. "
                "Set a long random value in production, for example the "
                "output of: python -c 'import secrets; print(secrets.token_urlsafe(48))'"
            )
        if len(secret_key.strip()) < MIN_SECRET_KEY_LENGTH:
            logger.warning(
                "SECRET_KEY is shorter than %s characters. Sessions and signed "
                "links are only as strong as this key, so use a longer random "
                "value in production.",
                MIN_SECRET_KEY_LENGTH,
            )
        # Read here rather than inherited from the class attribute, which was
        # evaluated when the module was first imported, possibly before the
        # environment that carries the real key was loaded.
        self.SECRET_KEY = secret_key
        self.environment_values["SECRET_KEY"] = secret_key
        self.SQLALCHEMY_DATABASE_URI = _build_db_uri("MARIADB_DATABASE", "default_db")
