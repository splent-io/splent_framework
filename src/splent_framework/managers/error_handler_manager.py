import os
import types
from collections.abc import Callable
from flask import current_app, jsonify, render_template, render_template_string, request
from jinja2 import TemplateNotFound
from werkzeug.exceptions import HTTPException, InternalServerError

from splent_framework.layout.shells import shell
from splent_framework.managers.config_manager import import_product_module

# The 403 the framework draws itself when neither the product nor a feature
# ships one: the application shell, so the account keeps its sidebar and
# everything it can still do, with the copy the admin panel's 403 uses.
# ``layout`` is shell("app"), base_template.html unless SPLENT_SHELL_APP
# names another template.
FORBIDDEN_PAGE = """{% extends layout %}
{% block title %}{{ title }}{% if site_name %} · {{ site_name }}{% endif %}{% endblock %}
{% block head %}{{ super() }}<meta name="robots" content="noindex, nofollow">{% endblock %}
{% block content %}
<div class="splent-error text-center py-4">
    <p class="display-4 fw-bold mb-2" aria-hidden="true">403</p>
    <h1 class="h3 mb-3">{{ title }}</h1>
    <p class="text-muted mb-4">{{ text }}</p>
    <a href="{{ request.script_root }}/" class="btn btn-primary">{{ back }}</a>
</div>
{% endblock %}
"""


def _translate(text: str) -> str:
    """``text`` in the language in force, or as written without Babel."""
    if "babel" not in current_app.extensions:
        return text
    from flask_babel import gettext

    return gettext(text)


def _anonymous_visitor() -> bool:
    """True only when Flask-Login is set up and nobody is signed in."""
    if not hasattr(current_app, "login_manager"):
        return False
    try:
        from flask_login import current_user

        return not current_user.is_authenticated
    except Exception:
        return False


def _wants_json() -> bool:
    """Whether the client sent JSON or prefers it to HTML (an API client)."""
    if request.is_json:
        return True
    accept = request.accept_mimetypes
    return accept["application/json"] > accept["text/html"]


#: The ``code`` of the JSON answer when an error page cannot be drawn.
_PLAIN_CODES = {
    400: "bad_request",
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    413: "body_too_large",
    500: "internal_error",
}


def _plain_message(code: int) -> str:
    """The standard phrase for ``code``, in English: no catalog is safe to
    read when drawing the page itself has just failed."""
    from werkzeug.http import HTTP_STATUS_CODES

    return HTTP_STATUS_CODES.get(code, "Error")


def _size_text(size: int) -> str:
    """16 MB, 512 KB or 100 bytes, whichever reads exactly."""
    if size % (1024 * 1024) == 0:
        return f"{size // (1024 * 1024)} MB"
    if size % 1024 == 0:
        return f"{size // 1024} KB"
    return f"{size} bytes"


