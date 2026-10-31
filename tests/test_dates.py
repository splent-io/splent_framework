"""Dates as a person reads them: the language of the page, the product's
time zone, and a <time> element that keeps the instant for machines."""

from datetime import date, datetime, timezone

from flask import Flask, render_template_string

from splent_framework.dates import format_date, format_datetime, time_tag
from splent_framework.managers.jinja_manager import JinjaManager
from splent_framework.managers.locale_manager import LocaleManager

WHEN = datetime(2026, 10, 21, 10, 47, 12)


def make_app(locale="en", tz="UTC"):
    app = Flask(__name__)
    app.config["SECRET_KEY"] = "test"
    app.config["BABEL_DEFAULT_LOCALE"] = locale
    app.config["BABEL_SUPPORTED_LOCALES"] = [locale]
    app.config["BABEL_DEFAULT_TIMEZONE"] = tz
    LocaleManager(app)
    return app


def test_the_day_in_the_language_of_the_page():
    with make_app("en").test_request_context("/"):
        assert format_date(WHEN) == "Oct 21, 2026"
    with make_app("es").test_request_context("/"):
        assert format_date(WHEN) == "21 oct 2026"


def test_the_day_and_the_time():
    with make_app("en").test_request_context("/"):
        assert format_datetime(WHEN) == "Oct 21, 2026, 10:47 AM"
    with make_app("es").test_request_context("/"):
        assert format_datetime(WHEN) == "21 oct 2026, 10:47"


def test_a_naive_datetime_is_utc_shown_in_the_products_zone():
    with make_app("es", tz="Europe/Madrid").test_request_context("/"):
        assert format_datetime(WHEN) == "21 oct 2026, 12:47"
    aware = WHEN.replace(tzinfo=timezone.utc)
    with make_app("es", tz="Europe/Madrid").test_request_context("/"):
        assert format_datetime(aware) == "21 oct 2026, 12:47"


def test_a_date_is_a_day():
    with make_app("en").test_request_context("/"):
        assert format_date(date(2026, 1, 2)) == "Jan 2, 2026"


def test_nothing_is_empty():
    with make_app().test_request_context("/"):
        assert format_date(None) == ""
        assert format_datetime(None) == ""
        assert time_tag(None) == ""


def test_the_time_element_keeps_the_instant_and_the_full_date():
    with make_app("en", tz="Europe/Madrid").test_request_context("/"):
        tag = str(time_tag(WHEN))
    assert tag.startswith('<time datetime="2026-10-21T10:47:12Z" title="')
    assert "October 21, 2026" in tag
    assert tag.endswith(">Oct 21, 2026</time>")


def test_without_babel_the_patterns_are_english():
    with Flask(__name__).app_context():
        assert format_date(WHEN) == "21 Oct 2026"
        assert format_datetime(WHEN) == "21 Oct 2026, 10:47"


def test_the_filters_are_registered():
    app = make_app("en")
    JinjaManager(app, {})
    with app.test_request_context("/"):
        out = render_template_string(
            "{{ d | date }}|{{ d | datetime }}|{{ d | time_tag(with_time=True) }}",
            d=WHEN,
        )
    first, second, third = out.split("|")
    assert first == "Oct 21, 2026"
    assert second == "Oct 21, 2026, 10:47 AM"
    assert third.startswith("<time ") and ">Oct 21, 2026, 10:47 AM</time>" in third
