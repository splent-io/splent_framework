# splent_framework/rich_text/sanitize.py
#
# One cleaner for the HTML a feature stores and shows again.
#
# Event and edition descriptions, about sections, legal pages, posts,
# projects, tools, team bios and survey texts are written in a rich text
# editor or imported from an old site, stored as HTML and rendered on public
# pages. Marking that HTML safe runs whatever it contains, and the people
# who may edit it are not all people a visitor should have to trust: an
# edition's staff edit its events and its edition with the plain "user"
# role. A template that shows stored HTML passes it through the
# ``rich_text`` filter, and the filter is this function.
#
# It is not render_markdown's allowlist, on purpose. That one starts from
# nh3's broad default and keeps class and id, because its input is markup
# the framework's own renderer and highlighter produced from markdown. This
# one receives HTML straight from an editor or an import, so it keeps what
# the catalog's editors write and nothing else.

import re

import nh3
from markupsafe import Markup

# ── The allowlist ────────────────────────────────────────────────────────

# What the post feature's editor writes and lets through on paste, plus
# what bodies imported from WordPress use for the same things.
#
# No h1: a page's title is its h1, and the editor already turns a pasted h1
# into an h2. A stored h1 keeps its text and loses the tag.
#
# b and i are how imported bodies write bold and italic, some sixty times
# across the migrated sites. The editor writes strong and em instead, and
# leaving b and i out would keep the words but lose the emphasis.
ALLOWED_TAGS = frozenset(
    {
        # Blocks
        "p",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "ul",
        "ol",
        "li",
        "blockquote",
        "pre",
        "hr",
        "br",
        "figure",
        "figcaption",
        "table",
        "caption",
        "thead",
        "tbody",
        "tfoot",
        "tr",
        "th",
        "td",
        "div",
        # Inline
        "a",
        "img",
        "strong",
        "em",
        "b",
        "i",
        "u",
        "s",
        "code",
        "span",
    }
)

# No style, no event handler, no class and no id on anything.
#
# Nothing in the catalog styles the classes stored bodies carry (the
# WordPress imports bring wp-block-image, aligncenter and
# has-text-align-center), and the editor removes them from pasted markup.
# Kept, a class would let a body borrow the site's own stylesheet, a fixed
# full screen overlay built from the layout utilities, or a selector some
# script binds behaviour to. An id names a property on window, so a body
# could shadow a global a script reads. No stored body links to an anchor
# inside itself, so dropping id costs nothing.
#
# lang and title describe text and do nothing else. width and height on an
# image let the browser keep its space while it loads, and the theme caps
# both (max-width 100%, height auto). colspan, rowspan and scope are what a
# table needs to keep its shape and to be read aloud correctly.
ALLOWED_ATTRIBUTES = {
    "*": frozenset({"lang", "title"}),
    "a": frozenset({"href"}),
    "img": frozenset({"src", "alt", "width", "height"}),
    "th": frozenset({"colspan", "rowspan", "scope"}),
    "td": frozenset({"colspan", "rowspan"}),
}

# A link may open in a new tab, as the links imported from WordPress do.
# _blank is the only target an editor writes, so it is the only one kept,
# and a link aimed at _top, _parent or a named window loses its target.
ALLOWED_ATTRIBUTE_VALUES = {"a": {"target": {"_blank"}}}

# Absolute addresses must use one of these. Relative ones (/media/1.png,
# #top, page.html) pass, because a body points at its own site that way.
# javascript:, data:, vbscript: and every other scheme lose the attribute,
# tel:, ftp: and the rest of nh3's own default list among them.
ALLOWED_URL_SCHEMES = frozenset({"http", "https", "mailto"})

# Written on every link, replacing whatever rel the body had, so a stored
# rel="opener" cannot give the page a link opens a way back to this one
# through window.opener. Every link rather than only the ones that leave
# the site, because telling them apart means rewriting the tag after
# cleaning, which is the step that is easy to get wrong, and on a link
# inside the site the attribute costs nothing but the referrer.
LINK_REL = "noopener noreferrer"

# Elements that go with everything inside them. Any other element the list
# does not name goes and leaves its text behind. These are the ones whose
# content a visitor's browser never shows, so keeping it would put on the
# page text that was never on it: the fallback inside an iframe, or the
# source of a script.
DROPPED_WITH_CONTENT = frozenset({"script", "style", "iframe", "noscript", "template"})

# ── Images take http(s) or the site's own paths ─────────────────────────

# Every C0 control and the space, which the URL standard strips from both
# ends of an address, and the tab and newlines it removes from inside one.
_URL_EDGES = "".join(map(chr, range(0x21)))
_URL_INSIDE = re.compile(r"[\t\n\r]")
_SCHEME = re.compile(r"([a-z][a-z0-9+.\-]*):", re.IGNORECASE)

