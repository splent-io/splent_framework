"""An audit trail any feature writes to, without depending on what keeps it.

Who did what, when, to what and from where: an account deleted, a token
revoked, a dataset withdrawn. A feature records the event where it
happens::

    from splent_framework.audit import record_event

    record_event(
        "dataset.withdrawn",
        target_type="dataset",
        target_id=dataset.id,
        data={"reason": code.value},
    )

Nothing is kept unless the product has a feature that stores the trail
(splent_feature_audit), which registers itself from its ``init_feature``
with :func:`register_audit_recorder`. Without one, ``record_event`` does
nothing and returns False, so a feature calls it unconditionally and never
imports the feature that stores it.

``record_event`` fills in what the caller should not have to:

- the actor, the account signed in to the request (Flask-Login's
  ``current_user``) unless the caller names one, and ``system`` outside a
  request (a command, a task);
- where the request came from: the client's address as the app sees it
  (behind the proxies SPLENT_TRUSTED_PROXIES counts), its user agent, the
  request id (:func:`splent_framework.observability.request_id`), the
  method and the endpoint. Never the URL, which may carry a token (a reset
  link) where the endpoint says the same without it;
- the time, in UTC.

``data`` holds the details, as JSON values. A key that names a credential
(``password``, ``token``, ``secret``, ``api_key``...) is kept with its value
removed, so a caller that passes a form's fields as they came cannot leak
one into the trail.

Pass ``session`` when the event belongs to a write that is not committed
yet, such as a receiver of auth's ``user-deleting``: the recorder adds the
event to that session, and it is kept or rolled back with the write it
describes. Without it, the recorder keeps the event at once, in a
transaction of its own, whatever happens to the caller's.

A recorder that fails is logged and the call returns False. The action the
event describes has happened, or is about to, and the trail must not undo
it; the log line says what was lost.
"""

import json
import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone

logger = logging.getLogger(__name__)

RECORDER_KEY = "splent_audit_recorder"

#: How an action ended. "denied" is a refusal on purpose (a permission, a
#: throttle), "failure" one that went wrong.
OUTCOMES = ("success", "failure", "denied")

#: Who acted: an account, nobody signed in, or the system itself (a
#: command, a task, a timer).
ACTORS = ("user", "anonymous", "system")

#: ``area.verb``, in small letters: ``account.deleted``, ``token.revoked``.
ACTION = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$")

#: The longest a target id, a user agent or an endpoint is kept.
MAX_TARGET_ID = 64
MAX_USER_AGENT = 255
MAX_ENDPOINT = 128
#: The JSON of ``data`` past this many characters is replaced by a note.
MAX_DATA = 4096

REMOVED = "[removed]"

# A key whose name says it holds a credential, alone or as a word of the
# name (new_password, csrf_token, x_api_key), but not the id of one
# (token_id, which names the row, not the secret).
_SECRET_KEY = re.compile(
    r"(^|_)(password|passwd|secret|token|apikey|api_key|authorization|cookie|"
    r"csrf|dsn|otp)(_|$)"
)
_HARMLESS_SUFFIX = ("_id", "_ids", "_count", "_type", "_name", "_prefix")


