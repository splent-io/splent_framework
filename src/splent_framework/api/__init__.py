"""What every HTTP API of a product answers the same way.

A feature that serves an API (a hub's datasets, a marketplace's SPLs)
declares its resources; how errors, pages, caching and deprecation look is
decided here once, after the practices the IETF wrote down:

- **Errors** (``problem``, RFC 9457): every answer under an API prefix
  (SPLENT_API_PREFIXES, ``/api/`` by default) that is an error is
  ``application/problem+json`` with ``type``, ``title``, ``status``,
  ``detail``, ``instance`` and a ``code``, field errors under ``errors``.
  That holds for an address nobody serves (404), a method it does not
  take (405, with ``Allow``), a failure nobody caught (500, never the
  exception's text) and any ``abort``: the app's HTML error pages are for
  people. A view raises ``Problem`` for its own, which answers problem+json
  wherever it is raised.
- **Pages** (``paginate``): keyset pagination over a query, ordered by
  columns that end in a unique one, so a page never skips nor repeats rows
  that came in meanwhile and the thousandth page costs what the first does.
  The cursor is opaque. ``page_answer`` gives ``{data, page, links}`` (self,
  first, next) and the ``Link`` header (RFC 8288).
- **Long work** (``accepted``): 202 with ``Location``, the resource whose
  state says how the work goes, and ``Retry-After``.
- **Caching** (``conditional``): a strong ETag of the answer, and 304 for a
  client that holds it (If-None-Match).
- **Deprecation** (``deprecate``): ``Deprecation`` (RFC 9745), ``Sunset``
  (RFC 8594) and ``Link: <successor>; rel="successor-version"`` on every
  answer of an API that has a successor.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import sys
from dataclasses import dataclass
from datetime import date, datetime, timezone
from email.utils import format_datetime
from urllib.parse import urlencode

from flask import current_app, got_request_exception, has_request_context, request
from werkzeug.exceptions import HTTPException, InternalServerError

PROBLEM = "application/problem+json"
DEFAULT_LIMIT = 20
MAX_LIMIT = 100


# ── Errors ──────────────────────────────────────────────────────────────


class Problem(Exception):
    """An error a view answers as problem+json: ``Problem(404, "not_found",
    "No dataset with that id.")``. ``errors`` names what is wrong with each
    field; ``headers`` go with it (Retry-After, WWW-Authenticate); ``extra``
    are members of the problem's own (RFC 9457 §3.2), such as the reason a
    token was refused or the limit that was reached. They never replace a
    standard member."""

    def __init__(
        self,
        status: int,
        code: str,
        detail: str = "",
        *,
        title: str | None = None,
        errors: dict | None = None,
        headers: dict | None = None,
        extra: dict | None = None,
    ):
        super().__init__(detail or code)
        self.status = status
        self.code = code
        self.detail = detail
        self.title = title
        self.errors = errors or {}
        self.headers = headers or {}
        self.extra = dict(extra or {})


_TITLES = {
    400: "Bad request",
    401: "Not authenticated",
    403: "Not allowed",
    404: "Not found",
    405: "Method not allowed",
    406: "Not acceptable",
    409: "Conflict",
    410: "Gone",
    412: "Precondition failed",
    413: "Too large",
    415: "Unsupported media type",
    422: "Unprocessable",
    423: "Locked",
    428: "Precondition required",
    429: "Too many requests",
    451: "Unavailable for legal reasons",
    500: "Internal error",
    502: "Bad gateway",
    503: "Unavailable",
}

_CODES = {
    400: "bad_request",
    401: "not_authenticated",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    406: "not_acceptable",
    409: "conflict",
    410: "gone",
    412: "precondition_failed",
    413: "too_large",
    415: "unsupported_media_type",
    422: "unprocessable",
    423: "locked",
    428: "precondition_required",
    429: "too_many_requests",
    451: "unavailable_for_legal_reasons",
    500: "internal_error",
    502: "bad_gateway",
    503: "unavailable",
}


#: The OpenAPI schema of a problem+json answer, for the documents of the
#: features' APIs.
PROBLEM_SCHEMA = {
    "title": "Problem",
    "type": "object",
    "description": "An error, as RFC 9457 writes it",
    "required": ["type", "title", "status", "code"],
    "properties": {
        "type": {"type": "string", "description": "about:blank"},
        "title": {
            "type": "string",
            "description": "What kind of error it is, for a person",
        },
        "status": {"type": "integer", "description": "The HTTP status"},
        "code": {"type": "string", "description": "What went wrong, for a program"},
        "detail": {
            "type": "string",
            "description": "What went wrong this time, for a person",
        },
        "instance": {"type": "string", "description": "The path that answered it"},
        "errors": {
            "type": "object",
            "additionalProperties": {"type": "string"},
            "description": "What is wrong with each field or parameter",
        },
    },
    "additionalProperties": True,
}


def problem_response(problem: Problem):
    """The problem+json answer of ``problem``."""
    body = {
        "type": "about:blank",
        "title": problem.title or _TITLES.get(problem.status, "Error"),
        "status": problem.status,
        "code": problem.code,
    }
    if problem.detail:
        body["detail"] = problem.detail
    if has_request_context():
        body["instance"] = request.path
    if problem.errors:
        body["errors"] = problem.errors
    for name, value in problem.extra.items():
        body.setdefault(name, value)
    response = current_app.response_class(
        json.dumps(body, ensure_ascii=False), status=problem.status, mimetype=PROBLEM
    )
    for name, value in problem.headers.items():
        response.headers[name] = value
    return response


def _prefixes() -> tuple[str, ...]:
    configured = current_app.config.get("SPLENT_API_PREFIXES") or ("/api/",)
    if isinstance(configured, str):
        configured = [p.strip() for p in configured.split(",") if p.strip()]
    return tuple(configured)


def is_api_request() -> bool:
    return has_request_context() and request.path.startswith(_prefixes())


def _from_http(error: HTTPException) -> Problem:
    status = error.code or 500
    headers = {
        name: value
        for name, value in error.get_headers()
        if name.lower() in ("allow", "retry-after", "www-authenticate")
    }
    detail = ""
    # An abort with words of its own says them; the generic description of
    # Werkzeug says nothing a client can use.
    description = getattr(error, "description", "") or ""
    if description and description != type(error).description:
        detail = str(description)
    return Problem(
        status, _CODES.get(status, f"http_{status}"), detail, headers=headers
    )


def _blueprint_handles(app, error) -> bool:
    """Whether a blueprint of the request answers ``error`` itself: an API
    that chose its own error format (a frozen v1) keeps it."""
    for name in request.blueprints:
        spec = app.error_handler_spec.get(name, {})
        for code in (error.code, None):
            handlers = spec.get(code) or {}
            if any(cls in handlers for cls in type(error).__mro__):
                return True
    return False


def init_app(app) -> None:
    """Answer every error under an API prefix as problem+json, ahead of the
    app's HTML error pages and of any feature's that replaces them for the
    whole app. A blueprint's own error handlers still have the last word."""
    if app.extensions.get("splent_api"):
        return
    app.extensions["splent_api"] = True
    handle_http = app.handle_http_exception
    handle_user = app.handle_user_exception
    handle_any = app.handle_exception

    def handle_http_exception(error):
        if (
            is_api_request()
            and (error.code or 0) >= 400
            and not _blueprint_handles(app, error)
        ):
            return problem_response(_from_http(error))
        return handle_http(error)

    def handle_user_exception(error):
        if isinstance(error, Problem):
            return problem_response(error)
        return handle_user(error)

    def handle_exception(error):
        if not is_api_request() or _blueprint_handles(
            app, InternalServerError(original_exception=error)
        ):
            return handle_any(error)
        propagate = app.config.get("PROPAGATE_EXCEPTIONS")
        if propagate is None:
            propagate = app.testing or app.debug
        if propagate:
            return handle_any(error)
        got_request_exception.send(app, _async_wrapper=app.ensure_sync, exception=error)
        app.log_exception(sys.exc_info())
        return app.finalize_request(
            problem_response(Problem(500, "internal_error")), from_error_handler=True
        )

    app.handle_http_exception = handle_http_exception
    app.handle_user_exception = handle_user_exception
    app.handle_exception = handle_exception


