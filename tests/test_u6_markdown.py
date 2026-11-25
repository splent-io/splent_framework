"""The sanitiser's guarantees that the rest of test_markdown.py does not pin.

Every assertion here parses the output with html.parser rather than
searching it for substrings: what matters is which elements and attributes
a browser would build, and a string test can be fooled by text that merely
looks like markup.
"""

from html.parser import HTMLParser

import pytest

from splent_framework.markdown import render_markdown


class _Elements(HTMLParser):
    def __init__(self):
        super().__init__()
        self.elements = []

    def handle_starttag(self, tag, attrs):
        self.elements.append((tag, dict(attrs)))

    handle_startendtag = handle_starttag


def _parse(html):
    parser = _Elements()
    parser.feed(str(html))
    parser.close()
    return parser.elements


def _tags(html, name):
    return [attrs for tag, attrs in _parse(html) if tag == name]


class TestTheNewTabRewriteCannotOpenATag:
    """nh3 keeps a literal '>' inside a quoted attribute value. A rewrite
    after the sanitiser that stopped at the first '>' closed the tag there
    and turned the rest of the value into live markup."""

    @pytest.mark.parametrize("attribute", ["class", "id", "hreflang"])
    def test_an_attribute_holding_a_bracket_cannot_open_a_tag(self, attribute):
        body = (
            f'<a href="https://e.com" {attribute}="x><img src=x '
            f'onerror=alert(1)>">t</a>'
        )
        html = render_markdown(body, external_links_new_tab=True)

        elements = _parse(html)
        assert [tag for tag, _ in elements if tag == "img"] == []
        for _, attrs in elements:
            assert "onerror" not in attrs

        (link,) = _tags(html, "a")
        assert link["href"] == "https://e.com"
        assert link["target"] == "_blank"
        assert "noopener" in link["rel"]

    def test_an_ordinary_external_link_still_opens_beside_the_page(self):
        (link,) = _tags(render_markdown("[m](https://vagrantup.com)", True), "a")
        assert link["target"] == "_blank"
        assert "noopener" in link["rel"]

    def test_a_class_that_mentions_target_does_not_stop_the_rewrite(self):
        """Whether a link already has a target is a question about the
        attribute's name, not about any text inside the tag."""
        html = render_markdown('<a href="https://e.com" class="target=">t</a>', True)
        (link,) = _tags(html, "a")
        assert link["target"] == "_blank"

    def test_a_class_that_mentions_an_external_href_marks_nothing(self):
        html = render_markdown(
            '<a href="/local" class="href=&quot;https://e.com&quot;">t</a>', True
        )
        (link,) = _tags(html, "a")
        assert "target" not in link

    def test_a_link_inside_the_site_is_left_alone(self):
        (link,) = _tags(render_markdown("[lab](/cursos/se101/lab-5)", True), "a")
        assert "target" not in link


class TestInputsAreOnlyCheckboxes:
    @pytest.mark.parametrize(
        "body",
        [
            '<input type="password">',
            '<input type="text" checked>',
            "<input>",
            '<input type="checkbox">',
        ],
    )
    def test_an_input_that_is_not_a_checkbox_is_refused(self, body):
        inputs = _tags(render_markdown(body), "input")
        assert inputs
        for attrs in inputs:
            assert attrs.get("type") == "checkbox"
            assert "disabled" in attrs

    def test_a_task_list_keeps_its_checked_state(self):
        inputs = _tags(render_markdown("- [x] done\n- [ ] pending"), "input")
        assert len(inputs) == 2
        assert "checked" in inputs[0]
        assert "checked" not in inputs[1]
        for attrs in inputs:
            assert attrs.get("type") == "checkbox"
            assert "disabled" in attrs


class TestGenericAttributes:
    def test_a_title_and_lang_attribute_survive(self):
        """ammonia allows them on every element by default, and passing an
        attribute list to nh3 replaces that default, so they are listed."""
        html = render_markdown('<abbr title="HyperText" lang="en">HTML</abbr>')
        (abbr,) = _tags(html, "abbr")
        assert abbr["title"] == "HyperText"
        assert abbr["lang"] == "en"

    def test_an_event_handler_is_still_stripped(self):
        html = render_markdown('<abbr title="x" onclick="alert(1)">y</abbr>')
        (abbr,) = _tags(html, "abbr")
        assert "onclick" not in abbr
