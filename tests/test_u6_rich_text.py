"""sanitize_html, the cleaner behind the rich_text filter.

Stored HTML reaches public pages through it, so what it takes away is
tested by parsing the output with html.parser, the way a browser would
build it, rather than by searching for substrings that text could merely
look like. What it keeps is tested by exact equality: an editor's markup
comes back character for character.
"""

from html.parser import HTMLParser

import pytest
from flask import Flask
from markupsafe import Markup

from splent_framework.rich_text import (
    ALLOWED_TAGS,
    DROPPED_WITH_CONTENT,
    EMBED_ATTRIBUTES,
    EMBED_FORCED_ATTRIBUTES,
    EMBED_HOSTS_SETTING,
    LINK_REL,
    sanitize_html,
    is_safe_url,
    safe_url,
)
from splent_framework.rich_text import sanitize


@pytest.fixture(autouse=True)
def _no_embed_hosts_in_the_environment(monkeypatch):
    """The container running the suite may set the variable for a product,
    and every test here says which hosts it means."""
    monkeypatch.delenv(EMBED_HOSTS_SETTING, raising=False)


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


# ── Embedded players ─────────────────────────────────────────────────────

HOSTS = ["www.youtube.com", "player.vimeo.com"]
VIDEO = "https://www.youtube.com/embed/abc"
FORCED = "".join(f' {name}="{value}"' for name, value in EMBED_FORCED_ATTRIBUTES)


def _embeds(body, hosts=HOSTS):
    return _tags(sanitize_html(body, embed_hosts=hosts), "iframe")