# ── Pages ───────────────────────────────────────────────────────────────


def encode_cursor(values: list) -> str:
    raw = json.dumps(values, separators=(",", ":"), default=_jsonable).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(cursor: str) -> list:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        values = json.loads(base64.urlsafe_b64decode(padded.encode()))
    except (binascii.Error, ValueError, UnicodeDecodeError):
        values = None
    if not isinstance(values, list):
        raise Problem(
            400,
            "invalid_cursor",
            "Not a cursor this API gave out.",
            errors={"cursor": "Not a cursor this API gave out."},
        )
    return values


def _jsonable(value):
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    raise TypeError(f"{type(value).__name__} is not JSON")


def read_limit(args=None, default: int = DEFAULT_LIMIT, most: int = MAX_LIMIT) -> int:
    """``limit`` of the request: a whole number from 1 to ``most``."""
    args = request.args if args is None else args
    raw = args.get("limit")
    if raw in (None, ""):
        return default
    try:
        limit = int(raw)
    except ValueError:
        limit = 0
    if not 1 <= limit <= most:
        message = f"A whole number from 1 to {most}."
        raise Problem(400, "invalid_parameter", message, errors={"limit": message})
    return limit


@dataclass
class Page:
    items: list
    limit: int
    next_cursor: str | None = None
    total: int | None = None


