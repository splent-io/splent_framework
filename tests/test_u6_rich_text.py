"""sanitize_html, the cleaner behind the rich_text filter.

Stored HTML reaches public pages through it, so what it takes away is
tested by parsing the output with html.parser, the way a browser would
build it, rather than by searching for substrings that text could merely
look like. What it keeps is tested by exact equality: an editor's markup
comes back character for character.
"""

from html.parser import HTMLParser

import pytest
from markupsafe import Markup

from splent_framework.rich_text import (
    ALLOWED_TAGS,
    DROPPED_WITH_CONTENT,
    LINK_REL,
    sanitize_html,
)
from splent_framework.rich_text import sanitize


class _Document(HTMLParser):
    def __init__(self):
        super().__init__()
        self.elements = []
        self.text = []

    def handle_starttag(self, tag, attrs):
        self.elements.append((tag, dict(attrs)))

    handle_startendtag = handle_starttag

    def handle_data(self, data):
        self.text.append(data)


def _parse(html):
    document = _Document()
    document.feed(str(html))
    document.close()
    return document


def _elements(html):
    return _parse(html).elements


def _tags(html, name):
    return [attrs for tag, attrs in _elements(html) if tag == name]


def _attribute_names(html):
    return {name for _, attrs in _elements(html) for name in attrs}


# A body using every element and attribute the list keeps, written the way
# nh3 writes it back, so cleaning it must change nothing at all.
EVERYTHING_ALLOWED = (
    '<h2 lang="en">Programme</h2><h3>Day one</h3><h4>Morning</h4>'
    "<h5>Talks</h5><h6>Room A</h6>"
    '<p title="intro">An <strong>open</strong> day with <em>talks</em>, '
    "<b>workshops</b> and <i>demos</i>, <u>free</u> and <s>paid</s>, "
    "see <code>schedule.pdf</code><br>and <span>more</span>.</p>"
    "<ul><li>One</li><li>Two</li></ul><ol><li>First</li></ol>"
    "<blockquote><p>Quoted.</p></blockquote>"
    "<pre><code>if a &lt; b:\n    print(a)</code></pre><hr>"
    "<figure>"
    '<img src="/media/1/poster.png" alt="Poster" width="640" height="360">'
    "<figcaption>The poster</figcaption></figure>"
    '<p><img src="https://example.org/logo.png" alt="Logo"></p>'
    "<table><caption>Times</caption>"
    '<thead><tr><th scope="col" colspan="2">Slot</th></tr></thead>'
    '<tbody><tr><td rowspan="2">9:00</td><td>Opening</td></tr></tbody>'
    "<tfoot><tr><td>End</td></tr></tfoot></table>"
    '<div><p><a href="https://example.org/" target="_blank" '
    f'rel="{LINK_REL}">Site</a>, '
    f'<a href="mailto:info@example.org" rel="{LINK_REL}">mail</a>, '
    f'<a href="/events/2" rel="{LINK_REL}">next</a> '
    f'<a href="#top" rel="{LINK_REL}">top</a></p></div>'
    "<p>Caf&eacute;s &amp; more&nbsp;soon</p>"
)


class TestWhatItKeeps:
    def test_allowed_markup_survives_unchanged(self):
        assert sanitize_html(EVERYTHING_ALLOWED) == EVERYTHING_ALLOWED.replace(
            "&eacute;", "\u00e9"
        )

    def test_the_sample_uses_every_allowed_element(self):
        """So the test above covers the whole list, and an element added to
        it is added to the sample too."""
        assert {tag for tag, _ in _elements(EVERYTHING_ALLOWED)} == ALLOWED_TAGS

    def test_plain_text_is_escaped_not_dropped(self):
        assert sanitize_html("1 < 2 & 3 > 2") == "1 &lt; 2 &amp; 3 &gt; 2"