class TestEmbeds:
    def test_the_forced_attributes_are_the_documented_ones(self):
        assert FORCED == (
            ' sandbox="allow-scripts allow-same-origin allow-popups'
            ' allow-presentation" loading="lazy"'
            ' referrerpolicy="strict-origin-when-cross-origin"'
        )

    def test_a_listed_host_is_kept_with_the_forced_attributes(self):
        assert (
            sanitize_html(f'<p>a</p><iframe src="{VIDEO}"></iframe>', embed_hosts=HOSTS)
            == f'<p>a</p><iframe src="{VIDEO}"{FORCED}></iframe>'
        )

    def test_a_player_embed_code_keeps_only_what_the_list_allows(self):
        """What a video host's share button writes, plus what a body could
        add to it. The sandbox, loading and referrer policy are replaced,
        the rest of what is not on the list goes."""
        body = (
            '<iframe width="560" height="315" '
            'src="https://www.youtube.com/embed/abc?si=x&amp;t=1" '
            'title="A &quot;talk&quot;" frameborder="0" allow="accelerometer; '
            "autoplay; clipboard-write; encrypted-media; gyroscope; "
            'picture-in-picture; web-share" referrerpolicy="unsafe-url" '
            'allowfullscreen sandbox="allow-top-navigation allow-scripts" '
            'loading="eager" lang="en" style="position:fixed" onload="alert(1)" '
            'srcdoc="&lt;script&gt;alert(1)&lt;/script&gt;" name="n" id="i" '
            'class="c">fallback <b>text</b></iframe>'
        )
        assert sanitize_html(body, embed_hosts=HOSTS) == (
            '<iframe src="https://www.youtube.com/embed/abc?si=x&amp;t=1" '
            'width="560" height="315" title="A &quot;talk&quot;" '
            'allow="encrypted-media; picture-in-picture" allowfullscreen=""'
            f"{FORCED}></iframe>"
        )
        (frame,) = _embeds(body)
        assert set(frame) == set(EMBED_ATTRIBUTES) | {
            name for name, _ in EMBED_FORCED_ATTRIBUTES
        }

    @pytest.mark.parametrize(
        "allow, kept",
        [
            (
                "fullscreen *; picture-in-picture 'self'",
                "fullscreen; picture-in-picture",
            ),
            ("FULLSCREEN;; fullscreen", "fullscreen"),
            ("encrypted-media https://evil.example", "encrypted-media"),
            ("autoplay; camera; microphone; geolocation", None),
        ],
    )
    def test_allow_keeps_only_the_safe_permissions(self, allow, kept):
        (frame,) = _embeds(f'<iframe src="{VIDEO}" allow="{allow}"></iframe>')
        assert frame.get("allow") == kept

    def test_an_unlisted_host_is_removed_with_its_content(self):
        html = sanitize_html(
            '<p>before</p><iframe src="https://evil.example/x">fallback '
            "<b>text</b></iframe><p>after</p>",
            embed_hosts=HOSTS,
        )
        assert html == "<p>before</p><p>after</p>"

    @pytest.mark.parametrize(
        "src",
        [
            "http://www.youtube.com/embed/abc",
            "javascript:alert(1)",
            "JaVaScRiPt:alert(1)",
            "data:text/html,<script>alert(1)</script>",
            "data:text/html;base64,PHNjcmlwdD5hbGVydCgxKTwvc2NyaXB0Pg==",
            "/embed/abc",
            "embed/abc",
            "//www.youtube.com/embed/abc",
            "https:www.youtube.com/embed/abc",
            "https:/www.youtube.com/embed/abc",
            # Another host that merely contains or ends with a listed one.
            "https://www.youtube.com.evil.example/embed/abc",
            "https://evil.example/www.youtube.com/embed/abc",
            "https://evilwww.youtube.com/embed/abc",
            # A subdomain or the parent of a listed host is another host.
            "https://m.www.youtube.com/embed/abc",
            "https://youtube.com/embed/abc",
            # Userinfo, either way round.
            "https://user@www.youtube.com/embed/abc",
            "https://www.youtube.com@evil.example/embed/abc",
            "https://www.youtube.com:pw@evil.example/embed/abc",
            # What a browser reads differently from the text.
            "https://evil.example\\@www.youtube.com/embed/abc",
            "https://evil.example\\.www.youtube.com/embed/abc",
            " https://www.youtube.com/embed/abc",
            "https://www.you&#9;tube.com/embed/abc",
            "https://www.youtube.com&#10;.evil.example/embed/abc",
            "https://www.youtube.com%2eevil.example/embed/abc",
            "https://www.youtube.com%2F@evil.example/embed/abc",
            "https://www.yout\u03bfube.com/embed/abc",
            "https://[::1]/embed/abc",
            # A trailing dot, and a port.
            "https://www.youtube.com./embed/abc",
            "https://www.youtube.com:8443/embed/abc",
        ],
    )
    def test_an_address_off_the_list_is_removed(self, src):
        html = sanitize_html(
            f'<p>a</p><iframe src="{src}">fallback</iframe><p>b</p>',
            embed_hosts=HOSTS,
        )
        assert html == "<p>a</p><p>b</p>"

    @pytest.mark.parametrize(
        "src",
        [
            "HTTPS://WWW.YOUTUBE.COM/embed/abc",
            "https://WWW.YouTube.com/embed/abc",
            "https://player.vimeo.com/video/1?h=2#t=3",
            "https://www.youtube.com",
            "https://www.youtube.com?x=1",
            "https://www.youtube.com#x",
        ],
    )
    def test_a_listed_host_is_matched_whatever_its_case(self, src):
        (frame,) = _embeds(f'<iframe src="{src}"></iframe>')
        assert frame["src"] == src
        assert frame["sandbox"] == dict(EMBED_FORCED_ATTRIBUTES)["sandbox"]

    def test_an_entry_is_matched_whatever_its_case(self):
        (frame,) = _embeds(f'<iframe src="{VIDEO}"></iframe>', [" WWW.YouTube.COM "])
        assert frame["src"] == VIDEO

    @pytest.mark.parametrize(
        "body",
        [
            "<iframe></iframe>",
            '<iframe srcdoc="&lt;script&gt;alert(1)&lt;/script&gt;"></iframe>',
            '<iframe name="x" title="t">fallback</iframe>',
        ],
    )
    def test_an_iframe_with_no_src_is_removed(self, body):
        assert sanitize_html(f"<p>a</p>{body}", embed_hosts=HOSTS) == "<p>a</p>"

    def test_what_a_kept_iframe_held_goes(self):
        html = sanitize_html(
            f'<iframe src="{VIDEO}"><script>alert(1)</script><pre>\nx</iframe>',
            embed_hosts=HOSTS,
        )
        assert html == f'<iframe src="{VIDEO}"{FORCED}></iframe>'

    def test_an_unclosed_iframe_takes_the_rest_of_the_body_with_it(self):
        """A browser reads everything after an unclosed iframe as its
        fallback and never shows it, so the page loses nothing it showed."""
        html = sanitize_html(
            f'<p>a</p><iframe src="{VIDEO}">rest <b>of</b> the body',
            embed_hosts=HOSTS,
        )
        assert html == f'<p>a</p><iframe src="{VIDEO}"{FORCED}></iframe>'

    @pytest.mark.parametrize("hosts", [None, [], "", " , "])
    def test_no_iframe_is_kept_when_no_host_is_listed(self, hosts):
        assert _embeds(f'<iframe src="{VIDEO}"></iframe>', hosts) == []

    @pytest.mark.parametrize(
        "body",
        [
            f'<iframe src="{VIDEO}" width="560" allow="fullscreen" '
            "allowfullscreen></iframe>",
            f'<p>a<iframe src="{VIDEO}" title="t">x</iframe>b</p>',
            f'<p><object><iframe src="{VIDEO}"></iframe><p>x</p></object></p>',
            f'<table><iframe src="{VIDEO}"></iframe><tr><td>c</td></tr></table>',
            '<iframe src="https://evil.example/">x</iframe><pre>\n\ny</pre>',
            f'<iframe src="{VIDEO}">&lt;/iframe&gt;<p title="</iframe>">',
            f'<iframe src="{VIDEO}">unclosed <pre>\n',
        ],
    )
    def test_cleaning_a_cleaned_body_with_embeds_changes_nothing(self, body):
        once = sanitize_html(body, embed_hosts=HOSTS)
        assert sanitize_html(once, embed_hosts=HOSTS) == once


