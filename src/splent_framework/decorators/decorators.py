import logging
from contextlib import contextmanager
from functools import wraps

from flask import abort, current_app, request
from flask_login import current_user, login_required

logger = logging.getLogger(__name__)

#: The attribute role_required puts on the view it returns: the roles the
#: screen asks for. The menu registry reads it through required_roles(), so
#: an entry that names no roles still keeps out the accounts its screen
#: would answer with 403.
REQUIRED_ROLES_ATTR = "splent_required_roles"

# Finer rules a feature brings for screens another feature gates by role.
# edition_staff lets the staff of an edition into the events and editions
# admin although their account role is plain "user", while every other panel
# screen keeps refusing them. Keyed by endpoint prefix; populated once at
# startup (init_feature) and read-only while serving, like the template hook
# registry, so it is shared by every app the process builds.
_policies: dict[str, object] = {}


def register_access_policy(endpoint_prefix: str, policy) -> None:
    """Let ``policy`` decide who may open the endpoints under ``endpoint_prefix``.

    ``policy(user, endpoint, view_args)`` answers True to let the account in,
    False to refuse it, or None to pass. It is asked only about an account
    that is signed in and active, by role_required and by has_role when given
    an endpoint. Policies are asked from the longest matching prefix to the
    shortest, the first one that does not pass decides, and when all pass the
    roles the screen asks for decide. A policy that raises refuses.

    The prefix starts with the blueprint's name and a dot, so it never covers
    another blueprint whose name merely starts the same way.

    Usage, from the feature's init_feature::

        register_access_policy("events.admin", staff_of_some_edition)
    """
    blueprint, dot, _ = endpoint_prefix.partition(".")
    if not blueprint or not dot:
        raise ValueError(
            f"access policy prefix {endpoint_prefix!r} must start with the "
            "blueprint's name and a dot, for example 'events.admin'"
        )
    previous = _policies.get(endpoint_prefix)
    if previous is not None and previous is not policy:
        # Two features deciding the same screens: the later one wins, which
        # may open or close more than either meant, so it is said out loud.
        logger.warning(
            "access policy for %r replaced: %r takes the place of %r",
            endpoint_prefix,
            policy,
            previous,
        )
    _policies[endpoint_prefix] = policy


def clear_access_policies() -> None:
    """Remove every registered policy. Intended for use in test teardown."""
    _policies.clear()


@contextmanager
def isolated_access_policies():
    """Run a block with no access policies, and put the registered ones back.

    A feature's tests check its own gate this way in a product where another
    feature registered a policy at startup; clearing the registry instead
    would leave the rest of the test session without that policy. Policies
    registered inside the block are dropped when it ends.
    """
    saved = dict(_policies)
    _policies.clear()
    try:
        yield
    finally:
        _policies.clear()
        _policies.update(saved)


def _policy_decision(endpoint: str, view_args) -> bool | None:
    """What the policies covering ``endpoint`` say, or None when all pass."""
    matches = sorted(
        (prefix for prefix in _policies if endpoint.startswith(prefix)),
        key=len,
        reverse=True,
    )
    user = current_user._get_current_object()
    for prefix in matches:
        try:
            decision = _policies[prefix](user, endpoint, dict(view_args or {}))
        except Exception:
            current_app.logger.exception(
                "access policy for %r failed; refusing %s", prefix, endpoint
            )
            return False
        if decision is not None:
            return bool(decision)
    return None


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
    register_access_policy). The view it returns carries the roles, which
    :func:`required_roles` reads, so a menu entry for the screen hides
    itself from the accounts it would refuse. Stacked on another
    role_required, it carries only the roles both of them accept.

    Usage::

        @bp.route("/admin/courses")
        @role_required("staff", "admin")
        def admin_courses():
            ...
    """

    def decorator(f):
        @wraps(f)
        def wrapper(*args, **kwargs):
            if not has_role(
                *roles, endpoint=request.endpoint, view_args=request.view_args
            ):
                abort(403)
            return f(*args, **kwargs)

        guarded = login_required(wrapper)
        # Read by required_roles(). A decorator written with functools.wraps
        # on top of this one copies it along with the name. Stacked on
        # another role_required, both gates ask and only the roles they
        # share get through, so those are the ones the view carries.
        inner = getattr(f, REQUIRED_ROLES_ATTR, None)
        if inner is not None:
            kept = tuple(role for role in roles if role in inner)
        else:
            kept = roles
        setattr(guarded, REQUIRED_ROLES_ATTR, kept)
        return guarded

    return decorator


def required_roles(view) -> tuple | None:
    """The roles ``view`` asks for through role_required, or None.

    None means the view is not gated by role_required (it may still need a
    signed-in account). An empty tuple is ``role_required()`` with no roles,
    a screen nobody opens unless an access policy lets the account in.
    """
    roles = getattr(view, REQUIRED_ROLES_ATTR, None)
    return None if roles is None else tuple(roles)
