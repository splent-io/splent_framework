"""Cross-site request forgery protection, for the whole product.

Until now there was none. Nothing registered CSRFProtect, so the only
forms that checked a token were the ones whose feature happened to build a
FlaskForm and call ``validate_on_submit``. Every other write in the back
office, and there were forty of them across sixteen features, accepted a
POST from anywhere: the media library's delete, the generic admin CRUD,
the appearance and settings editors.

What that means in practice: a page on another site, opened in a tab by a
logged-in member of staff, can delete a product's whole media library. No
token to guess, no cross-origin read needed, an ordinary auto-submitting
form is enough.

It is registered here, in the framework, rather than in each feature. A
protection each feature has to remember is a protection sixteen features
forgot, and the evidence is that they did.

Turning it on is a breaking change for any form that omits the token,
which is the intent: a form that cannot prove where it came from should
not be honoured. ``WTF_CSRF_ENABLED`` still switches it off, which is what
the testing configuration uses.
"""

import logging

from flask import Blueprint, current_app, g, has_app_context, request
from flask_wtf.csrf import CSRFProtect, validate_csrf
from wtforms import ValidationError

logger = logging.getLogger(__name__)

# Views exempted with no app to resolve, the decorator form run at import
# time. Only identifiers are kept, never a CSRFProtect: each app's own
# instance picks them up when it is created and again when it is bound.
_pending_exemptions: list = []


def _view_identifier(view):
    """What flask_wtf matches an exemption on: a blueprint, or module.name."""
    if isinstance(view, (Blueprint, str)):
        return view
    return ".".join((view.__module__, view.__name__))


class _Protect(CSRFProtect):
    """Flask-WTF's check, for the forms of a page that sends no Referer too.

    Over HTTPS Flask-WTF asks for the token and for a Referer of the same
    site. A page whose address is a secret (the link that resets a password)
    sends ``Referrer-Policy: no-referrer``, so its own form was refused. The
    browser says where a request comes from in ``Sec-Fetch-Site`` as well,
    which no page can write: when it says this very site, the token is
    enough. A Referer that does come is checked as ever.
    """

    def protect(self):
        own_page = request.headers.get("Sec-Fetch-Site") == "same-origin"
        if request.referrer or not own_page:
            return super().protect()
        if request.method not in current_app.config["WTF_CSRF_METHODS"]:
            return
        try:
            validate_csrf(self._get_csrf_token())
        except ValidationError as exc:
            logger.info(exc.args[0])
            self._error_response(exc.args[0])
        g.csrf_valid = True


class CSRFManager:
    """Registers CSRFProtect in two steps of the app factory.

    ``prepare`` runs before the features load and puts an unbound
    CSRFProtect in ``app.extensions["splent_csrf"]``, so a feature can
    exempt a token-authenticated endpoint from ``init_feature``. The
    constructor runs last, after the features and the session, and binds
    that same instance to the app. An exemption only adds to sets that
    flask_wtf reads on every request, so what was recorded before binding
    still applies.
    """

    @staticmethod
    def prepare(app) -> CSRFProtect | None:
        """Create this app's CSRFProtect, unbound, if the check is on."""
        if not app.config.get("WTF_CSRF_ENABLED", True):
            return None
        # A form is good for as long as its session. Flask-WTF's hour turned
        # away whoever took longer to write, and what they wrote was lost.
        app.config.setdefault("WTF_CSRF_TIME_LIMIT", None)
        csrf = app.extensions.get("splent_csrf")
        if csrf is None:
            csrf = _Protect()
            app.extensions["splent_csrf"] = csrf
        for view in _pending_exemptions:
            csrf.exempt(view)
        return csrf

    def __init__(self, app):
        # The cookie the session rides in. SameSite=Lax means a browser
        # will not attach it to a cross-site POST at all, which stops the
        # attack one step earlier than the token does; the token stays
        # because Lax is a browser's promise and not ours, and because a
        # product may set SameSite=None for a client on another site.
        # Not setdefault: Flask ships both keys already present, SameSite
        # as None, so setdefault sees a key that exists and leaves the
        # protection off while looking like it turned it on.
        if app.config.get("SESSION_COOKIE_SAMESITE") is None:
            app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
        if app.config.get("SESSION_COOKIE_HTTPONLY") is None:
            app.config["SESSION_COOKIE_HTTPONLY"] = True

        if not app.config.get("WTF_CSRF_ENABLED", True):
            # Templates still call csrf_token() in their forms; without the
            # extension the global does not exist and every form page would
            # crash under the testing configuration. An empty token keeps
            # them rendering while the check itself stays off.
            app.jinja_env.globals.setdefault("csrf_token", lambda: "")
            logger.debug("CSRF protection is off for this configuration")
            return

        # The instance prepared before the features, carrying whatever they
        # exempted. Created here when the manager is used on its own.
        CSRFManager.prepare(app).init_app(app)
        logger.debug("CSRF protection registered")


def exempt(view, app=None):
    """Take one view out of the check.

    For an endpoint that is authenticated by something other than a session
    cookie, a token-authenticated API, where a CSRF token means nothing and
    a browser's ambient credentials are not what admits the caller. Nothing
    that a session can reach should use this.

    The exemption goes to ``app``, or to the current app when there is an
    app context. With neither, as a decorator at import time, it is kept
    and applied to each app's CSRFProtect when that app creates or binds it.
    """
    if app is None and has_app_context():
        app = current_app._get_current_object()
    if app is None:
        identifier = _view_identifier(view)
        if identifier not in _pending_exemptions:
            _pending_exemptions.append(identifier)
        return view
    csrf = CSRFManager.prepare(app)
    if csrf is not None:
        csrf.exempt(view)
    return view
