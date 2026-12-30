"""
LocaleManager — i18n/l10n support for SPLENT products.

Initialises Flask-Babel and discovers translation directories from all
loaded features so that each feature can ship its own translations.

Configuration (in product config.py or .env):
    BABEL_DEFAULT_LOCALE    — fallback locale (default: "en")
    BABEL_SUPPORTED_LOCALES — list of enabled locales (default: ["en"])
    BABEL_DEFAULT_TIMEZONE  — the zone dates are shown in: the product's
                              TIMEZONE unless it sets this one apart

Both spellings of a regional locale are accepted, ``pt_BR`` and ``pt-BR``,
and stored the way Babel reads them (``pt_BR``).

Locale selection priority:
    1. Session key "locale", when it names a supported locale
    2. BABEL_DEFAULT_LOCALE, unless BABEL_NEGOTIATE_FROM_HEADER is set
    3. Accept-Language header

Outside a request (a mail body, a command) the answer is the default.

Templates get ``html_lang``, ``current_locale`` and ``supported_locales``
from here, so a theme never has to work the active language out for itself.
"""

import logging
import os

from babel import Locale, UnknownLocaleError
from flask import current_app, has_request_context, request, session
from flask_babel import Babel

from splent_framework.i18n.wording import WordedDomain

logger = logging.getLogger(__name__)

_babel: Babel | None = None

#: The catalog for the strings the framework itself shows a reader.
FRAMEWORK_TRANSLATIONS = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "translations"
)


def _canonical(code) -> str:
    """A locale spelled the way Babel reads it: ``pt-BR`` becomes ``pt_BR``.

    BCP 47, the ``lang`` attribute and most people write a hyphen, and Babel
    refuses it on every page it renders. Catalog directories are named with
    the underscore, so that is the spelling kept.
    """
    # Only the separator changes. Locale.parse would also rewrite aliases
    # (``iw`` to ``he_IL``), and the switcher compares the code in its URL
    # with this list, so the code the product wrote is kept otherwise.
    return str(code).strip().replace("-", "_")


def _same_locale(a: str, b: str) -> bool:
    return a.replace("-", "_").lower() == b.replace("-", "_").lower()


def get_locale():
    """Select the best locale for the current request."""
    # flask-babel asks this under a bare app context too, for a template
    # rendered by a command or a mail body. There is no session to read and
    # no header to negotiate, so the product's own language is the answer.
    if not has_request_context():
        return current_app.config.get("BABEL_DEFAULT_LOCALE", "en")

    supported = current_app.config.get("BABEL_SUPPORTED_LOCALES", ["en"])

    # 1. Explicit session override (set by a language switcher).
    #    Checked against what the product offers rather than trusted: the
    #    session is writable by any feature and survives a product dropping a
    #    language, so an unchecked value here would ask Babel for a catalog
    #    that is not there and answer in the default while the switcher kept
    #    highlighting the language nobody is reading.
    #    Compared spelling-blind, so a switcher that stored ``pt-BR`` still
    #    lands on the ``pt_BR`` the product offers.
    locale = session.get("locale")
    if locale:
        for code in supported:
            if _same_locale(str(locale), code):
                return code

    # 2. The language the product says it speaks.
    #
    #    Ahead of the Accept-Language header, and off by default, because a
    #    product line builds sites for institutions: a course wiki written in
    #    Spanish is a Spanish site, and answering a browser configured in
    #    English with an English interface wrapped around Spanish material
    #    serves nobody. It also surprises the people who run it, who set the
    #    language in the .env and then find the site answering in another one
    #    depending on whose laptop is open.
    #
    #    Readers who want the other language are not stuck: the switcher puts
    #    their choice in the session, which is step 1 and beats this.
    #
    #    A product that genuinely wants the browser to decide, a marketplace
    #    or a public site with no home country, sets
    #    BABEL_NEGOTIATE_FROM_HEADER.
    if not current_app.config.get("BABEL_NEGOTIATE_FROM_HEADER", False):
        return current_app.config.get("BABEL_DEFAULT_LOCALE", "en")

    # 3. Accept-Language header negotiation
    return request.accept_languages.best_match(supported)


def current_locale() -> str:
    """The locale in force, as a string, always answerable.

    Falls back to the product's default outside a request, where there is no
    header to negotiate and no session to read, so a template rendered offline
    (a mail body, a generated page) still states a language.
    """
    default = current_app.config.get("BABEL_DEFAULT_LOCALE", "en")
    if not has_request_context():
        return default
    from flask_babel import get_locale as babel_locale

    return str(babel_locale() or default)


