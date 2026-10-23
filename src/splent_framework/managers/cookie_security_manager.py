"""Cookies are Secure whenever the request arrived over HTTPS.

``SPLENT_COOKIE_SECURE`` decides. ``true`` marks every cookie Secure,
``false`` never does, and left unset (``auto``) a cookie is Secure exactly
when the request reached the app over HTTPS, directly or through a proxy the
app trusts (``SPLENT_TRUSTED_PROXIES``). So a deployment behind TLS gets
Secure cookies, and the same image served over plain HTTP, the production
tutorial on a laptop or a local rehearsal, still lets people sign in. A
browser drops a Secure cookie that arrives over plain HTTP, so forcing it
there would leave everybody signed out.

Two cookies are set at different moments, so there are two hooks. The
session cookie is written after every after-request function has run, by
the session interface, whose ``get_cookie_secure`` is wrapped once the
session feature has installed it. Every other cookie (Flask-Login's
remember-me, a feature's own) is marked by an after-request function
registered before the features, so it runs after theirs.

SameSite is Lax unless ``SESSION_COOKIE_SAMESITE`` (and
``REMEMBER_COOKIE_SAMESITE``) says otherwise. ``None`` lets a client on
another site, an IDE that asks who is signed in, send the cookie along. A
browser refuses a SameSite=None cookie that is not Secure, so
:meth:`CookieSecurityManager.check_samesite` warns at start whenever one
may go out without it. None also gives up the browser's own defence
against cross-site writes, so every endpoint a session reaches has to keep
its CSRF token: :meth:`CookieSecurityManager.watch_csrf_exemptions` names
every view exempt from CSRF while a cookie is SameSite=None, at start and
whenever a feature exempts one later.
"""

import logging

from flask import Blueprint, current_app, has_request_context, request

from splent_framework.managers.csrf_manager import _view_identifier

logger = logging.getLogger(__name__)

AUTO = "auto"
CONFIG_KEY = "SPLENT_COOKIE_SECURE"


def cookie_mode(app):
    """True, False or ``auto``, as the config holds it."""
    value = app.config.get(CONFIG_KEY, AUTO)
    return value if value in (True, False) else AUTO


def wants_secure(app) -> bool:
    """Whether a cookie set now should be marked Secure."""
    mode = cookie_mode(app)
    if mode is not AUTO:
        return mode
    return has_request_context() and request.is_secure


def _is_secure(cookie: str) -> bool:
    return any(part.strip().lower() == "secure" for part in cookie.split(";")[1:])


class CookieSecurityManager:
    """Keeps every cookie the app sets Secure when the request was HTTPS."""

    @staticmethod
    def init_app(app) -> None:
        app.after_request(CookieSecurityManager.mark_secure)

    @staticmethod
    def follow_the_request(app) -> None:
        """Make the session cookie follow the request, whatever the interface.

        Flask's own interface and Flask-Session's both ask
        ``get_cookie_secure`` when they write the cookie.
        """
        interface = app.session_interface
        if getattr(interface, "_splent_cookie_security", False):
            return
        original = interface.get_cookie_secure

        def get_cookie_secure(app_):
            if cookie_mode(app_) is False:
                return False
            return bool(original(app_)) or wants_secure(app_)

        interface.get_cookie_secure = get_cookie_secure
        interface._splent_cookie_security = True

    @staticmethod
    def check_samesite(app) -> list[str]:
        """Warn about a SameSite=None cookie that may go out without Secure.

        Runs once the operator's settings are in. Returns the cookies it
        warned about, by config prefix, for the tests.
        """
        mode = cookie_mode(app)
        warned = []
        for prefix, label in (("SESSION", "session"), ("REMEMBER", "remember-me")):
            samesite = str(app.config.get(f"{prefix}_COOKIE_SAMESITE") or "")
            if samesite.lower() != "none":
                continue
            forced = app.config.get(f"{prefix}_COOKIE_SECURE") is True
            # The session interface asks the switch first, so false wins
            # there; Flask-Login sets the remember-me flag itself.
            if mode is True or (forced and (prefix == "REMEMBER" or mode is AUTO)):
                continue
            if mode is False:
                why = (
                    f"{CONFIG_KEY}=false never marks it Secure, so browsers "
                    "refuse it and nobody stays signed in"
                )
            else:
                why = (
                    "it is Secure only when the request arrived over HTTPS, "
                    "and over plain HTTP browsers refuse it. Behind a TLS "
                    "proxy set SPLENT_TRUSTED_PROXIES, or set "
                    f"{prefix}_COOKIE_SECURE=true"
                )
            logger.warning(
                "The %s cookie is SameSite=None without Secure: %s.", label, why
            )
            warned.append(prefix)
        CookieSecurityManager.watch_csrf_exemptions(app)
        return warned

    @staticmethod
    def watch_csrf_exemptions(app) -> list[str]:
        """Warn about the views outside CSRF while a cookie is SameSite=None.

        Under Lax a browser leaves the session off a POST from another
        site, so a view exempt from CSRF that also accepts the session
        (dataset's upload) cannot be posted to as the user from elsewhere.
        Under None it can. The views exempt now are named here, and a view
        exempted later (dataset exempts its API on the first request) is
        named when it is. Returns the names warned about now.
        """
        relaxed = [
            label
            for prefix, label in (("SESSION", "session"), ("REMEMBER", "remember-me"))
            if str(app.config.get(f"{prefix}_COOKIE_SAMESITE") or "").lower() == "none"
        ]
        if not relaxed:
            return []
        cookies = " and ".join(relaxed)
        csrf = app.extensions.get("splent_csrf")
        if csrf is None:
            if not app.config.get("WTF_CSRF_ENABLED", True) and not app.config.get(
                "TESTING"
            ):
                logger.warning(
                    "The %s cookie is SameSite=None and CSRF protection is off "
                    "(WTF_CSRF_ENABLED), so a page on any site can post every "
                    "form as the signed-in user.",
                    cookies,
                )
            return []

        def warn(name):
            logger.warning(
                "%s is exempt from CSRF while the %s cookie is SameSite=None: "
                "a page on any site can post to it with the user's session. "
                "Give it a defence of its own (a token the page cannot read, "
                "an Origin check) or keep the cookie Lax.",
                name,
                cookies,
            )

        names = sorted(str(view) for view in getattr(csrf, "_exempt_views", ()))
        names += sorted(
            f"Blueprint {getattr(blueprint, 'name', blueprint)}"
            for blueprint in getattr(csrf, "_exempt_blueprints", ())
        )
        for name in names:
            warn(name)

        if not getattr(csrf, "_splent_samesite_watch", False):
            original = csrf.exempt

            def exempt(view):
                result = original(view)
                warn(
                    f"Blueprint {view.name}"
                    if isinstance(view, Blueprint)
                    else _view_identifier(view)
                )
                return result

            csrf.exempt = exempt
            csrf._splent_samesite_watch = True
        return names

    @staticmethod
    def mark_secure(response):
        if not wants_secure(current_app):
            return response
        cookies = response.headers.getlist("Set-Cookie")
        if not cookies or all(_is_secure(cookie) for cookie in cookies):
            return response
        response.headers.remove("Set-Cookie")
        for cookie in cookies:
            response.headers.add(
                "Set-Cookie", cookie if _is_secure(cookie) else f"{cookie}; Secure"
            )
        return response