class TestWhatItTakesAway:
    def test_a_script_goes_with_its_source(self):
        html = sanitize_html("<p>a</p><script>alert(1)</script><p>b</p>")
        assert _tags(html, "script") == []
        assert "alert" not in "".join(_parse(html).text)
        assert html == "<p>a</p><p>b</p>"

    def test_a_style_element_goes_with_its_rules(self):
        html = sanitize_html("<style>body{display:none}</style><p>a</p>")
        assert html == "<p>a</p>"

    @pytest.mark.parametrize(
        "body",
        [
            '<p onclick="alert(1)">x</p>',
            '<img src="/a.png" onerror="alert(1)">',
            '<a href="/x" onmouseover="alert(1)">x</a>',
            '<div onload="alert(1)" onfocus="alert(1)">x</div>',
            '<span ONCLICK="alert(1)">x</span>',
            '<td onclick="alert(1)">x</td>',
        ],
    )
    def test_event_handlers_are_stripped(self, body):
        names = _attribute_names(sanitize_html(body))
        assert not any(name.startswith("on") for name in names)

    @pytest.mark.parametrize(
        "href",
        [
            "javascript:alert(1)",
            "JAVASCRIPT:alert(1)",
            " javascript:alert(1)",
            "java\tscript:alert(1)",
            "&#106;avascript:alert(1)",
            "&#x6A;&#x61;vascript:alert(1)",
            "vbscript:msgbox(1)",
            "data:text/html;base64,PHNjcmlwdD5hbGVydCgxKTwvc2NyaXB0Pg==",
            "DATA:text/html,<script>alert(1)</script>",
        ],
    )
    def test_javascript_and_data_links_lose_their_href(self, href):
        (link,) = _tags(sanitize_html(f'<a href="{href}">x</a>'), "a")
        assert "href" not in link

    @pytest.mark.parametrize(
        "href",
        [
            "tel:+34954000000",
            "ftp://ftp.example.org/file.txt",
            "sms:+34600000000",
            "irc://irc.example.org/channel",
            "xmpp:someone@example.org",
        ],
    )
    def test_a_link_with_a_scheme_outside_the_list_loses_its_href(self, href):
        """nh3's own default list takes every one of these, so this is what
        passing ALLOWED_URL_SCHEMES changes."""
        (link,) = _tags(sanitize_html(f'<a href="{href}">x</a>'), "a")
        assert "href" not in link

    def test_an_image_over_ftp_loses_its_src(self):
        (image,) = _tags(
            sanitize_html('<img src="ftp://ftp.example.org/a.png" alt="a">'), "img"
        )
        assert "src" not in image

    @pytest.mark.parametrize(
        "src",
        [
            "javascript:alert(1)",
            "data:image/png;base64,iVBORw0KGgo=",
            "data:image/svg+xml,<svg onload=alert(1)>",
            "mailto:someone@example.org",
            "ma\tilto:someone@example.org",
        ],
    )
    def test_an_image_takes_only_http_or_a_site_path(self, src):
        (image,) = _tags(sanitize_html(f'<img src="{src}" alt="a">'), "img")
        assert "src" not in image
        assert image["alt"] == "a"

    @pytest.mark.parametrize(
        "src",
        ["/media/1.png", "media/1.png", "http://e.org/1.png", "https://e.org/1.png"],
    )
    def test_an_image_from_the_site_or_over_http_keeps_its_src(self, src):
        (image,) = _tags(sanitize_html(f'<img src="{src}">'), "img")
        assert image["src"] == src

    @pytest.mark.parametrize("tag", ["p", "span", "div", "img", "a", "td", "h2"])
    def test_style_attributes_are_stripped(self, tag):
        html = sanitize_html(
            f'<{tag} style="position:fixed;inset:0;background:url(x)">x</{tag}>'
        )
        assert "style" not in _attribute_names(html)

    @pytest.mark.parametrize(
        "body",
        [
            '<iframe src="https://example.org/crossword.html"></iframe>',
            '<iframe srcdoc="<script>alert(1)</script>"></iframe>',
            '<iframe src="javascript:alert(1)">fallback <b>text</b></iframe>',
        ],
    )
    def test_iframes_are_stripped_with_their_content(self, body):
        html = sanitize_html(f"<p>before</p>{body}<p>after</p>")
        assert html == "<p>before</p><p>after</p>"

    @pytest.mark.parametrize(
        "body, gone",
        [
            ('<object data="/x.swf">x</object>', "object"),
            ('<embed src="/x.swf">', "embed"),
            ('<form action="https://evil.example"><input name="pw"></form>', "form"),
            ('<form action="https://evil.example"><input name="pw"></form>', "input"),
            ("<svg><script>alert(1)</script></svg>", "svg"),
            ("<math><mi>x</mi></math>", "math"),
            ('<base href="https://evil.example/">', "base"),
            (
                '<meta http-equiv="refresh" content="0;url=https://evil.example">',
                "meta",
            ),
            ('<link rel="stylesheet" href="https://evil.example/x.css">', "link"),
            ("<h1>Second title</h1>", "h1"),
        ],
    )
    def test_elements_outside_the_list_are_stripped(self, body, gone):
        assert _tags(sanitize_html(body), gone) == []

    def test_an_element_outside_the_list_leaves_its_words(self):
        assert sanitize_html("<h1>Title</h1><font>old</font>") == "Titleold"

    @pytest.mark.parametrize("tag", sorted(DROPPED_WITH_CONTENT))
    def test_what_a_browser_never_shows_goes_with_its_content(self, tag):
        assert sanitize_html(f"<p>a</p><{tag}>hidden</{tag}>") == "<p>a</p>"

    def test_class_and_id_are_stripped(self):
        html = sanitize_html(
            '<p class="position-fixed top-0 w-100 h-100" id="csrf_token">x</p>'
            '<figure class="wp-block-image aligncenter"><img class="wp-image-9" '
            'src="/a.png"></figure>'
        )
        names = _attribute_names(html)
        assert "class" not in names
        assert "id" not in names

    def test_html_comments_are_stripped(self):
        assert sanitize_html("<p>a<!-- <script>alert(1)</script> --></p>") == "<p>a</p>"

    def test_a_target_other_than_a_new_tab_is_stripped(self):
        for target in ("_top", "_parent", "_self", "named"):
            (link,) = _tags(sanitize_html(f'<a href="/x" target="{target}">x</a>'), "a")
            assert "target" not in link

    def test_an_attribute_holding_a_bracket_cannot_open_a_tag(self):
        html = sanitize_html(
            '<a href="/x" title="x><img src=x onerror=alert(1)>">t</a>'
        )
        assert _tags(html, "img") == []
        assert "onerror" not in _attribute_names(html)