class ErrorHandlerManager:
    def __init__(self, app) -> None:
        self.app = app
        self.custom_handlers = self._import_custom_handlers()

    def _import_custom_handlers(self) -> types.ModuleType | None:
        splent_app = os.getenv("SPLENT_APP", "splent_app")
        return import_product_module(splent_app, "errors")

    def _get_handler(self, name: str, fallback: Callable) -> Callable:
        if self.custom_handlers and hasattr(self.custom_handlers, name):
            return getattr(self.custom_handlers, name)
        return fallback

    def _answer(self, name: str, fallback: Callable, e, code: int):
        """The page for ``code``, or a plain answer if drawing it fails.

        An error page runs the context processors like any page, so during a
        database outage the 500 page itself raised (the signed-in user is
        loaded from the dead database) and gunicorn answered an empty 500.
        """
        handler = self._get_handler(name, fallback)
        try:
            return handler(self.app, e)
        except Exception:
            self.app.logger.exception("The %s page could not be drawn", code)
            if _wants_json():
                body = {"error": _plain_message(code), "code": _PLAIN_CODES[code]}
                return jsonify(body), code
            if isinstance(e, HTTPException):
                return e.get_response()
            return InternalServerError().get_response()

    def register_error_handlers(self) -> None:
        @self.app.errorhandler(500)
        def internal_error(e):
            return self._answer("handle_500", self._default_500, e, 500)

        @self.app.errorhandler(404)
        def not_found_error(e):
            return self._answer("handle_404", self._default_404, e, 404)

        @self.app.errorhandler(403)
        def forbidden_error(e):
            return self._answer("handle_403", self._default_403, e, 403)

        @self.app.errorhandler(401)
        def unauthorized_error(e):
            return self._answer("handle_401", self._default_401, e, 401)

        @self.app.errorhandler(400)
        def bad_request_error(e):
            return self._answer("handle_400", self._default_400, e, 400)

        @self.app.errorhandler(413)
        def too_large_error(e):
            return self._answer("handle_413", self._default_413, e, 413)

    # The fallbacks render the product's error templates; the framework
    # ships none. Without the template the original status is answered
    # with the plain page rather than turning every error into a 500.

    @staticmethod
    def _render_or_plain(template: str, e, code: int):
        try:
            return render_template(template), code
        except TemplateNotFound:
            if isinstance(e, HTTPException):
                return e.get_response()
            return InternalServerError().get_response()

    @staticmethod
    def _default_500(app, e):
        app.logger.error("Internal Server Error: %s", str(e))
        return ErrorHandlerManager._render_or_plain("500.html", e, 500)

    @staticmethod
    def _default_404(app, e):
        app.logger.warning("Page Not Found: %s", str(e))
        return ErrorHandlerManager._render_or_plain("404.html", e, 404)

    @staticmethod
    def _default_403(app, e):
        """The page for a screen the account's role cannot open.

        ``role_required`` answers 403 from every feature, so this is where
        it gets a page, and no feature has to write a handler of its own.
        In order: the product's ``403.html``, an ``errors/403.html`` that a
        feature (a theme, a skin) ships, then the framework's page inside
        the application shell, ``shell("app")``, which is the product's
        ``base_template.html`` unless ``SPLENT_SHELL_APP`` names another
        template. Without a shell, or if the page cannot be drawn, the
        plain 403 rather than a server error.
        """
        app.logger.warning("Forbidden: %s", str(e))
        try:
            return render_template(["403.html", "errors/403.html"]), 403
        except TemplateNotFound:
            pass
        except Exception:
            app.logger.exception("The 403 page could not be rendered")
            return e.get_response()
        try:
            return (
                render_template_string(
                    FORBIDDEN_PAGE,
                    layout=shell("app"),
                    title=_translate("Access denied"),
                    text=_translate(
                        "Sign in with an account that can open this screen."
                        if _anonymous_visitor()
                        else "Your account cannot open this screen."
                    ),
                    back=_translate("Back to the site"),
                    site_name=app.config.get("SITE_NAME")
                    or os.getenv("SPLENT_APP", ""),
                ),
                403,
            )
        except TemplateNotFound:
            return e.get_response()
        except Exception:
            app.logger.exception("The 403 page could not be rendered")
            return e.get_response()

    @staticmethod
    def _default_401(app, e):
        app.logger.warning("Unauthorized Access: %s", str(e))
        return ErrorHandlerManager._render_or_plain("401.html", e, 401)

    @staticmethod
    def _default_413(app, e):
        """A body over MAX_CONTENT_LENGTH, never a 500.

        A client that sent JSON or asks for it (the splent CLI, any API
        client) gets JSON in the shape the SPLENT APIs answer refusals with.
        A browser gets the product's ``413.html`` when it ships one,
        otherwise the plain 413.
        """
        limit = app.config.get("MAX_CONTENT_LENGTH")
        app.logger.warning("Request body too large (limit %s bytes): %s", limit, str(e))
        if _wants_json():
            if limit:
                message = _translate(
                    "The request body is larger than the {limit} limit."
                ).format(limit=_size_text(limit))
            else:
                message = _translate("The request body is too large.")
            return jsonify({"error": message, "code": "body_too_large"}), 413
        return ErrorHandlerManager._render_or_plain("413.html", e, 413)

    @staticmethod
    def _default_400(app, e):
        app.logger.warning("Bad Request: %s", str(e))
        return ErrorHandlerManager._render_or_plain("400.html", e, 400)
