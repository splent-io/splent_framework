"""What a product says instead of its features."""

import pytest
from flask import Flask, session
from flask_babel import gettext, lazy_gettext

from splent_framework.i18n.wording import WORDING, wording_errors
from splent_framework.managers.locale_manager import LocaleManager


def _app(wording):
    app = Flask(__name__)
    app.secret_key = "x"
    app.config.update(
        BABEL_DEFAULT_LOCALE="en", BABEL_SUPPORTED_LOCALES=["en", "es", "fr"]
    )
    LocaleManager(app)
    if wording:
        app.extensions[WORDING] = wording
    return app


def _said(app, sentence, locale):
    with app.test_request_context():
        session["locale"] = locale
        assert str(lazy_gettext(sentence)) == gettext(sentence)
        return gettext(sentence)


def test_each_language_says_its_own():
    app = _app({"Yes": {"es": "Vale", "en": "Aye"}, "Text": "Body"})
    # Twice, and one after another: the catalogs are kept per language.
    for _ in range(2):
        assert _said(app, "Yes", "es") == "Vale"
        assert _said(app, "Yes", "en") == "Aye"
        assert _said(app, "Yes", "fr") == "Yes"
        assert _said(app, "Text", "fr") == _said(app, "Text", "es") == "Body"
    # What it does not name stays as the features say it.
    assert _said(app, "Choose one", "es") == "Elige"


def test_it_is_of_one_product():
    worded, plain = _app({"Yes": "Aye"}), _app(None)
    assert _said(worded, "Yes", "es") == "Aye"
    assert _said(plain, "Yes", "es") == "Sí"


@pytest.mark.parametrize(
    "wording, said",
    [
        ([], "must be a table"),
        ({"Text": 3}, "must be a text"),
        ({"Text": {"spanish": "x"}}, "not a language"),
        ({"%(count)s left": "%(number)s left"}, "no %(number)s to show"),
        ({"%(count)s left": "%(count)s % left"}, "percent"),
    ],
)
def test_a_wrong_one_says_why(wording, said):
    assert said in wording_errors(wording)[0]


def test_a_right_one():
    assert not wording_errors({"%(count)s left": {"es": "Quedan %(count)s"}, "A": "5%"})
