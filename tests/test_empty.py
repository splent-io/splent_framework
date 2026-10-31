"""What a page or a list says when it has nothing to show (D4)."""

from flask import Flask, render_template_string

from splent_framework.empty import empty_state
from splent_framework.managers.jinja_manager import JinjaManager


def test_a_title_alone():
    html = str(empty_state("Nothing yet"))
    assert 'class="splent-empty text-center py-5" role="status"' in html
    assert ">Nothing yet</p>" in html
    assert "<a " not in html and "splent-empty-text" not in html


def test_the_text_and_one_action():
    html = str(empty_state("No datasets", "Upload one.", action=("/upload", "Upload")))
    assert ">Upload one.</p>" in html
    assert '<a class="btn btn-primary" href="/upload">Upload</a>' in html


def test_every_value_is_escaped():
    html = str(empty_state("<b>x</b>", "<script>", action=('/a"b', "<i>go</i>")))
    assert "<b>" not in html and "<script>" not in html and "<i>" not in html
    assert 'href="/a&#34;b"' in html


def test_compact_for_a_card():
    html = str(empty_state("Nothing", compact=True))
    assert "py-3" in html and "fs-6" in html


def test_the_global_is_registered():
    app = Flask(__name__)
    JinjaManager(app, {})
    with app.test_request_context("/"):
        out = render_template_string("{{ empty_state('Nothing here') }}")
    assert ">Nothing here</p>" in out
