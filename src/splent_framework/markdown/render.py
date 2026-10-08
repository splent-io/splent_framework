# splent_framework/markdown/render.py
#
# One markdown renderer for every feature that stores prose.
#
# It lived inside a content feature, privately, which meant the next
# feature to hold written material would either copy it or do without.
# Copying is the part that matters: what is being copied is not a
# convenience but a security decision, the allowlist a stored body is cut
# down to, and a second copy of that is a second thing to remember to fix.
#
# The three steps are deliberately in this order:
#
#   parse       markdown, GitHub-flavoured, raw HTML allowed
#   highlight   code blocks, by Pygments, into spans
#   sanitise    the whole result, against one allowlist
#
# Sanitising last is what makes highlighting safe to add: the spans go
# through the same cleaning as everything else rather than being trusted
# because we produced them.

import logging
import re

import nh3
from markdown_it import MarkdownIt
from markupsafe import Markup
from mdit_py_plugins.anchors import anchors_plugin
from mdit_py_plugins.deflist import deflist_plugin
from mdit_py_plugins.footnote import footnote_plugin
from mdit_py_plugins.tasklists import tasklists_plugin

logger = logging.getLogger(__name__)


# ── Code highlighting ────────────────────────────────────────────────────

# Pygments' own class names are one or two letters (k, nb, s1). A stored
# body carries whatever classes the wiki it was migrated from used, so a
# bare "c" from a highlighter and a "c" from some old layout would style
# each other. The prefix makes every token class this renderer emits
# recognisably ours.
TOKEN_PREFIX = "tok-"

# Languages that mean "do not highlight this". Pygments has a lexer for
# them that produces no spans anyway, so this only avoids the work, but it
# also documents that 11% of the code blocks in a wiki are output pasted
# from a terminal rather than source.
PLAIN = {"text", "txt", "plaintext", "plain", "none", ""}


def _formatter():
    from pygments.formatters import HtmlFormatter

    # nowrap: Pygments emits only the spans, and markdown-it keeps its own
    # <pre><code class="language-x"> around them. That class is what a
    # reader's browser, a copy button and any future client-side tool go
    # by, and a formatter that wrapped the block in its own <div> would
    # take it away.
    return HtmlFormatter(nowrap=True, classprefix=TOKEN_PREFIX)


def _quieten(lexer) -> None:
    """Stop a lexer emitting markup for things that are never coloured.

    Pygments writes a span for every token it produces, whitespace
    included, and whitespace has no colour in any palette. A five-line
    shell block came out carrying eighteen ``<span class="tok-w"> </span>``
    that said nothing, on 382 pages. Whitespace is folded into plain text,
    which Pygments emits bare, and adjacent plain runs are then merged so a
    line of ordinary words is one string rather than a dozen.

    Filters are attached once per lexer instance, and a fresh instance is
    built per block, so this cannot accumulate.
    """
    try:
        from pygments.filter import Filter
        from pygments.filters import TokenMergeFilter
        from pygments.token import Text, Whitespace

        class WhitespaceIsText(Filter):
            def filter(self, _lexer, stream):
                for token, value in stream:
                    yield (Text if token is Whitespace else token), value

        lexer.add_filter(WhitespaceIsText())
        lexer.add_filter(TokenMergeFilter())
    except Exception:
        # Nothing here changes what the code says, only how much markup it
        # takes to say it, so a Pygments that has moved on is not a reason
        # to lose the highlighting.
        logger.exception("could not attach the token filters; highlighting anyway")