def paginate(
    query,
    order: list,
    limit: int,
    cursor: str | None = None,
    *,
    total: bool = False,
    value_of=None,
) -> Page:
    """A page of ``query``, keyset paginated.

    ``order`` is a list of ``(column, "asc"|"desc")`` of columns that are
    never null, whose last is unique (the primary key), so the order is
    total. The cursor holds the
    last row's values of those columns; the next page is the rows after it,
    compared column by column, so no row is skipped or repeated when rows
    come in meanwhile, and no page costs more than the first. ``total``
    counts the rows of the query (a second query; ask for it on purpose).
    ``value_of(row, column)`` reads a row's value of a column of the order,
    for a query whose rows do not carry it as an attribute (a column of a
    joined table).
    """
    from sqlalchemy import and_, or_

    if not order:
        raise ValueError("A page needs an order that ends in a unique column.")
    ordered = query.order_by(
        *[
            column.asc() if direction == "asc" else column.desc()
            for column, direction in order
        ]
    )
    if cursor:
        values = decode_cursor(cursor)
        if len(values) != len(order):
            raise Problem(
                400,
                "invalid_cursor",
                "Not a cursor of this list.",
                errors={"cursor": "Not a cursor of this list."},
            )
        values = [_typed(column, value) for (column, _), value in zip(order, values)]
        after = []
        for depth in range(len(order)):
            terms = [order[i][0] == values[i] for i in range(depth)]
            column, direction = order[depth]
            value = values[depth]
            terms.append(column > value if direction == "asc" else column < value)
            after.append(and_(*terms))
        ordered = ordered.filter(or_(*after))
    rows = ordered.limit(limit + 1).all()
    more = len(rows) > limit
    rows = rows[:limit]
    next_cursor = None
    if more and rows:
        last = rows[-1]
        read = value_of or _value_of
        next_cursor = encode_cursor([read(last, column) for column, _ in order])
    counted = query.order_by(None).count() if total else None
    return Page(items=rows, limit=limit, next_cursor=next_cursor, total=counted)


def _typed(column, value):
    """A cursor's value as the column holds it: a date travels as text."""
    try:
        kind = column.type.python_type
    except (AttributeError, NotImplementedError):
        return value
    if isinstance(value, str) and kind in (datetime, date):
        try:
            return kind.fromisoformat(value)
        except ValueError:
            raise Problem(
                400,
                "invalid_cursor",
                "Not a cursor of this list.",
                errors={"cursor": "Not a cursor of this list."},
            ) from None
    return value


