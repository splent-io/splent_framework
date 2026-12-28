"""Code that runs around a screen, written once and used as a decorator.

::

    @middleware
    def token_page(call_next):
        response = call_next()
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    @reset_bp.route("/reset/<token>")
    @token_page
    def reset_password(token): ...

``call_next()`` runs what is below, the screen or the next decorator, and
returns its response. Return something else without calling it and the screen
does not run. ``request``, ``g`` and ``current_user`` are there as in a view.

A blueprint's ``group`` puts one on many screens (blueprints/base_blueprint.py).
"""

from functools import wraps

from flask import current_app, got_request_exception, make_response
from werkzeug.exceptions import InternalServerError


def middleware(function):
    """Make a decorator for views out of ``function(call_next)``.

    An error is a response like any other: when what is below aborts or
    fails, ``call_next()`` returns the error page the product answers with,
    so a header goes on that page too.
    """

    @wraps(function)
    def decorator(view):
        @wraps(view)
        def wrapper(*args, **kwargs):
            def call_next():
                try:
                    answer = current_app.ensure_sync(view)(*args, **kwargs)
                except Exception as error:
                    answer = _error_page(error)
                return make_response(answer)

            return function(call_next)

        return wrapper

    return decorator


def _error_page(error):
    """What the product answers to ``error``: Flask's own steps, taken here
    so the middleware still gets a response."""
    app = current_app._get_current_object()
    try:
        return app.handle_user_exception(error)
    except Exception as unhandled:
        if _propagates(app):
            raise
        got_request_exception.send(
            app, _async_wrapper=app.ensure_sync, exception=unhandled
        )
        app.log_exception((type(unhandled), unhandled, unhandled.__traceback__))
        return app.handle_user_exception(
            InternalServerError(original_exception=unhandled)
        )


def _propagates(app) -> bool:
    """Whether an unhandled error reaches the debugger or the test, as in
    Flask.handle_exception."""
    propagate = app.config.get("PROPAGATE_EXCEPTIONS")
    return (app.testing or app.debug) if propagate is None else bool(propagate)
