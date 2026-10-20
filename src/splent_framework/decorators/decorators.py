from functools import wraps

from flask import abort, current_app, request
from flask_login import current_user, login_required

# Finer rules a feature brings for screens another feature gates by role.
# edition_staff lets the staff of an edition into the events and editions
# admin although their account role is plain "user", while every other panel
# screen keeps refusing them. Keyed by endpoint prefix; populated once at
# startup (init_feature) and read-only while serving, like the template hook
# registry. Registering the same prefix again overrides.
_policies: dict[str, object] = {}


def register_access_policy(endpoint_prefix: str, policy) -> None:
    """Let ``policy`` decide who may open the endpoints under ``endpoint_prefix``.

    ``policy(user, endpoint, view_args)`` answers True to let the account in,
    False to refuse it, or None to leave the decision to the roles the screen
    asks for. It is asked only about an account that is signed in and active,
    by role_required and by has_role when given an endpoint. The longest
    matching prefix wins, and a policy that raises refuses.

    Usage, from the feature's init_feature::

        register_access_policy("events.admin", staff_of_some_edition)
    """
    _policies[endpoint_prefix] = policy


def clear_access_policies() -> None:
    """Remove every registered policy. Intended for use in test teardown."""
    _policies.clear()


def _policy_decision(endpoint: str, view_args) -> bool | None:
    """What the policy covering ``endpoint`` says, or None when none covers it."""
    matches = [prefix for prefix in _policies if endpoint.startswith(prefix)]
    if not matches:
        return None
    prefix = max(matches, key=len)
    try:
        decision = _policies[prefix](
            current_user._get_current_object(), endpoint, dict(view_args or {})
        )
    except Exception:
        current_app.logger.exception(
            "access policy for %r failed; refusing %s", prefix, endpoint
        )
        return False
    return None if decision is None else bool(decision)


def pass_or_abort(condition):
    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            if not condition(**kwargs):
                abort(404)
            return f(*args, **kwargs)

        return decorated_function

    return decorator


def has_role(*roles, endpoint=None, view_args=None) -> bool:
    """Whether the signed-in account is active and its ``role`` is in ``roles``.

    The question role_required asks, for the places that must not offer a
    door it would refuse: a sidebar link or a button shown to an account the
    page then answers with 403. Pass the ``endpoint`` the link opens when an
    access policy may cover it, so the link follows the policy too.
    """
    if not (
        getattr(current_user, "is_authenticated", False)
        and getattr(current_user, "active", False)
    ):
        return False
    if endpoint:
        decision = _policy_decision(endpoint, view_args)
        if decision is not None:
            return decision
    return getattr(current_user, "role", None) in roles


def role_required(*roles):
    """Require an authenticated, active user whose ``role`` is in ``roles``.

    The shared authorization vocabulary for all features: auth contributes the
    ``role`` column on User and every feature gates its screens with this
    decorator. Deny by default: a user without a ``role`` attribute (older auth
    versions) or with a role outside ``roles`` gets 403. An access policy
    registered for the endpoint decides before the roles do (see
    register_access_policy).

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
            if not has_role(
                *roles, endpoint=request.endpoint, view_args=request.view_args
            ):
                abort(403)
            return f(*args, **kwargs)

        return wrapper

    return decorator
