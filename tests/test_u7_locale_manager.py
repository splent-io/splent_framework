"""The language a product answers in, off the request path and spelled
either way.

Three gaps sat next to each other here. A template using ``_()`` rendered
with no request (a mail body, a command) died because the locale selector
read the session without asking whether there was one. A regional locale
written the way BCP 47 and the docs spell it, ``pt-BR``, answered every page
with a 500 because Babel only parses ``pt_BR``. And the way a feature hands
its catalog to Babel, which mutates flask-babel internals, had no test at
all, so an upgrade could have served English with the suite green.
"""

import os

import pytest
from babel.messages.catalog import Catalog
from babel.messages.mofile import write_mo
from flask import Flask, render_template_string, session
from flask_babel import gettext

from splent_framework.managers.locale_manager import (
    LocaleManager,
    current_locale,
    get_locale,
    html_lang,
)


def make_app(default="es", supported=("es", "en"), negotiate=False):
    app = Flask(__name__)
    app.config["SECRET_KEY"] = "test"
    app.config["BABEL_DEFAULT_LOCALE"] = default
    app.config["BABEL_SUPPORTED_LOCALES"] = list(supported)
    if negotiate:
        app.config["BABEL_NEGOTIATE_FROM_HEADER"] = True
    LocaleManager(app)
    return app


def compile_catalog(root, locale, messages):
    """A feature's translations/ dir holding one compiled catalog."""
    catalog = Catalog(locale=locale)
    for msgid, msgstr in messages.items():
        catalog.add(msgid, msgstr)
    lc_messages = os.path.join(root, locale, "LC_MESSAGES")
    os.makedirs(lc_messages, exist_ok=True)
    with open(os.path.join(lc_messages, "messages.mo"), "wb") as handle:
        write_mo(handle, catalog)
    return str(root)


class TestOutsideARequest:
    """flask-babel asks the selector under a bare app context too."""

    def test_gettext_outside_a_request_answers_in_the_products_language(self, tmp_path):
        app = make_app(default="es")
        LocaleManager.register_translation_dir(
            app, compile_catalog(tmp_path, "es", {"Hello": "Hola"})
        )
        with app.app_context():
            assert gettext("Hello") == "Hola"

    def test_a_template_with_gettext_renders_outside_a_request(self, tmp_path):
        app = make_app(default="es")
        LocaleManager.register_translation_dir(
            app, compile_catalog(tmp_path, "es", {"Hello": "Hola"})
        )
        with app.app_context():
            assert render_template_string("{{ _('Hello') }}") == "Hola"

    def test_the_selector_itself_answers_with_the_default(self):
        app = make_app(default="es", negotiate=True)
        with app.app_context():
            assert get_locale() == "es"


class TestAHyphenatedLocale:
    """``pt-BR`` is how BCP 47 and the docs write it; Babel wants ``pt_BR``."""

    def test_the_config_is_normalised_once_at_startup(self):
        app = make_app(default="pt-BR", supported=("pt-BR", "en"))
        assert app.config["BABEL_DEFAULT_LOCALE"] == "pt_BR"
        assert app.config["BABEL_SUPPORTED_LOCALES"] == ["pt_BR", "en"]

    def test_both_spellings_of_the_same_locale_count_once(self):
        app = make_app(default="pt-BR", supported=("pt-BR", "pt_BR", "en"))
        assert app.config["BABEL_SUPPORTED_LOCALES"] == ["pt_BR", "en"]

    def test_a_bcp47_spelled_default_still_renders(self):
        app = make_app(default="pt-BR", supported=("pt-BR",))
        with app.test_request_context("/"):
            assert current_locale() == "pt_BR"
            assert html_lang() == "pt-BR"
            assert gettext("Hello") == "Hello"
            assert render_template_string("{{ html_lang }}") == "pt-BR"

    def test_a_hyphenated_session_value_is_honoured(self):
        app = make_app(default="es", supported=("es", "pt_BR"))
        with app.test_request_context("/"):
            session["locale"] = "pt-BR"
            assert current_locale() == "pt_BR"
            assert gettext("Hello") == "Hello"

    def test_the_switcher_comparison_stays_consistent(self):
        """The theme's /lang/<code> checks the code against the supported
        list and stores it, so whatever passes that check must be what the
        selector then accepts."""
        app = make_app(default="pt-BR", supported=("pt-BR", "en"))
        with app.test_request_context("/"):
            for code in app.config["BABEL_SUPPORTED_LOCALES"]:
                session["locale"] = code
                assert get_locale() == code

    def test_a_locale_babel_cannot_read_is_reported_at_startup(self, caplog):
        with caplog.at_level("ERROR"):
            make_app(default="xx-nowhere", supported=("xx-nowhere",))
        assert "xx_nowhere" in caplog.text


class TestAFeaturesCatalog:
    def test_a_registered_catalog_is_actually_used(self, tmp_path):
        app = make_app(default="es")
        LocaleManager.register_translation_dir(
            app, compile_catalog(tmp_path, "es", {"Search": "Buscar"})
        )
        with app.test_request_context("/"):
            assert gettext("Search") == "Buscar"

    def test_a_missing_dir_is_ignored(self, tmp_path):
        app = make_app(default="es")
        LocaleManager.register_translation_dir(app, str(tmp_path / "nowhere"))
        assert app.extensions["splent_translation_dirs"] == []
        assert "BABEL_TRANSLATION_DIRECTORIES" not in app.config

    def test_a_dir_is_registered_once(self, tmp_path):
        app = make_app(default="es")
        directory = compile_catalog(tmp_path, "es", {"Search": "Buscar"})
        LocaleManager.register_translation_dir(app, directory)
        LocaleManager.register_translation_dir(app, directory)
        assert app.extensions["splent_translation_dirs"] == [directory]
        assert app.extensions["babel"].translation_directories.count(directory) == 1

    def test_two_features_join_their_dirs_with_a_semicolon(self, tmp_path):
        app = make_app(default="es")
        first = compile_catalog(tmp_path / "a", "es", {"Search": "Buscar"})
        second = compile_catalog(tmp_path / "b", "es", {"Events": "Eventos"})
        LocaleManager.register_translation_dir(app, first)
        LocaleManager.register_translation_dir(app, second)
        assert app.config["BABEL_TRANSLATION_DIRECTORIES"] == f"{first};{second}"
        with app.test_request_context("/"):
            assert gettext("Search") == "Buscar"
            assert gettext("Events") == "Eventos"

    def test_it_keeps_its_list_without_the_manager(self, tmp_path):
        """Without LocaleManager each call used to overwrite the config with
        only its own directory."""
        app = Flask(__name__)
        first = compile_catalog(tmp_path / "a", "es", {"Search": "Buscar"})
        second = compile_catalog(tmp_path / "b", "es", {"Events": "Eventos"})
        LocaleManager.register_translation_dir(app, first)
        LocaleManager.register_translation_dir(app, second)
        assert app.config["BABEL_TRANSLATION_DIRECTORIES"] == f"{first};{second}"


def test_current_locale_reaches_a_template():
    app = make_app(default="es", supported=("es", "en"))
    with app.test_request_context("/"):
        session["locale"] = "en"
        assert render_template_string("{{ current_locale }}") == "en"


@pytest.mark.parametrize("default", ["es", "pt_BR"])
def test_gettext_inside_a_request_still_works(default):
    app = make_app(default=default, supported=(default,))
    with app.test_request_context("/"):
        assert gettext("Hello") == "Hello"