class TestEmbedHostsSetting:
    """RICH_TEXT_EMBED_HOSTS, read when the filter runs."""

    def test_the_app_config_names_the_hosts(self):
        app = Flask(__name__)
        app.config[EMBED_HOSTS_SETTING] = ["www.youtube.com"]
        with app.app_context():
            assert _tags(sanitize_html(f'<iframe src="{VIDEO}"></iframe>'), "iframe")

    def test_it_is_read_at_call_time(self):
        app = Flask(__name__)
        body = f'<iframe src="{VIDEO}"></iframe>'
        with app.app_context():
            app.config[EMBED_HOSTS_SETTING] = ["www.youtube.com"]
            assert sanitize_html(body) != ""
            app.config[EMBED_HOSTS_SETTING] = []
            assert sanitize_html(body) == ""

    def test_a_comma_separated_string_names_the_hosts(self):
        """What [tool.splent.config] writes into the environment for a TOML
        list, and what a config.py may copy from it."""
        app = Flask(__name__)
        app.config[EMBED_HOSTS_SETTING] = "player.vimeo.com, www.youtube.com"
        with app.app_context():
            assert _tags(sanitize_html(f'<iframe src="{VIDEO}"></iframe>'), "iframe")

    def test_the_environment_is_read_when_the_app_config_says_nothing(
        self, monkeypatch
    ):
        monkeypatch.setenv(EMBED_HOSTS_SETTING, "player.vimeo.com,www.youtube.com")
        body = f'<iframe src="{VIDEO}"></iframe>'
        with Flask(__name__).app_context():
            assert _tags(sanitize_html(body), "iframe")
        assert _tags(sanitize_html(body), "iframe")

    def test_the_app_config_comes_before_the_environment(self, monkeypatch):
        monkeypatch.setenv(EMBED_HOSTS_SETTING, "www.youtube.com")
        app = Flask(__name__)
        app.config[EMBED_HOSTS_SETTING] = ""
        with app.app_context():
            assert sanitize_html(f'<iframe src="{VIDEO}"></iframe>') == ""

    def test_the_argument_comes_before_the_setting(self, monkeypatch):
        monkeypatch.setenv(EMBED_HOSTS_SETTING, "www.youtube.com")
        body = f'<iframe src="{VIDEO}"></iframe>'
        assert sanitize_html(body, embed_hosts=[]) == ""
        assert sanitize_html(body, embed_hosts="") == ""


class TestSafeUrl:
    """is_safe_url and safe_url, for stored addresses in href or src."""

    @pytest.mark.parametrize(
        "url",
        [
            "https://example.org",
            "http://example.org/x",
            "mailto:a@example.org",
            "/relative/path",
            "relative/path",
            "#anchor",
            "?q=1",
            "//example.org/protocol-relative",
            "HTTPS://EXAMPLE.ORG",
            "",
            None,
        ],
    )
    def test_kept(self, url):
        assert is_safe_url(url) is True
        assert safe_url(url) == ("" if url is None else url)

    @pytest.mark.parametrize(
        "url",
        [
            "javascript:alert(1)",
            "JAVASCRIPT:alert(1)",
            "  javascript:alert(1)",
            "\x00javascript:alert(1)",
            "java\nscript:alert(1)",
            "java\tscript:alert(1)",
            "vbscript:msgbox(1)",
            "data:text/html;base64,PHNjcmlwdD4=",
            "tel:+34000000000",
            "ftp://example.org/file",
            "file:///etc/passwd",
        ],
    )
    def test_refused(self, url):
        assert is_safe_url(url) is False
        assert safe_url(url) == ""

    def test_the_result_is_text_the_template_escapes(self):
        assert not isinstance(safe_url('https://e.org/"><b>'), Markup)
