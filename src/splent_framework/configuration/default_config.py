import logging
import os
from urllib.parse import quote

logger = logging.getLogger(__name__)

# The key development runs with. Production must never sign with it.
DEV_SECRET_KEY = "dev_test_key_1234567890abcdefghijklmnopqrstu"
# What the shipped .env examples carry until a real key replaces it.
SECRET_KEY_PLACEHOLDER = "<SET>"
MIN_SECRET_KEY_LENGTH = 32


def _build_db_uri(db_name_env: str, db_name_default: str) -> str:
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
        f"{os.getenv('MARIADB_HOSTNAME', 'localhost')}:3306/"
        f"{os.getenv(db_name_env, db_name_default)}"
    )


def _locales(raw: str, default: str) -> list[str]:
    """The languages a product offers, from a comma separated list.

    The default locale is always among them, first, so a product that names
    a default and forgets the list still works and the language it says it
    speaks is the one it falls back to. Order is kept as written, because a
    switcher renders it in that order and the first is the one a reader who
    asked for nothing gets.
    """
    codes = [code.strip() for code in (raw or "").split(",") if code.strip()]
    if default and default not in codes:
        codes.insert(0, default)
    return codes or ["en"]


class Config:
    # WARNING: override SECRET_KEY via env var in all non-development environments
    SECRET_KEY = os.getenv("SECRET_KEY", DEV_SECRET_KEY)
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    TEMPLATES_AUTO_RELOAD = True
    UPLOAD_FOLDER = "uploads"
    # SESSION_TYPE is NOT set here — it must come from a session feature
    # (splent_feature_session_redis or splent_feature_session_filesystem)

    def __init__(self):
        # Resolved at instantiation time so runtime env changes are picked up
        self.TIMEZONE = os.getenv("TIMEZONE", "Europe/Madrid")

        # What language the product speaks. LocaleManager has always read
        # these from app.config and nothing ever put them there, so every
        # product answered in English no matter what its .env said, and the
        # theme's language switcher never appeared because it only shows
        # with more than one locale. The language a wiki is taught in is
        # configuration of the product, not of a feature, so it belongs
        # here next to the timezone.
        # A line left blank in an .env means the default, not a locale with
        # no name, which Flask-Babel refuses on every page it renders.
        self.BABEL_DEFAULT_LOCALE = (
            os.getenv("BABEL_DEFAULT_LOCALE") or ""
        ).strip() or "en"
        self.BABEL_SUPPORTED_LOCALES = _locales(
            os.getenv("BABEL_SUPPORTED_LOCALES", ""), self.BABEL_DEFAULT_LOCALE
        )
        # Whether a reader's browser gets to override the language above.
        # Off by default: a site built for an institution speaks that
        # institution's language, and the switcher is how a reader asks for
        # another one.
        self.BABEL_NEGOTIATE_FROM_HEADER = os.getenv(
            "BABEL_NEGOTIATE_FROM_HEADER", ""
        ).strip().lower() in {"1", "true", "yes", "on"}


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
        self.SQLALCHEMY_DATABASE_URI = _build_db_uri(
            "MARIADB_TEST_DATABASE", "default_test_db"
        )


class ProductionConfig(Config):
    DEBUG = False

    def __init__(self):
        super().__init__()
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
        self.SQLALCHEMY_DATABASE_URI = _build_db_uri("MARIADB_DATABASE", "default_db")
