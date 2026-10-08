import os
import types
from collections.abc import Callable
from flask import render_template
from jinja2 import TemplateNotFound
from werkzeug.exceptions import HTTPException, InternalServerError

from splent_framework.managers.config_manager import import_product_module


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

    def register_error_handlers(self) -> None:
        @self.app.errorhandler(500)
        def internal_error(e):
            return self._get_handler("handle_500", self._default_500)(self.app, e)

        @self.app.errorhandler(404)
        def not_found_error(e):
            return self._get_handler("handle_404", self._default_404)(self.app, e)

        @self.app.errorhandler(401)
        def unauthorized_error(e):
            return self._get_handler("handle_401", self._default_401)(self.app, e)

        @self.app.errorhandler(400)
        def bad_request_error(e):
            return self._get_handler("handle_400", self._default_400)(self.app, e)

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
    def _default_401(app, e):
        app.logger.warning("Unauthorized Access: %s", str(e))
        return ErrorHandlerManager._render_or_plain("401.html", e, 401)

    @staticmethod
    def _default_400(app, e):
        app.logger.warning("Bad Request: %s", str(e))
        return ErrorHandlerManager._render_or_plain("400.html", e, 400)
