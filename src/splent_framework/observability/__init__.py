"""What a feature tells the operator about the health of what it depends on.

A feature that catches a failure of a service it relies on (Zenodo answers
500, the search index is unreachable, the SMTP server refuses the login)
and carries on in a degraded way says so, instead of a warning in a log
nobody reads::

    from splent_framework.observability import report_degraded

    try:
        client.index(dataset)
    except ConnectionError as exc:
        report_degraded("explore", "The search index is unreachable.", exc=exc)

``report_degraded`` always logs a warning. Whatever else happens to the
report is the business of the features that registered a reporter with
:func:`register_degradation_reporter`: splent_feature_observability sends
it to the error backend and to the alert channels, deduplicated. Without
one, the warning is all there is, so a feature calls it unconditionally and
never imports the feature that alerts.

Keep ``message`` free of personal data and of secrets: it is the same for
every occurrence of the problem ("The search index is unreachable."), which
is also what lets a reporter count the occurrences as one problem. What
varies goes in ``context``, which a reporter may drop.

:func:`request_id` names the request being served, for the log lines, the
audit trail and the error reports that belong to it.
"""

import logging
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone

logger = logging.getLogger(__name__)

REPORTERS_KEY = "splent_degradation_reporters"

#: The header a proxy (nginx's ``$request_id``) names the request with.
REQUEST_ID_HEADER = "X-Request-ID"
# What a request id taken from the header may be: an id, never a sentence,
# a path or anything that would need escaping in a log line.
_REQUEST_ID = re.compile(r"^[A-Za-z0-9._:-]{8,128}$")
_REQUEST_ID_ATTR = "_splent_request_id"


@dataclass
class Degradation:
    """One report, as a reporter receives it."""

    feature: str
    message: str
    exc: BaseException | None = None
    context: dict = field(default_factory=dict)
    request_id: str = ""
    occurred_at: datetime = field(
        default_factory=lambda: datetime.now(timezone.utc).replace(tzinfo=None)
    )


def register_degradation_reporter(name: str, reporter, app=None) -> None:
    """Make ``reporter(degradation)`` receive every report of ``app``.

    A second call with the same name replaces the first.
    """
    if app is None:
        from flask import current_app

        app = current_app._get_current_object()
    app.extensions.setdefault(REPORTERS_KEY, {})[name] = reporter


def degradation_reporters(app) -> dict:
    return dict(app.extensions.get(REPORTERS_KEY, {}))


def report_degraded(feature: str, message: str, *, exc=None, **context) -> None:
    """Say that ``feature`` works in a degraded way, and why.

    Args:
        feature: the feature that noticed, by its short name (``explore``).
        message: what is wrong, the same words every time it happens.
        exc: the exception caught, when there is one.
        **context: what varies from one occurrence to the next (a dataset
            id, the status a service answered). JSON values.

    Never raises: a reporter that fails is logged and the others still run.
    """
    logger.warning(
        "%s is degraded: %s",
        feature,
        message,
        exc_info=(type(exc), exc, exc.__traceback__) if exc is not None else None,
    )
    from flask import current_app, has_app_context

    if not has_app_context():
        return
    reporters = degradation_reporters(current_app)
    if not reporters:
        return
    report = Degradation(
        feature=str(feature),
        message=str(message),
        exc=exc,
        context=dict(context),
        request_id=request_id(),
    )
    for name, reporter in reporters.items():
        try:
            reporter(report)
        except Exception:
            logger.exception("The degradation reporter %r failed.", name)


def request_id() -> str:
    """The id of the request being served, or "" outside a request.

    The one a proxy put in ``X-Request-ID``, when it looks like an id;
    otherwise one made for the request on the first call, kept for the rest
    of it. Every log line, audit event and error report of one request then
    carries the same id, and so does the reverse proxy's access log when it
    sets the header (``proxy_set_header X-Request-ID $request_id``).
    """
    from flask import g, has_request_context, request

    if not has_request_context():
        return ""
    owner = request._get_current_object()
    kept = g.get(_REQUEST_ID_ATTR)
    if kept is not None and kept[0] is owner:
        return kept[1]
    given = (request.headers.get(REQUEST_ID_HEADER) or "").strip()
    value = given if _REQUEST_ID.match(given) else uuid.uuid4().hex
    setattr(g, _REQUEST_ID_ATTR, (owner, value))
    return value


__all__ = [
    "Degradation",
    "REQUEST_ID_HEADER",
    "degradation_reporters",
    "register_degradation_reporter",
    "report_degraded",
    "request_id",
]