def utcnow() -> datetime:
    """Now, in UTC, without the zone, the way SPLENT's DateTime columns
    store it."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


@dataclass
class AuditEvent:
    """One event, as the recorder receives it."""

    action: str
    outcome: str = "success"
    actor: str = "system"
    actor_id: int | None = None
    target_type: str = ""
    target_id: str = ""
    data: dict = field(default_factory=dict)
    ip: str = ""
    user_agent: str = ""
    request_id: str = ""
    method: str = ""
    endpoint: str = ""
    occurred_at: datetime = field(default_factory=utcnow)
    #: The session of the write the event belongs to, or None to keep it at
    #: once. Not part of the event: the recorder writes through it.
    session: object = field(default=None, repr=False, compare=False)


def register_audit_recorder(recorder, app=None) -> None:
    """Make ``recorder(event)`` keep every event of ``app``.

    One per app, the feature that stores the trail; a second call replaces
    the first. ``recorder`` receives an :class:`AuditEvent` and either adds
    it to ``event.session`` or keeps it at once.
    """
    if app is None:
        from flask import current_app

        app = current_app._get_current_object()
    app.extensions[RECORDER_KEY] = recorder


def audit_recorder(app=None):
    """The recorder of ``app`` (the current app by default), or None."""
    if app is None:
        from flask import current_app, has_app_context

        if not has_app_context():
            return None
        app = current_app._get_current_object()
    return app.extensions.get(RECORDER_KEY)


def audit_enabled(app=None) -> bool:
    """Whether events are kept, that is, whether a recorder is registered."""
    return audit_recorder(app) is not None


def record_event(
    action: str,
    *,
    target_type: str = "",
    target_id=None,
    actor=None,
    outcome: str = "success",
    data: dict | None = None,
    session=None,
) -> bool:
    """Record that ``action`` happened. True when a recorder kept it (or
    added it to ``session``), False when nothing keeps the trail or the
    recorder failed.

    Args:
        action: ``area.verb`` in small letters, ``account.deleted``.
        target_type: what the action was on, ``user``, ``dataset``,
            ``api_token``.
        target_id: which one. Kept as text.
        actor: who did it: an account (anything with an ``id``), an
            account's id, ``"system"``, or None for the account signed in to
            the request (``system`` outside one).
        outcome: one of :data:`OUTCOMES`.
        data: details, as JSON values. Credentials are removed.
        session: the session of an uncommitted write the event belongs to.

    Raises:
        ValueError: for an action that is not ``area.verb``, or an unknown
            outcome, whether or not a recorder is registered, so the
            mistake shows in the tests of a product without the trail.
    """
    if not isinstance(action, str) or not ACTION.match(action):
        raise ValueError(
            f"An audit action is area.verb in small letters, such as "
            f"'account.deleted', not {action!r}."
        )
    if outcome not in OUTCOMES:
        raise ValueError(
            f"An audit outcome is one of {', '.join(OUTCOMES)}, not {outcome!r}."
        )
    recorder = audit_recorder()
    if recorder is None:
        return False
    event = AuditEvent(
        action=action,
        outcome=outcome,
        target_type=str(target_type or "")[:MAX_ENDPOINT],
        target_id="" if target_id is None else str(target_id)[:MAX_TARGET_ID],
        data=scrub_data(data),
        session=session,
    )
    event.actor, event.actor_id = _actor(actor)
    _from_the_request(event)
    try:
        recorder(event)
    except Exception:
        logger.exception(
            "The audit trail could not record %s on %s %s.",
            action,
            event.target_type or "nothing",
            event.target_id,
        )
        return False
    return True


def scrub_data(data) -> dict:
    """``data`` as JSON values, with every credential's value removed and
    the whole of it bounded (:data:`MAX_DATA`)."""
    if not data:
        return {}
    if not isinstance(data, dict):
        data = {"value": data}
    cleaned = json.loads(json.dumps(_scrub(data), default=str))
    if len(json.dumps(cleaned)) > MAX_DATA:
        return {"truncated": True, "keys": sorted(cleaned)[:50]}
    return cleaned


def secret_key(name) -> bool:
    """Whether a key named ``name`` holds a credential."""
    text = str(name).strip().lower().replace("-", "_")
    if text.endswith(_HARMLESS_SUFFIX):
        return False
    return bool(_SECRET_KEY.search(text))


def _scrub(value):
    if isinstance(value, dict):
        return {
            str(key): REMOVED if secret_key(key) else _scrub(item)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple, set)):
        return [_scrub(item) for item in value]
    return value


def _actor(actor) -> tuple[str, int | None]:
    if actor == "system":
        return "system", None
    if actor is not None:
        actor_id = getattr(actor, "id", actor)
        if actor_id is None:
            # An account not written yet: someone, not known by an id.
            return "user", None
        try:
            return "user", int(actor_id)
        except (TypeError, ValueError):
            raise ValueError(
                f"An audit actor is an account, its id or 'system', not {actor!r}."
            ) from None
    from flask import has_request_context

    if not has_request_context():
        return "system", None
    try:
        from flask_login import current_user

        if current_user and current_user.is_authenticated:
            return "user", int(current_user.id)
    except Exception:
        # No login manager in this app, or the account cannot be loaded:
        # the event is still worth keeping, as an anonymous one.
        pass
    return "anonymous", None


def _from_the_request(event: AuditEvent) -> None:
    from flask import has_request_context, request

    if not has_request_context():
        return
    from splent_framework.observability import request_id

    event.ip = request.remote_addr or ""
    event.user_agent = (request.headers.get("User-Agent") or "")[:MAX_USER_AGENT]
    event.request_id = request_id()
    event.method = request.method or ""
    event.endpoint = (request.endpoint or "")[:MAX_ENDPOINT]


__all__ = [
    "ACTORS",
    "OUTCOMES",
    "AuditEvent",
    "audit_enabled",
    "audit_recorder",
    "record_event",
    "register_audit_recorder",
    "scrub_data",
    "secret_key",
]
