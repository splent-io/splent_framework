"""Dates as a person reads them: the language of the page, the product's
time zone, and a <time> element that keeps the instant for machines."""

from datetime import date, datetime, timezone

from flask import Flask, render_template_string

import pytest

from splent_framework.dates import (
    format_date,
    format_datetime,
    from_field,
    time_tag,
    to_field,
    utcnow,
)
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


class TestAFieldOfAForm:
    """A datetime-local field sends the time on the wall, with no zone."""

    @pytest.fixture(autouse=True)
    def madrid(self):
        app = make_app()
        app.config["TIMEZONE"] = "Europe/Madrid"
        JinjaManager(app)
        with app.test_request_context("/"):
            yield

    @pytest.mark.parametrize(
        "typed, kept",
        [
            ("2026-01-10T10:00", datetime(2026, 1, 10, 9)),
            ("2026-07-10T10:00", datetime(2026, 7, 10, 8)),
            ("2026-07-10T00:30", datetime(2026, 7, 9, 22, 30)),
        ],
    )
    def test_it_is_kept_in_utc_and_comes_back_the_same(self, typed, kept):
        assert from_field(typed) == kept
        assert to_field(kept) == typed
        assert render_template_string("{{ v | datetime_field }}", v=kept) == typed

    @pytest.mark.parametrize("empty", ["", "  ", None])
    def test_a_field_left_empty_is_none(self, empty):
        assert from_field(empty) is None
        assert to_field(None) == ""

    @pytest.mark.parametrize(
        "text", ["tomorrow", "2026-13-01T10:00", "0001-01-01T00:00+05:00"]
    )
    def test_what_is_not_a_moment_is_refused(self, text):
        with pytest.raises(ValueError):
            from_field(text)


def test_utcnow_compares_with_what_a_column_gives_back():
    before = datetime.now(timezone.utc).replace(tzinfo=None)
    now = utcnow()
    assert now.tzinfo is None
    assert before <= now <= datetime.now(timezone.utc).replace(tzinfo=None)
