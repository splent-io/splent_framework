"""Icons drawn by the server from a registered set (splent_framework.icons).

Covers:
- an icon of the default set, as inline SVG with the set's attributes
- size, extra classes, and the label that makes it an image
- another set, by set= and by "set:name"
- a name the set does not have: nothing visible, logged once, listed
- without a set, the placeholder a shell's script replaces
- what goes into attributes is escaped
- registering a file that is not there fails, naming the build to run
- the Jinja global
"""

import json

import pytest
from flask import Flask, render_template_string

from splent_framework.icons import (
    BRAND_ATTRS,
    has_icon,
    icon,
    icon_sets,
    missing_icons,
    register_icon_set,
)
from splent_framework.managers.jinja_manager import JinjaManager

DOWNLOAD = '<path d="M12 15V3" />'
GITHUB = '<path d="M12 .297c-6.63 0-12 5.373-12 12" />'


@pytest.fixture
def sets(tmp_path):
    lucide = tmp_path / "lucide.json"
    lucide.write_text(
        json.dumps({"download": DOWNLOAD, "x": '<path d="M18 6 6 18" />'})
    )
    brands = tmp_path / "brands.json"
    brands.write_text(json.dumps({"github": GITHUB}))
    return lucide, brands


@pytest.fixture
def app(sets):
    lucide, brands = sets
    app = Flask(__name__)
    app.config["TESTING"] = True
    JinjaManager(app)
    register_icon_set(app, "lucide", lucide, default=True)
    register_icon_set(app, "brands", brands, attrs=BRAND_ATTRS)
    return app


def test_an_icon_of_the_default_set(app):
    with app.app_context():
        svg = str(icon("download"))
    assert svg.startswith("<svg ")
    assert DOWNLOAD in svg
    assert 'class="splent-icon splent-icon-download"' in svg
    assert 'width="16" height="16"' in svg
    assert 'stroke="currentColor"' in svg and 'fill="none"' in svg
    assert 'aria-hidden="true" focusable="false"' in svg


def test_size_classes_and_label(app):
    with app.app_context():
        svg = str(icon("x", size=20, class_="me-1", label="Close"))
    assert 'width="20" height="20"' in svg
    assert 'class="splent-icon me-1 splent-icon-x"' in svg
    assert 'role="img" aria-label="Close"' in svg
    assert "aria-hidden" not in svg


def test_a_css_length_as_size(app):
    with app.app_context():
        assert 'width="1em" height="1em"' in str(icon("x", size="1em"))


def test_another_set_by_argument_and_by_prefix(app):
    with app.app_context():
        by_argument = str(icon("github", set="brands"))
        by_prefix = str(icon("brands:github"))
    assert by_argument == by_prefix
    assert GITHUB in by_argument
    assert 'fill="currentColor"' in by_argument
    assert "stroke=" not in by_argument


def test_a_name_the_set_lacks_draws_nothing_and_is_listed(app, caplog):
    with app.app_context():
        first = str(icon("no-such-icon"))
        icon("no-such-icon")
        listed = missing_icons()
    assert first.startswith("<svg ") and "<path" not in first
    assert listed == {("lucide", "no-such-icon")}
    assert sum("no-such-icon" in record.message for record in caplog.records) == 1


def test_without_a_set_the_placeholder_a_script_replaces():
    app = Flask(__name__)
    with app.app_context():
        assert str(icon("download")) == (
            '<i class="splent-icon splent-icon-download" data-feather="download" '
            'aria-hidden="true" focusable="false"></i>'
        )


def test_attributes_are_escaped(app):
    with app.app_context():
        svg = str(icon("x", class_='a" onload="b', label="<script>"))
    assert 'onload="b' not in svg
    assert "<script>" not in svg


def test_a_missing_file_says_what_to_build(tmp_path):
    with pytest.raises(FileNotFoundError, match="feature:compile"):
        register_icon_set(Flask(__name__), "lucide", tmp_path / "nothing.json")


def test_the_first_set_is_the_default_and_a_set_can_be_replaced(sets, tmp_path):
    lucide, brands = sets
    app = Flask(__name__)
    register_icon_set(app, "brands", brands, attrs=BRAND_ATTRS)
    other = tmp_path / "other.json"
    other.write_text(json.dumps({"github": "<circle />"}))
    register_icon_set(app, "brands", other, attrs=BRAND_ATTRS)
    with app.app_context():
        assert "<circle />" in str(icon("github"))
        assert list(icon_sets()) == ["brands"]


def test_the_jinja_global(app):
    with app.app_context():
        html = render_template_string('{{ icon("download", size=14) }}')
    assert DOWNLOAD in html and 'width="14"' in html


def test_has_icon(app):
    with app.app_context():
        assert has_icon("download")
        assert has_icon("brands:github")
        assert has_icon("github", set="brands")
        assert has_icon("github")
        assert not has_icon("github", set="lucide")
        assert not has_icon("nope:download")
        assert not has_icon("no-such-icon")


def test_a_name_the_default_set_lacks_comes_from_another(app):
    # Feather's "github" is a brand logo now: drawn from brands, as it is.
    with app.app_context():
        svg = str(icon("github"))
    assert GITHUB in svg
    assert 'fill="currentColor"' in svg
    assert missing_icons(app) == set()


def test_a_set_named_is_the_only_one_looked_in(app):
    with app.app_context():
        svg = str(icon("github", set="lucide"))
    assert GITHUB not in svg
    assert ("lucide", "github") in missing_icons(app)
