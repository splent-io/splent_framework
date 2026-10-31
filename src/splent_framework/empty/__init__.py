"""One way to say a page or a list has nothing to show yet (D4):

    {{ empty_state(_("No datasets yet"),
                   _("Upload your models to share them."),
                   icon="database",
                   action=(url_for("dataset.create_dataset"), _("Upload a dataset"))) }}

A title, a line that says why or what to do, an icon of the shell's set and
one action at most, centred, in Bootstrap's classes, which every shell of
the line styles. Every value is escaped.
"""

from __future__ import annotations

from markupsafe import Markup, escape

from splent_framework.icons import icon as draw_icon


def empty_state(title, text="", icon=None, action=None, compact=False) -> Markup:
    """The block that says there is nothing to show: ``title``, ``text``,
    the ``icon`` named and ``action`` as (url, label), all optional but the
    title. ``compact`` for a card or a panel, with less room around it."""
    parts = [
        f'<div class="splent-empty text-center {"py-3" if compact else "py-5"}" role="status">'
    ]
    if icon:
        parts.append(
            str(
                draw_icon(
                    icon,
                    size=32 if compact else 40,
                    class_="splent-empty-icon text-muted mb-3",
                )
            )
        )
    size = "fs-6" if compact else "fs-5"
    parts.append(
        f'<p class="splent-empty-title {size} fw-semibold mb-1">{escape(title)}</p>'
    )
    if text:
        parts.append(f'<p class="splent-empty-text text-muted mb-3">{escape(text)}</p>')
    if action:
        url, label = action
        parts.append(
            f'<a class="btn btn-primary{" btn-sm" if compact else ""}" href="{escape(url)}">'
            f"{escape(label)}</a>"
        )
    parts.append("</div>")
    return Markup("".join(parts))
