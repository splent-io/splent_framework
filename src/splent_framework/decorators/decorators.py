from functools import wraps

from flask import abort
from flask_login import current_user, login_required


def pass_or_abort(condition):
    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            if not condition(**kwargs):
                abort(404)
            return f(*args, **kwargs)

        return decorated_function

    return decorator


def has_role(*roles) -> bool:
    """Whether the signed-in account is active and its ``role`` is in ``roles``.

    The question role_required asks, for the places that must not offer a
    door it would refuse: a sidebar link or a button shown to an account the
    page then answers with 403.
    """
    return bool(
        getattr(current_user, "is_authenticated", False)
        and getattr(current_user, "active", False)
        and getattr(current_user, "role", None) in roles
    )


def role_required(*roles):
    """Require an authenticated, active user whose ``role`` is in ``roles``.

    The shared authorization vocabulary for all features: auth contributes the
    ``role`` column on User and every feature gates its screens with this
    decorator. Deny by default: a user without a ``role`` attribute (older auth
    versions) or with a role outside ``roles`` gets 403.

    Usage::

        @bp.route("/admin/courses")
        @role_required("staff", "admin")
        def admin_courses():
            ...
    """

    def decorator(f):
        @login_required
        @wraps(f)
        def wrapper(*args, **kwargs):
            if not has_role(*roles):
                abort(403)
            return f(*args, **kwargs)

        return wrapper

    return decorator
