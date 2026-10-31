import html
import re
import unicodedata


def slugify(value: str | None) -> str:
    """
    Build a URL-safe slug from arbitrary text, folding accents to ASCII.

    The value is NFKD-normalized so accented characters decompose into a
    base letter plus a combining mark, the marks are dropped, everything
    is lowercased, runs of non-alphanumeric characters collapse to a
    single hyphen, and leading/trailing hyphens are stripped. For example,
    "Jesús Moreno León" becomes "jesus-moreno-leon" instead of the
    mangled "jes-s-moreno-le-n" a plain regex would produce.

    Returns "" for None or text with no usable characters.
    """
    normalized = unicodedata.normalize("NFKD", value or "")
    ascii_text = normalized.encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", "-", ascii_text.lower()).strip("-")


_TAGS = re.compile(r"<[^>]*>")
#: Elements whose content is no text a reader sees: dropped whole.
_HIDDEN = re.compile(
    r"<(script|style|template|noscript|iframe|object|svg)\b[^>]*>.*?</\1\s*>",
    re.I | re.S,
)
_MARKS = re.compile(r"(^|\s)[#>*_`~\-]+|\[([^\]]*)\]\([^)]*\)|[*_`~]+")


def summary(value: str | None, length: int = 160) -> str:
    """The first words of ``value`` as plain text, for a page's description
    (meta description, og:description) or a card: tags and the marks of
    Markdown dropped, scripts and styles with what they hold, entities read,
    spaces collapsed, cut at a word within
    ``length`` characters with an ellipsis. "" for nothing.

    {{ post.content | summary }}
    """
    text = _HIDDEN.sub(" ", value or "")
    text = _TAGS.sub(" ", text)
    text = _MARKS.sub(lambda m: f"{m.group(1) or ''}{m.group(2) or ''}", text)
    text = " ".join(html.unescape(text).split())
    if len(text) <= length:
        return text
    cut = text[: length - 1].rsplit(" ", 1)[0].rstrip(" ,;:.-")
    return f"{cut}…"
