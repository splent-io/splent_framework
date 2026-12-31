"""When the draft a browser keeps of a form (``data-draft``) is no longer
needed.

Only the server knows. A form answered with a redirect was saved, and one
answered with a page, an error or the way to sign in was not. It says it in
a cookie the page's script reads and deletes. Signing out takes every draft
of the browser with it.
"""

from urllib.parse import quote

from flask import g, request
from flask_login import current_user, user_logged_out
from werkzeug.exceptions import HTTPException

COOKIE = "splent_draft_done"
#: What the form is sent with, which the script adds.
FIELD = "_draft"
EVERY = "*"


def init_app(app) -> None:
    user_logged_out.connect(_forget_all, app)
    app.after_request(_say_it)


def _forget_all(sender, **_extra) -> None:
    g.splent_drafts_done = EVERY


def _say_it(response):
    done = g.get("splent_drafts_done") or _saved(response)
    if done:
        response.set_cookie(
            COOKIE, quote(done, safe=""), max_age=3600, samesite="Lax", path="/"
        )
    return response


def _saved(response) -> str | None:
    if request.method != "POST" or not 300 <= response.status_code < 400:
        return None
    try:
        name = request.form.get(FIELD, "")[:200]
    except HTTPException:
        # Refused before it was read, for its size, and answered kindly.
        return None
    if not name or name == EVERY or not getattr(current_user, "is_authenticated", 0):
        return None
    return name
