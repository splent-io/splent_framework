"""The pieces a screen repeats, drawn one way:

    {{ flashes() }}
    {{ delete_button(url_for("notes.admin_delete", note_id=note.id), note.title) }}

``flashes`` shows what a view flashed, once in each page: when the shell of
the product draws it, the screen inside does not repeat it. Each template had its own loop, and
most painted a warning green, as if it had gone well.

``delete_button`` is a form of its own, with the CSRF token and the question
splent-ui.js asks before it is sent.
"""

from __future__ import annotations

from flask import current_app, g, get_flashed_messages
from flask_babel import gettext as _
from markupsafe import Markup

# Flask's categories that Bootstrap names otherwise, or not at all.
KINDS = {"error": "danger", "message": "info"}
STYLED = ("success", "danger", "warning", "info")

CROSS = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" '
    'viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" '
    'stroke-linecap="round" aria-hidden="true"><path d="M18 6 6 18M6 6l12 12"/></svg>'
)


def flashes() -> Markup:
    """What the views flashed, or nothing. An error is announced at once,
    anything else when the reader pauses. The second time in a request it is
    nothing."""
    if g.get("_splent_flashes_drawn"):
        return Markup("")
    g._splent_flashes_drawn = True
    shown = Markup("")
    for category, message in get_flashed_messages(with_categories=True):
        kind = KINDS.get(category, category)
        kind = kind if kind in STYLED else "info"
        shown += Markup('<div class="alert alert-{} py-2" role="{}">{}</div>').format(
            kind, "alert" if kind == "danger" else "status", message
        )
    return shown


def delete_button(url, name="", question=None, label=None) -> Markup:
    """A button that asks and then posts to ``url``.

    It asks whether to remove ``name``, or the ``question`` given. It shows a
    cross, or the ``label`` given.
    """
    name, question, label = _plain(name), _plain(question), _plain(label)
    if not question:
        question = _("Remove %(name)s?", name=name) if name else _("Remove this?")
    csrf_token = current_app.jinja_env.globals.get("csrf_token", str)
    return Markup(
        '<form method="post" action="{url}" class="d-inline"'
        ' data-confirm="{question}" data-confirm-tone="danger"'
        ' data-confirm-button="{remove}">'
        '<input type="hidden" name="csrf_token" value="{token}">'
        '<button type="submit" class="btn btn-sm btn-outline-danger"{hint}>'
        "{face}</button></form>"
    ).format(
        url=url,
        question=question,
        remove=label or _("Remove"),
        token=csrf_token(),
        hint=""
        if label
        else Markup(' title="{0}" aria-label="{0}"').format(
            _("Remove %(name)s", name=name) if name else _("Remove")
        ),
        face=label or Markup(CROSS),
    )


def _plain(text) -> str:
    """The text of a value a template may pass as markup, as ``_()`` does
    there: a quote in a translation would end the attribute it goes in."""
    return text.unescape() if isinstance(text, Markup) else str(text or "")
