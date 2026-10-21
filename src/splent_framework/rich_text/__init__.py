"""Rich text, the HTML a feature stores and shows on its pages.

A template renders a stored body with the ``rich_text`` filter, which
the framework registers in every app::

    <div class="prose">{{ event.description | rich_text }}</div>

and Python code that needs the same result calls the function behind it::

    from splent_framework.rich_text import sanitize_html

    html = sanitize_html(event.description)

Never ``| safe`` on a stored value. It runs whatever the value contains.
A stored address goes into ``href`` or ``src`` through the ``safe_url``
filter, which turns anything but http, https, mailto or a site path into
an empty string, and a form that stores one checks it with
``is_safe_url``.
The filter's output is markup, so it goes where elements go, never inside
an attribute or in textarea, script, style or noscript.

An iframe is kept only when its src is https on a host the product lists
in ``RICH_TEXT_EMBED_HOSTS``, and it is then sandboxed.

This is a package of its own rather than part of
``splent_framework.markdown`` because the two clean different input
against different lists. Markdown output is markup the framework produced
and keeps class and id; stored rich text is HTML from an editor or an
import and keeps neither. One import per list keeps anyone from reaching
for the wrong one, and loading the filter in every app does not build the
markdown renderer.
"""

from splent_framework.rich_text.sanitize import (
    ALLOWED_ATTRIBUTE_VALUES,
    ALLOWED_ATTRIBUTES,
    ALLOWED_TAGS,
    ALLOWED_URL_SCHEMES,
    DROPPED_WITH_CONTENT,
    EMBED_ATTRIBUTES,
    EMBED_FORCED_ATTRIBUTES,
    EMBED_HOSTS_SETTING,
    EMBED_PERMISSIONS,
    LINK_REL,
    MAX_PASSES,
    is_safe_url,
    safe_url,
    sanitize_html,
)

__all__ = [
    "ALLOWED_ATTRIBUTE_VALUES",
    "ALLOWED_ATTRIBUTES",
    "ALLOWED_TAGS",
    "ALLOWED_URL_SCHEMES",
    "DROPPED_WITH_CONTENT",
    "EMBED_ATTRIBUTES",
    "EMBED_FORCED_ATTRIBUTES",
    "EMBED_HOSTS_SETTING",
    "EMBED_PERMISSIONS",
    "LINK_REL",
    "MAX_PASSES",
    "is_safe_url",
    "safe_url",
    "sanitize_html",
]
