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
"""

from flask import current_app, has_request_context, request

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
