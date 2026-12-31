# splent_framework/ui/__init__.py
#
# What every page of every shell can count on, whatever shell draws it: a
# small script the framework serves itself and adds to the layout.scripts
# slot, which every shell renders.
#
# data-copy="text" or data-copy-target="id" on a button copies to the
# clipboard and says so. data-reveal on a password field adds a button that
# shows what was typed. data-confirm asks before a form is sent or a link
# followed:
#
#     <form method="post" data-confirm="{{ _('Delete this key?') }}">
#     <button data-confirm="..." data-confirm-button="{{ _('Delete') }}"
#             data-confirm-tone="danger">
#
# The question opens in Bootstrap's modal when the page has Bootstrap
# (window.bootstrap), and in the browser's <dialog> otherwise, in the page's
# language, with the keyboard and focus those give. It replaces the inline
# onsubmit="return confirm(...)" handlers, which a Content-Security-Policy
# without 'unsafe-inline' does not run, so the deletion went ahead unasked.
#
# SPLENT.fetch and SPLENT.json call the site with the page's CSRF token
# (data-csrf, below) and read its errors; SPLENT.notify shows a notice and
# data-busy marks a button at work (see static/splent-ui.js). data-draft on a
# form keeps what is being written until it is saved (drafts.py).

from flask import Blueprint, current_app, render_template_string
from markupsafe import Markup

from splent_framework.hooks.template_hooks import (
    get_template_hooks,
    register_template_hook,
)
from splent_framework.ui import drafts

BLUEPRINT = "splent_ui"

_SCRIPT = (
    '<script src="{{ url_for("splent_ui.static", filename="splent-ui.js") }}"'
    ' nonce="{{ csp_nonce() }}" defer'
    ' data-confirm-default="{{ _("Confirm") }}"'
    ' data-cancel="{{ _("Cancel") }}"'
    ' data-title="{{ _("Are you sure?") }}"'
    ' data-copied="{{ _("Copied") }}"'
    ' data-copy-failed="{{ _("Could not copy") }}"'
    ' data-reveal-show="{{ _("Show password") }}"'
    ' data-reveal-hide="{{ _("Hide password") }}"'
    ' data-failed="{{ _("Something went wrong. Try again.") }}"'
    ' data-close="{{ _("Close") }}"'
    ' data-draft="{{ _("You left something unsaved here on {when}.") }}"'
    ' data-draft-recover="{{ _("Recover it") }}"'
    ' data-draft-discard="{{ _("Discard it") }}"'
    ' data-owner="{{ current_user.get_id() if current_user is defined'
    " and current_user.is_authenticated else '' }}\""
    " data-csrf=\"{{ csrf_token() if csrf_token is defined else '' }}\"></script>"
)


def ui_script() -> Markup:
    """The framework's script, for the layout.scripts slot."""
    if BLUEPRINT not in current_app.blueprints:
        return Markup("")
    return Markup(render_template_string(_SCRIPT))


def init_app(app) -> None:
    if BLUEPRINT not in app.blueprints:
        app.register_blueprint(
            Blueprint(
                BLUEPRINT,
                __name__,
                static_folder="static",
                static_url_path="/splent/ui",
            )
        )
        drafts.init_app(app)
    if ui_script not in get_template_hooks("layout.scripts"):
        register_template_hook("layout.scripts", ui_script, order=1)
