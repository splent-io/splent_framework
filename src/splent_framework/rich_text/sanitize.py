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

import os
import re
from functools import partial

import nh3
from flask import current_app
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
# source of a script. An iframe from a host RICH_TEXT_EMBED_HOSTS lists is
# the one exception, below.
DROPPED_WITH_CONTENT = frozenset({"script", "style", "iframe", "noscript", "template"})

# ── Embedded players ─────────────────────────────────────────────────────

# Bodies imported from the old sites embed videos and puzzles in iframes.
# An iframe is a whole page from somewhere else inside this one, so none is
# kept unless the product names the host it comes from. The setting holds
# host names, from app.config (a list, or one comma separated string) or
# else from the environment, where [tool.splent.config] lands a TOML list
# as a comma separated string.
EMBED_HOSTS_SETTING = "RICH_TEXT_EMBED_HOSTS"

# A listed host is the whole host an address writes, compared in any
# case, so "www.youtube.com" and "youtube.com" are two entries. Subdomains
# are not included, because a provider that gives every account its own
# subdomain (a blog host, a page host) would let anyone with an account in.

# What a kept iframe keeps, in the order it is written back. title names
# the frame for a screen reader. allowfullscreen is how players written
# before allow="fullscreen" ask for it.
EMBED_ATTRIBUTES = ("src", "width", "height", "title", "allow", "allowfullscreen")

# The permissions a kept iframe may ask for in allow. Everything else a
# player's embed code asks for (autoplay, clipboard-write, the motion
# sensors, web-share) is dropped, and an origin written after a permission
# goes too, so the permission applies to the frame's own src only.
EMBED_PERMISSIONS = frozenset({"fullscreen", "picture-in-picture", "encrypted-media"})

# Written on every kept iframe, in place of whatever the body said.
#
# The sandbox lets the player run its scripts with its own cookies, open a
# window (the "watch on the site" link, which stays sandboxed) and present
# on a cast device. It leaves out navigating this page, submitting forms,
# opening dialogs and downloads. allow-scripts with allow-same-origin would
# let a frame from this site's own origin lift its sandbox, which is why a
# product never lists its own host.
#
# loading="lazy" keeps a page of embeds from fetching every player at once.
# strict-origin-when-cross-origin sends the player this site's origin and
# no path, which the video hosts now ask for before they play.
EMBED_FORCED_ATTRIBUTES = (
    ("sandbox", "allow-scripts allow-same-origin allow-popups allow-presentation"),
    ("loading", "lazy"),
    ("referrerpolicy", "strict-origin-when-cross-origin"),
)

# https://, a host of ASCII letters, digits, dots and hyphens, then the end
# or a path, query or fragment. A browser reads the host up to the first
# /, ?, # or backslash, and every way of making an address say one host
# while the browser loads another puts something before that point that
# the pattern refuses: userinfo and its @, a backslash, a space, a tab or
# newline the browser drops, a percent escape, a port, a letter outside
# ASCII. An address with no scheme fails, and so does a trailing dot,
# since the host then differs from the entry.
_EMBED_URL = re.compile(r"https://([a-z0-9.-]+)(?:[/?#]|\Z)", re.ASCII | re.IGNORECASE)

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


def is_safe_url(value) -> bool:
    """Whether a stored address may go into an ``href`` or ``src``.

    True for http, https and mailto, and for an address with no scheme, a
    path on the site itself. False for anything else, javascript: and
    data: included, read the way a browser reads the scheme (control
    characters and spaces at the ends dropped, tabs and newlines inside
    removed, any case). Forms that store a link use it to refuse a bad one.
    """
    if value is None:
        return True
    scheme = _scheme(str(value))
    return scheme is None or scheme in ALLOWED_URL_SCHEMES


def safe_url(value) -> str:
    """``value`` when it is a safe address for a link, otherwise "".

    The ``safe_url`` filter: ``<a href="{{ event.link | safe_url }}">``. A
    stored link written before its form checked it, or by a hand-made
    request, then points nowhere instead of running script when clicked.
    The result is a plain string, so the template still escapes it.
    """
    if value is None:
        return ""
    text = str(value)
    return text if is_safe_url(text) else ""


def _embeddable(url: str, hosts: frozenset) -> bool:
    """Whether an iframe may load ``url``, an https address on a listed host."""
    match = _EMBED_URL.match(url)
    return match is not None and match.group(1).lower() in hosts


def _permissions(value: str) -> str | None:
    """An iframe's allow cut down to EMBED_PERMISSIONS, or None if none is left."""
    kept = []
    for directive in value.split(";"):
        words = directive.split()
        name = words[0].lower() if words else ""
        if name in EMBED_PERMISSIONS and name not in kept:
            kept.append(name)
    return "; ".join(kept) or None