def _value_of(row, column):
    value = getattr(row, column.key)
    return value.isoformat() if isinstance(value, (datetime, date)) else value


def _url_with(**changes) -> str:
    args = request.args.to_dict(flat=False)
    for name, value in changes.items():
        if value is None:
            args.pop(name, None)
        else:
            args[name] = [str(value)]
    query = urlencode(args, doseq=True)
    return request.base_url + (f"?{query}" if query else "")


def page_answer(data: list, page: Page, **extra):
    """``{data, page, links}`` and the Link header of a page of results."""
    links = {"self": _url_with()}
    if request.args.get("cursor"):
        links["first"] = _url_with(cursor=None)
    if page.next_cursor:
        links["next"] = _url_with(cursor=page.next_cursor)
    meta = {"limit": page.limit}
    if page.total is not None:
        meta["total"] = page.total
    body = {"data": data, "page": meta, "links": links, **extra}
    response = current_app.response_class(
        json.dumps(body, ensure_ascii=False, default=_jsonable),
        mimetype="application/json",
    )
    response.headers["Link"] = ", ".join(
        f'<{url}>; rel="{rel}"' for rel, url in links.items()
    )
    return response


# ── Work that takes long ────────────────────────────────────────────────


def accepted(location: str, body: dict | None = None, retry_after: int = 5):
    """202 Accepted for work that goes on after the answer: ``Location`` is
    the resource whose state says how it goes (a publication, a dataset
    being built), never a task of this process, which another worker of the
    app does not know; ``Retry-After`` says when to ask it."""
    response = current_app.response_class(
        json.dumps(body or {}, ensure_ascii=False, default=_jsonable),
        status=202,
        mimetype="application/json",
    )
    response.headers["Location"] = location
    response.headers["Retry-After"] = str(retry_after)
    return response


# ── Caching ─────────────────────────────────────────────────────────────


def conditional(response, private: bool = False):
    """A strong ETag of ``response``'s body, and 304 Not Modified when the
    client already holds it. Lets caches keep public answers a minute.

    The answer varies with Authorization: a shared cache must not hand the
    public answer to a request with a token, which may be told more."""
    if response.status_code != 200 or response.direct_passthrough:
        return response
    tag = hashlib.sha256(response.get_data()).hexdigest()[:32]
    response.set_etag(tag)
    response.headers["Cache-Control"] = (
        "private, no-cache" if private else "public, max-age=60"
    )
    response.vary.add("Authorization")
    return response.make_conditional(request)


# ── Deprecation ─────────────────────────────────────────────────────────


def deprecation_headers(since: datetime, sunset: datetime, successor: str) -> dict:
    """The headers of an answer of an API that has a successor."""
    since = since if since.tzinfo else since.replace(tzinfo=timezone.utc)
    sunset = sunset if sunset.tzinfo else sunset.replace(tzinfo=timezone.utc)
    return {
        "Deprecation": f"@{int(since.timestamp())}",
        "Sunset": format_datetime(sunset, usegmt=True),
        "Link": f'<{successor}>; rel="successor-version"',
    }


def deprecate(
    blueprint_or_app,
    *,
    since: datetime,
    sunset: datetime,
    successor: str,
    prefix: str = "",
) -> None:
    """Add the deprecation headers to every answer of ``blueprint_or_app``
    whose path starts with ``prefix`` (all of them by default)."""
    headers = deprecation_headers(since, sunset, successor)

    @blueprint_or_app.after_request
    def _deprecated(response):
        if not prefix or request.path.startswith(prefix):
            for name, value in headers.items():
                if name == "Link" and response.headers.get("Link"):
                    response.headers["Link"] = f"{response.headers['Link']}, {value}"
                else:
                    response.headers[name] = value
        return response