def html_lang() -> str:
    """The locale in force, spelled for an HTML ``lang`` attribute.

    Babel writes a locale with an underscore (``pt_BR``); BCP 47, which is
    what ``lang`` takes, uses a hyphen (``pt-BR``). The difference matters to
    a screen reader choosing a voice and to a browser offering to translate
    the page, and it is the kind of detail every theme would otherwise have to
    get right on its own.
    """
    return current_locale().replace("_", "-")


class LocaleManager:
    def __init__(self, app):
        global _babel

        app.config.setdefault("BABEL_DEFAULT_LOCALE", "en")
        app.config.setdefault("BABEL_SUPPORTED_LOCALES", ["en"])
        # The dates of a page in the product's time zone: Babel's own default
        # is UTC, so a product in Madrid showed every time one or two hours
        # early while its TIMEZONE said where it is.
        app.config.setdefault(
            "BABEL_DEFAULT_TIMEZONE", app.config.get("TIMEZONE") or "UTC"
        )

        # Normalised in place, once: setdefault leaves a value the product
        # wrote untouched, and a hyphenated one would make Babel fail on
        # every page instead of here.
        app.config["BABEL_DEFAULT_LOCALE"] = _canonical(
            app.config["BABEL_DEFAULT_LOCALE"]
        )
        supported = []
        for code in app.config["BABEL_SUPPORTED_LOCALES"]:
            code = _canonical(code)
            if code not in supported:
                supported.append(code)
        app.config["BABEL_SUPPORTED_LOCALES"] = supported

        for code in [app.config["BABEL_DEFAULT_LOCALE"], *supported]:
            try:
                Locale.parse(code)
            except (ValueError, TypeError, UnknownLocaleError) as exc:
                logger.error(
                    "Locale %r is not one Babel knows (%s). Use a code such "
                    "as 'es', 'en' or 'pt_BR' in BABEL_DEFAULT_LOCALE and "
                    "BABEL_SUPPORTED_LOCALES.",
                    code,
                    exc,
                )

        _babel = Babel(app, locale_selector=get_locale)
        # What the product says instead of its features (i18n/wording.py).
        _babel.domain_instance = WordedDomain(
            app, app.config.get("BABEL_DOMAIN", "messages")
        )

        # Store reference for feature translation directory registration
        app.extensions["splent_babel"] = _babel
        app.extensions["splent_translation_dirs"] = []

        # The framework's own catalog, for the few pages it draws itself
        # (the 403 inside the product's shell). First in the list, because
        # flask-babel merges the catalogs in order and the later one wins:
        # a feature that words the same message differently has the last
        # say for its product.
        live = getattr(app.extensions.get("babel"), "translation_directories", None)
        if (
            isinstance(live, list)
            and os.path.isdir(FRAMEWORK_TRANSLATIONS)
            and FRAMEWORK_TRANSLATIONS not in live
        ):
            live.insert(0, FRAMEWORK_TRANSLATIONS)

        # Every page needs the active language in its <html> tag, and it is
        # this manager that decides what the active language is. Leaving each
        # theme to work it out meant the one variable the base template asked
        # for, html_lang, was defined by nobody: every product declared
        # English in its markup for as long as themes have existed, however
        # loudly the rest of the page spoke Spanish.
        @app.context_processor
        def inject_locale():
            return {
                "html_lang": html_lang(),
                "current_locale": current_locale(),
                "supported_locales": app.config.get("BABEL_SUPPORTED_LOCALES", ["en"]),
            }

        logger.debug(
            "LocaleManager initialised (default=%s, supported=%s)",
            app.config["BABEL_DEFAULT_LOCALE"],
            app.config["BABEL_SUPPORTED_LOCALES"],
        )

    @staticmethod
    def register_translation_dir(app, translations_dir: str) -> None:
        """Register a feature's translations/ directory with Babel.

        Called by the FeatureIntegrator after loading each feature.
        """
        if not os.path.isdir(translations_dir):
            return

        dirs = app.extensions.setdefault("splent_translation_dirs", [])
        if translations_dir not in dirs:
            dirs.append(translations_dir)

            # flask-babel computes its translation directories ONCE in init_app
            # (BabelConfiguration.translation_directories) and never re-reads the
            # config. Features load AFTER Babel is initialised, so we (1) keep the
            # config in sync and (2) mutate the live BabelConfiguration list
            # (app.extensions["babel"]) so the new directory actually takes effect.
            app.config["BABEL_TRANSLATION_DIRECTORIES"] = ";".join(dirs)
            babel_cfg = app.extensions.get("babel")
            live = getattr(babel_cfg, "translation_directories", None)
            if isinstance(live, list) and translations_dir not in live:
                live.append(translations_dir)

            logger.debug("Registered translations: %s", translations_dir)
