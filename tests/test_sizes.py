"""Sizes as a person reads them (W14)."""

from flask import Flask, render_template_string

from splent_framework.managers.jinja_manager import JinjaManager
from splent_framework.sizes import format_size


def test_bytes_under_a_kilobyte():
    assert format_size(0) == "0 bytes"
    assert format_size(1) == "1 byte"
    assert format_size(1023) == "1023 bytes"


def test_one_decimal_at_most_and_none_when_it_is_zero():
    assert format_size(1024) == "1 KB"
    assert format_size(1536) == "1.5 KB"
    assert format_size(1500) == "1.5 KB"
    assert format_size(5 * 1024**2) == "5 MB"
    assert format_size(int(2.25 * 1024**3)) == "2.2 GB"


def test_nothing_is_empty():
    assert format_size(None) == ""


def test_the_filter_is_registered():
    app = Flask(__name__)
    JinjaManager(app, {})
    with app.test_request_context("/"):
        assert render_template_string("{{ n | filesize }}", n=1536) == "1.5 KB"