def highlight_code(code: str, language: str | None, _attrs=None) -> str:
    """One code block as HTML, or "" to let markdown-it escape it itself.

    Never raises. A page is not worth losing over a language nobody has a
    lexer for, and "unknown language" is the ordinary case: a body written
    by a person may say ``sh``, ``Bash``, ``console`` or a typo, and only
    the first two of those have ever been the same thing.
    """
    name = (language or "").strip().lower()
    if name in PLAIN:
        return ""

    try:
        from pygments import highlight
        from pygments.lexers import get_lexer_by_name
        from pygments.util import ClassNotFound
    except ImportError:
        # Pygments is a declared dependency, so this is a broken install
        # rather than a configuration. Say so once and render plainly.
        logger.warning("Pygments is not installed; code blocks render unhighlighted")
        return ""

    try:
        lexer = get_lexer_by_name(name)
    except ClassNotFound:
        return ""
    except Exception:
        logger.exception("could not load a lexer for %r; rendering it plainly", name)
        return ""

    _quieten(lexer)

    try:
        return highlight(code, lexer, _formatter())
    except Exception:
        logger.exception("highlighting a %r block failed; rendering it plainly", name)
        return ""


# ── The dialect ──────────────────────────────────────────────────────────


def build_renderer() -> MarkdownIt:
    """The markdown dialect stored bodies are written in.

    markdown-it-py with the GFM preset, because the material is
    GitHub-flavoured markdown: tables, strikethrough and bare URLs already
    appear in it and a stricter CommonMark reader would show them as
    literal text. Raw HTML is enabled for the same reason, wikis migrated
    from elsewhere contain it, and is made safe afterwards rather than
    dropped, which would silently lose content.

    The plugins are the ones written material actually uses: heading
    anchors so a long page can be linked to by section, definition lists,
    footnotes and task lists.
    """
    renderer = (
        MarkdownIt(
            "gfm-like",
            {
                "html": True,
                "linkify": True,
                "typographer": False,
                "highlight": highlight_code,
            },
        )
        .use(anchors_plugin, max_level=4)
        .use(deflist_plugin)
        .use(footnote_plugin)
        .use(tasklists_plugin)
    )

    # Autolink a URL, not anything with a dot in it.
    #
    # linkify's "fuzzy" mode treats bare words as hostnames when the last
    # part looks like a TLD, and .py, .sh and .md are all real TLDs. In a
    # course wiki that is catastrophic: provision.sh, views.py, README.md and
    # locustfile.py are what the material is about, and they were being
    # rendered as links to http://provision.sh. Measured on the real corpus:
    # 72 pages, 21 distinct invented hostnames, including the Vagrant
    # tutorial of the current year.
    #
    # Worse than a dead link. readme.md and provision.sh resolve today to
    # somebody else's website, so a wiki students trust was sending them to
    # a third party, and every one of those names is registrable by anyone.
    #
    # This also stops "www.github.com" and "example.com" autolinking, since
    # linkify treats all schema-less text as one case. Measured before
    # choosing: across 1246 migrated pages there is exactly one bare www.
    # address, against 140 pages carrying a bare dot-name, nearly all of
    # them source files. Written-out URLs with a scheme still autolink, and
    # an author who wants a link can write one.
    renderer.linkify.set({"fuzzy_link": False, "fuzzy_email": False})
    return renderer


_MARKDOWN = build_renderer()


# ── The allowlist ────────────────────────────────────────────────────────

# Built from nh3's own list rather than from scratch, so the day an
# element turns out to be dangerous the library takes it away here too.
ALLOWED_TAGS = set(nh3.ALLOWED_TAGS) | {"input"}

ALLOWED_ATTRIBUTES = {tag: set(attrs) for tag, attrs in nh3.ALLOWED_ATTRIBUTES.items()}
# id carries the heading anchors; class carries the plugins' own markup,
# the highlighter's token names and whatever a migrated body was styled
# with. Neither can execute anything.
#
# lang and title are ammonia's default generic attributes. nh3 does not
# export that default, and passing an attribute list at all replaces it, so
# they are named here or every <abbr title> and every lang= in a migrated
# body would be lost.
ALLOWED_ATTRIBUTES["*"] = ALLOWED_ATTRIBUTES.get("*", set()) | {
    "id",
    "class",
    "lang",
    "title",
}
ALLOWED_ATTRIBUTES["input"] = {"checked", "disabled"}

# A task list checkbox is the only input a body may contain; anything else
# would be a form pointing somewhere of the author's choosing.
ALLOWED_INPUT_VALUES = {"input": {"type": {"checkbox"}}}

