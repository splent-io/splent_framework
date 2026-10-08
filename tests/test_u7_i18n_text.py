"""A word before a colon is not a language just because it is short.

parse_localized used to take any two or three letters before a colon for a
language tag, so 'Lab: software engineering' lost its first word and a
phone number lost its 'Tel:'. A head now has to be a locale Babel knows,
and a value with a single tag also has to name a language the product
serves, because Babel knows 'no' and 'sat' as well.
"""

import pytest
from flask import Flask

from splent_framework.i18n import localized, parse_localized
from splent_framework.managers.locale_manager import LocaleManager


def make_app(default="es", supported=("es", "en")):
    app = Flask(__name__)
    app.config["SECRET_KEY"] = "test"
    app.config["BABEL_DEFAULT_LOCALE"] = default
    app.config["BABEL_SUPPORTED_LOCALES"] = list(supported)
    LocaleManager(app)
    return app


@pytest.mark.parametrize(
    "raw",
    [
        "Lab: software engineering",
        "Lab:5",
        "Tel:+34 954 55 00 00",
        "FAQ:preguntas",
        "Web: diversolab",
        "No: 5",
        "Sat: 10:00",
        "Re: your message",
    ],
)
def test_a_short_word_before_a_colon_is_left_alone(raw):
    app = make_app()
    with app.test_request_context("/"):
        assert localized(raw) == raw
        assert parse_localized(raw) == {}


@pytest.mark.parametrize(
    "raw, default, supported, expected",
    [
        ("pt:Pesquisar|en:Search", "pt_BR", ("pt_BR",), "Pesquisar"),
        ("es:Hola|en:Hello", "en", ("en", "es"), "Hello"),
        ("es:Hola|en:Hello", "es", ("es", "en"), "Hola"),
        ("pt-BR:Pesquisar|en:Search", "pt_BR", ("pt_BR",), "Pesquisar"),
        ("ES:Hola|EN:Hello", "en", ("en",), "Hello"),
        # A language the product does not serve yet still gets the first.
        ("es:Buscar|en:Search", "de", ("de",), "Buscar"),
    ],
)
def test_real_language_tags_still_split(raw, default, supported, expected):
    app = make_app(default=default, supported=supported)
    with app.test_request_context("/"):
        assert localized(raw) == expected


def test_a_single_tag_the_product_serves_is_a_variant():
    app = make_app(default="es", supported=("es", "en"))
    with app.test_request_context("/"):
        assert parse_localized("es:Buscar") == {"es": "Buscar"}
        assert localized("es:Buscar") == "Buscar"


def test_a_single_tag_for_a_regional_product_matches_its_language():
    app = make_app(default="pt_BR", supported=("pt_BR",))
    with app.test_request_context("/"):
        assert localized("pt:Pesquisar") == "Pesquisar"


def test_two_tags_parse_without_an_app():
    """Nothing about two real tags depends on the product."""
    assert parse_localized("es:Buscar|en:Search") == {
        "es": "Buscar",
        "en": "Search",
    }
    assert parse_localized("Lab: software engineering") == {}