# None is a relative address, a path on the site itself.
_IMAGE_SCHEMES = frozenset({None, "http", "https"})


def _scheme(url: str) -> str | None:
    """The scheme a browser would read in ``url``, lower case, or None."""
    match = _SCHEME.match(_URL_INSIDE.sub("", url).strip(_URL_EDGES))
    return match.group(1).lower() if match else None


def _narrow(tag: str, attribute: str, value: str) -> str | None:
    """nh3's attribute filter: keep a value, or None to drop the attribute.

    It only ever takes away. nh3 has already checked the scheme against
    ALLOWED_URL_SCHEMES, which is one list for every element, and mailto
    belongs on a link but not in an image's src.
    """
    if tag == "img" and attribute == "src" and _scheme(value) not in _IMAGE_SCHEMES:
        return None
    return value


# ── Settling ─────────────────────────────────────────────────────────────

# Cleaning once is not enough for the result to be stable. nh3 unwraps an
# element it does not keep and leaves its children where it stood, and
# some of those elements (object, applet, button, marquee) are boundaries
# a browser's parser does not cross, so <p><object><p>x</p></object></p>
# comes out as a p inside a p, which the next parse turns into three
# paragraphs. Running nh3 again on its own output until nothing changes
# settles it, which takes three passes for everything found so far.
MAX_PASSES = 4

# html5ever writes a <pre> back without the newline the HTML parser drops
# right after the start tag, so a pre whose text starts with a newline
# loses it every time it is parsed. The probe asks the installed nh3 rather
# than assuming, so a release that writes the newline back is not given a
# second one.
_PRE_LOSES_ITS_NEWLINE = nh3.clean("<pre>\n\nx</pre>", tags={"pre"}) == "<pre>\nx</pre>"

# A tag as html5ever writes one: lower case name, every attribute
# double quoted with any quote inside it escaped. Text never holds a bare
# <, so every < in nh3's output starts one of these.
_TAG = re.compile(r'<(/?)([a-z][a-z0-9]*)((?: [a-z]+="[^"]*")*)>')


def _settle(html: str) -> str:
    """nh3's output with the change the next parse would otherwise make.

    A pre whose text starts with a newline gets the one the parser drops.
    Tags are read whole, so a "<pre>" inside an attribute value is left
    alone.
    """
    if not _PRE_LOSES_ITS_NEWLINE or "<pre" not in html:
        return html
    out = []
    pos = 0
    while (start := html.find("<", pos)) != -1:
        out.append(html[pos:start])
        tag = _TAG.match(html, start)
        if tag is None:
            # nh3 never writes this. Shown as text, a stray < can do no
            # harm and the rest of the body is still read.
            out.append("&lt;")
            pos = start + 1
            continue
        pos = tag.end()
        out.append(tag.group())
        closing, name, _ = tag.groups()
        if name == "pre" and not closing and html.startswith("\n", pos):
            out.append("\n")
    out.append(html[pos:])
    return "".join(out)


# ── Cleaning ─────────────────────────────────────────────────────────────


def _clean_once(html: str) -> str:
    """One nh3 pass against the allowlist, settled."""
    return _settle(
        nh3.clean(
            html,
            tags=ALLOWED_TAGS,
            clean_content_tags=DROPPED_WITH_CONTENT,
            attributes=ALLOWED_ATTRIBUTES,
            attribute_filter=_narrow,
            tag_attribute_values=ALLOWED_ATTRIBUTE_VALUES,
            url_schemes=ALLOWED_URL_SCHEMES,
            link_rel=LINK_REL,
            strip_comments=True,
        )
    )


def sanitize_html(value) -> Markup:
    """Stored HTML cut down to what a rich text body may contain.

    Returns Markup, so the result renders as markup with no further
    filter. ``None`` is an empty body, and any other value is read as its
    string. The result is settled, so cleaning it again gives it back
    unchanged and a value cleaned when it is saved and again when it is
    shown loses nothing more the second time. nh3 runs on its own output
    until nothing changes, at most MAX_PASSES times, and a body still
    changing after that, which takes markup no editor writes, is reduced
    to its text.

    A value that is already Markup is cleaned all the same. Being Markup
    says someone decided it could be shown, not that it was cut down to
    this list.

    Script, style, iframe, noscript and template elements go with their
    content. Any other element the list does not name goes and leaves its
    text behind, so a form or an h1 in a stored body costs the markup but
    never the words. HTML comments go too.
    """
    if value is None:
        return Markup("")
    html = str(value)
    for _ in range(MAX_PASSES):
        cleaned = _clean_once(html)
        if cleaned == html:
            return Markup(cleaned)
        html = cleaned
    return Markup(nh3.clean(html, tags=set()))