def _narrow(hosts: frozenset, tag: str, attribute: str, value: str) -> str | None:
    """nh3's attribute filter: keep a value, or None to drop the attribute.

    It only ever takes away or rewrites. nh3 has already checked the scheme
    against ALLOWED_URL_SCHEMES, which is one list for every element, and
    mailto belongs on a link but not in an image's src. An iframe only gets
    here when ``hosts`` names some host, and it loses its src unless the
    address is on one of them.
    """
    if tag == "img" and attribute == "src":
        return value if _scheme(value) in _IMAGE_SCHEMES else None
    if tag == "iframe":
        if attribute == "src":
            return value if _embeddable(value, hosts) else None
        if attribute == "allow":
            return _permissions(value)
    return value


def _embed_hosts() -> frozenset:
    """RICH_TEXT_EMBED_HOSTS, from the app config, else the environment."""
    try:
        value = current_app.config.get(EMBED_HOSTS_SETTING)
    except RuntimeError:  # outside an application context
        value = None
    if value is None:
        value = os.getenv(EMBED_HOSTS_SETTING)
    return _host_set(value)


def _host_set(value) -> frozenset:
    """Host names from a list or a comma separated string, lower case."""
    if not value:
        return frozenset()
    items = re.split(r"[\s,]+", value) if isinstance(value, str) else value
    return frozenset(str(item).strip().lower() for item in items if str(item).strip())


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
# <, so outside an iframe every < in nh3's output starts one of these.
_TAG = re.compile(r'<(/?)([a-z][a-z0-9]*)((?: [a-z]+="[^"]*")*)>')
_ATTRIBUTE = re.compile(r' ([a-z]+)="([^"]*)"')
_IFRAME_END = "</iframe>"


def _embed(attributes: str) -> str:
    """A kept iframe written back with the forced attributes, or "".

    nh3 has already dropped a src not on a listed host, so an iframe with
    no src is one to remove. Only EMBED_ATTRIBUTES are written back, which
    leaves out the lang every element may carry, and the values are copied
    as nh3 escaped them.
    """
    values = dict(_ATTRIBUTE.findall(attributes))
    if "src" not in values:
        return ""
    kept = "".join(
        f' {name}="{values[name]}"' for name in EMBED_ATTRIBUTES if name in values
    )
    forced = "".join(f' {name}="{value}"' for name, value in EMBED_FORCED_ATTRIBUTES)
    return f"<iframe{kept}{forced}></iframe>"


def _settle(html: str) -> str:
    """nh3's output with the two changes the next parse would otherwise make.

    A pre whose text starts with a newline gets the one the parser drops,
    and an iframe is written back with the forced attributes and nothing
    inside it, or taken out with whatever it held when it has no src. An
    iframe's content is raw text, a < included, so it is skipped rather
    than read for tags. Tags are read whole, so a "<pre>" inside an
    attribute value is left alone.
    """
    if "<pre" not in html and "<iframe" not in html:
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
        closing, name, attributes = tag.groups()
        if closing or name not in ("pre", "iframe"):
            out.append(tag.group())
        elif name == "pre":
            out.append(tag.group())
            if _PRE_LOSES_ITS_NEWLINE and html.startswith("\n", pos):
                out.append("\n")
        else:
            end = html.find(_IFRAME_END, pos)
            pos = len(html) if end == -1 else end + len(_IFRAME_END)
            out.append(_embed(attributes))
    out.append(html[pos:])
    return "".join(out)


# ── Cleaning ─────────────────────────────────────────────────────────────

_EMBED_TAGS = ALLOWED_TAGS | {"iframe"}
_EMBED_DROPPED_WITH_CONTENT = DROPPED_WITH_CONTENT - {"iframe"}
_EMBED_ATTRIBUTES = {**ALLOWED_ATTRIBUTES, "iframe": frozenset(EMBED_ATTRIBUTES)}


def _clean_once(html: str, hosts: frozenset) -> str:
    """One nh3 pass against the allowlist, settled."""
    return _settle(
        nh3.clean(
            html,
            tags=_EMBED_TAGS if hosts else ALLOWED_TAGS,
            clean_content_tags=(
                _EMBED_DROPPED_WITH_CONTENT if hosts else DROPPED_WITH_CONTENT
            ),
            attributes=_EMBED_ATTRIBUTES if hosts else ALLOWED_ATTRIBUTES,
            attribute_filter=partial(_narrow, hosts),
            tag_attribute_values=ALLOWED_ATTRIBUTE_VALUES,
            url_schemes=ALLOWED_URL_SCHEMES,
            link_rel=LINK_REL,
            strip_comments=True,
        )
    )


def sanitize_html(value, *, embed_hosts=None) -> Markup:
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

    An iframe whose src is https on a host RICH_TEXT_EMBED_HOSTS lists is
    kept with EMBED_ATTRIBUTES and the EMBED_FORCED_ATTRIBUTES, and no
    content. ``embed_hosts`` replaces the setting for one call, a list or
    a comma separated string, empty for none.
    """
    if value is None:
        return Markup("")
    hosts = _embed_hosts() if embed_hosts is None else _host_set(embed_hosts)
    html = str(value)
    for _ in range(MAX_PASSES):
        cleaned = _clean_once(html, hosts)
        if cleaned == html:
            return Markup(cleaned)
        html = cleaned
    return Markup(nh3.clean(html, tags=set()))