# Limiting the type's value is not enough on its own: an <input> whose type
# was taken away is a text box. So every input that survives is made a
# disabled checkbox, which a task list item already is.
FORCED_INPUT_VALUES = {"input": {"type": "checkbox", "disabled": ""}}

# The values the second sanitise of a rewritten body accepts: the first
# pass's rules plus the one attribute the rewrite adds, and only with the
# one value it writes. An author's own target never reaches this pass.
ALLOWED_REWRITE_VALUES = {**ALLOWED_INPUT_VALUES, "a": {"target": {"_blank"}}}

ALLOWED_URL_SCHEMES = {"http", "https", "mailto"}


# A link that leaves the site. Absolute http(s) only: everything a stored
# body writes about its own material is a path, so "has a host" and "is
# somewhere else" are the same question here, and asking it this way does
# not need to know what host the site is served under, which changes
# between development, staging and the day a wiki moves domain.
_EXTERNAL_HREF = re.compile(r"https?://", re.IGNORECASE)

# An opening <a> tag as nh3 writes it: every attribute double quoted, with
# any '"' inside a value escaped. The tag is matched one whole attribute at
# a time, because a value may hold a literal '>' (nh3 does not escape it)
# and a match that stopped at the first '>' would end the tag inside it.
_LINK_TAG = re.compile(r'<a((?:\s+[\w:-]+="[^"]*")*)\s*>', re.IGNORECASE)
_ATTRIBUTE = re.compile(r'([\w:-]+)="([^"]*)"')


def _open_in_a_new_tab(html: str) -> str:
    """Mark links that leave the site so they open beside it, not over it.

    Applied after sanitising, and the result is sanitised again by the
    caller. Attributes are read by name, never by searching the tag's text,
    so a class that happens to say ``target=`` or an href that is only
    quoted inside another value decides nothing. ``target="_blank"`` is a
    constant written here rather than anything that came out of a stored
    body, and the second sanitise accepts it on links with that value only.

    nh3 already puts ``rel="noopener noreferrer"`` on every link it emits,
    which is the other half of this: without it the page opened in the new
    tab can reach back through window.opener.
    """

    def mark(match):
        attributes = match.group(1)
        named = {name.lower(): value for name, value in _ATTRIBUTE.findall(attributes)}
        if "target" in named:
            return match.group(0)
        if not _EXTERNAL_HREF.match(named.get("href", "")):
            return match.group(0)
        return f'<a{attributes} target="_blank">'

    return _LINK_TAG.sub(mark, html)


def _sanitise(html: str, tag_attribute_values: dict) -> str:
    return nh3.clean(
        html,
        tags=ALLOWED_TAGS,
        attributes=ALLOWED_ATTRIBUTES,
        tag_attribute_values=tag_attribute_values,
        set_tag_attribute_values=FORCED_INPUT_VALUES,
        url_schemes=ALLOWED_URL_SCHEMES,
    )


def render_markdown(body_md: str, external_links_new_tab: bool = False) -> Markup:
    """A stored body as HTML a reader can be shown.

    Rendered here rather than in a template because the sanitising step is
    not optional: a body may be written by staff today and have been
    migrated yesterday from a wiki anyone with an account could edit, and
    marking it safe without cleaning it would run whatever it contains.

    ``external_links_new_tab`` sends links that leave the site to a tab of
    their own. Off here and decided by the caller, because it is a judgement
    about the material rather than about markdown: a wiki is a place a
    reader keeps their position in while following a reference out, and a
    news site is a place they are meant to leave.
    """
    html = _MARKDOWN.render(body_md or "")
    cleaned = _sanitise(html, ALLOWED_INPUT_VALUES)
    if external_links_new_tab:
        # Sanitised again so that nothing done after the first pass can
        # become markup, whatever the rewrite makes of the tag it touched.
        cleaned = _sanitise(_open_in_a_new_tab(cleaned), ALLOWED_REWRITE_VALUES)
    return Markup(cleaned)