class TestLinks:
    @pytest.mark.parametrize(
        "href", ["https://example.org", "http://example.org", "mailto:a@example.org"]
    )
    def test_an_external_link_carries_noopener_noreferrer(self, href):
        (link,) = _tags(sanitize_html(f'<a href="{href}" target="_blank">x</a>'), "a")
        assert link["rel"] == "noopener noreferrer"
        assert link["href"] == href
        assert link["target"] == "_blank"

    @pytest.mark.parametrize("rel", ["opener", "nofollow", "noopener opener"])
    def test_a_stored_rel_cannot_take_noopener_away(self, rel):
        body = f'<a href="https://example.org" target="_blank" rel="{rel}">x</a>'
        (link,) = _tags(sanitize_html(body), "a")
        assert link["rel"] == "noopener noreferrer"


class TestIdempotence:
    @pytest.mark.parametrize(
        "body",
        [
            EVERYTHING_ALLOWED,
            '<p onclick="x" style="color:red" class="c">a</p><script>b</script>',
            '<a href="javascript:alert(1)" target="_top" rel="opener">x</a>',
            '<img src="data:image/png;base64,AA" alt="a"><img src="mailto:x">',
            "<p><div>misnested</div></p><table><p>fostered</p><tr><td>c</td></tr>",
            "<ul><li>one<li>two</ul><p>unclosed",
            "<h1>Title</h1><iframe>x</iframe><font>y</font>",
            "&lt;script&gt;alert(1)&lt;/script&gt; &amp;amp; &nbsp;",
            '<a href="https://e.org" title="x><img src=x onerror=alert(1)>">t</a>',
            "",
        ],
    )
    def test_cleaning_a_cleaned_body_changes_nothing(self, body):
        once = sanitize_html(body)
        assert sanitize_html(once) == once

    @pytest.mark.parametrize(
        "body",
        [
            # nh3 unwraps the boundary and keeps the p inside, which the
            # next parse splits into three paragraphs.
            "<p><object><p>x</p></object></p>",
            "<p><applet><p>x</p></applet></p>",
            "<p><button><p>x</p></button></p>",
            "<p><marquee><p>x</p></marquee></p>",
            "<h2><object><h3>x</h3></object></h2>",
            "<li><object><li>x</li></object></li>",
            '<a href="/a"><object><a href="/b">x</a></object></a>',
            '<a href="/x"><object><p><a href="/y">t</a></p></object></a>',
            "<pre><object>\nx</object></pre>",
        ],
    )
    def test_a_misnested_body_settles(self, body):
        once = sanitize_html(body)
        assert sanitize_html(once) == once

    @pytest.mark.parametrize(
        "body", ["<pre>\nx</pre>", "<pre>\n\nx</pre>", '<pre title="t">\n\n\nx</pre>']
    )
    def test_a_pre_that_starts_with_a_newline_settles(self, body):
        once = sanitize_html(body)
        assert sanitize_html(once) == once

    def test_a_pre_keeps_the_blank_line_it_starts_with(self):
        """The parser drops one newline right after <pre>, so the second is
        a blank line on the page, and it is still there after cleaning."""
        assert sanitize_html("<pre>\n\nx</pre>") == "<pre>\n\nx</pre>"

    def test_a_pre_inside_an_attribute_is_left_alone(self):
        html = sanitize_html('<p title="<pre>\nx">t</p>')
        assert _tags(html, "p") == [{"title": "<pre>\nx"}]
        assert sanitize_html(html) == html

    def test_a_body_that_does_not_settle_keeps_its_words(self, monkeypatch):
        """With one pass allowed, the object case is still changing when the
        passes run out, so it is reduced to its text, which is settled."""
        monkeypatch.setattr(sanitize, "MAX_PASSES", 1)
        once = sanitize_html("<p><object><p>x</p><b>1 &lt; 2</b></object></p>")
        assert once == "x1 &lt; 2"
        assert sanitize_html(once) == once

    def test_a_stray_bracket_in_nh3_output_is_shown_as_text(self):
        """nh3 never writes one, and the settling step would rather show it
        than guess at a tag."""
        assert sanitize._settle("<pre>\nx</pre>< y") == "<pre>\n\nx</pre>&lt; y"

    def test_the_newline_is_only_restored_when_nh3_drops_it(self, monkeypatch):
        monkeypatch.setattr(sanitize, "_PRE_LOSES_ITS_NEWLINE", False)
        assert sanitize._settle("<pre>\nx</pre>") == "<pre>\nx</pre>"


class TestValues:
    def test_the_result_is_markup(self):
        assert isinstance(sanitize_html("<p>a</p>"), Markup)

    def test_none_is_an_empty_body(self):
        result = sanitize_html(None)
        assert isinstance(result, Markup)
        assert result == ""

    def test_an_empty_string_is_an_empty_body(self):
        assert sanitize_html("") == Markup("")

    def test_a_value_that_is_not_a_string_is_read_as_one(self):
        assert sanitize_html(42) == "42"

    def test_markup_is_cleaned_all_the_same(self):
        """Being Markup says someone decided a value could be shown, not that
        it was cut down to this list."""
        assert sanitize_html(Markup("<p>a</p><script>b</script>")) == "<p>a</p>"
