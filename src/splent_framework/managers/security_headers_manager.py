"""The HTTP headers every response of a SPLENT product carries.

Until now the app sent none, so whatever a reverse proxy did not add was
missing: the admin panel and the token pages could be framed by any site,
a browser was free to guess a content type, every link to another site
carried the full URL in its Referer, and a page a signed-in member of staff
had seen could be kept in a shared computer's cache.

The policy, applied after every request:

``X-Content-Type-Options: nosniff``
    Always. A file is what its Content-Type says, never what a browser
    guesses from its bytes.

``X-Frame-Options: SAMEORIGIN``
    The product's own pages may frame each other (a preview in the admin),
    no other site may. ``SPLENT_FRAME_OPTIONS=DENY`` forbids it entirely,
    an empty value or ``off`` sends nothing.

``Referrer-Policy: strict-origin-when-cross-origin``
    Another site sees which site a visitor came from, not which page.
    ``SPLENT_REFERRER_POLICY`` changes it.

``Permissions-Policy``
    Camera, microphone, geolocation, payment and USB are off, for the
    pages and for anything they embed. Embedded maps (splent_feature_map
    frames Google Maps and OpenStreetMap) therefore lose their "my location"
    button; the map itself still works. ``SPLENT_PERMISSIONS_POLICY``
    replaces the whole value, so a product that needs one of them allows it
    there, for example ``geolocation=(self "https://www.google.com")``.

``Cache-Control: no-store``
    On every response to a signed-in user, so a page with their data is not
    kept by the browser or by anything in between. Assets are left alone,
    and so is a response whose view chose its own caching (``public``,
    ``private`` or a ``max-age``). ``SPLENT_NO_STORE_SIGNED_IN=false`` turns
    it off.

``Strict-Transport-Security``
    Only on a request that arrived over HTTPS, directly or through a proxy
    the app trusts (``SPLENT_TRUSTED_PROXIES``). A browser that sees it
    refuses plain HTTP for the site for ``SPLENT_HSTS_MAX_AGE`` seconds (a
    year by default, ``0`` sends nothing). ``SPLENT_HSTS_INCLUDE_SUBDOMAINS``
    and ``SPLENT_HSTS_PRELOAD`` add the two optional directives. They stay
    off by default because they bind other hosts of the same domain too.

``Content-Security-Policy``
    Opt in. Templates written before this policy existed carry inline
    scripts and styles that a strict policy would block, so nothing is sent
    unless ``SPLENT_CONTENT_SECURITY_POLICY`` holds a policy. With
    ``SPLENT_CSP_REPORT_ONLY=true`` it goes out as
    ``Content-Security-Policy-Report-Only``, which reports what would break
    without breaking it.

    Without a policy written there, a product that approves what its
    features ask for (``[tool.splent.csp]``, or ``SPLENT_CSP=report-only``)
    gets one composed per page from the features the page drew, report-only
    for now. managers/csp.py explains how.

    The policy is sent exactly as written. Each request also has a nonce,
    :func:`csp_nonce`, which templates read as ``csp_nonce()`` and put on the
    tags they own (``<script nonce="{{ csp_nonce() }}">``). Nothing adds it to
    the header yet, so it changes nothing today. A later version will add
    ``'nonce-<value>'`` to the ``script-src`` and ``style-src`` of the policy
    it sends, asking the same function from this hook, and a tag that
    carries the nonce now is allowed then without being touched again.

    Once a directive carries a nonce, browsers ignore ``'unsafe-inline'``
    in it, so every inline script or style without the nonce stops
    running. That version will therefore add the nonce only to a policy
    that asks for it, and never to one that relies on ``'unsafe-inline'``,
    which keeps working as written.

A header that a view or a feature already set is kept as it is, so an
endpoint meant to be embedded elsewhere sets its own X-Frame-Options or
frame-ancestors. ``SPLENT_SECURITY_HEADERS=false`` turns the whole policy
off, for a proxy that already sends all of it.

Every setting is read from the product config first and the environment
second, like ``SPLENT_TRUSTED_PROXIES``: a product can fix a value, and an
operator can set the rest in the deployment's .env.
"""

import logging
import os
import secrets

from flask import current_app, g, has_request_context, request

from splent_framework.managers import csp as csp_policy
from splent_framework.managers.static_cache_manager import is_asset_endpoint

logger = logging.getLogger(__name__)

DEFAULT_FRAME_OPTIONS = "SAMEORIGIN"
DEFAULT_REFERRER_POLICY = "strict-origin-when-cross-origin"
DEFAULT_PERMISSIONS_POLICY = (
    "camera=(), microphone=(), geolocation=(), payment=(), usb=()"
)
DEFAULT_HSTS_MAX_AGE = 31536000

# Cache-Control directives that mean the view decided how its response is
# cached. "no-cache" is not one of them: send_file sets it on every file, and
# it still lets the response be stored.
_EXPLICIT_CACHING = (
    "public",
    "private",
    "max-age",
    "s-maxage",
    "immutable",
    "no-store",
)

_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off"}

# Set once per app, when a proxy said https and the app did not believe it.
_WARNED_KEY = "splent_security_headers_proxy_warned"

# 16 random bytes, 128 bits, the least the CSP specification asks of a nonce.
# token_urlsafe writes them in 22 characters of base64url, which the
# nonce-source grammar accepts.
NONCE_BYTES = 16
_NONCE_ATTR = "_splent_csp_nonce"


def csp_nonce() -> str:
    """The Content-Security-Policy nonce of the request being served.

    Made on the first call and kept in ``flask.g``, so every tag of one
    response carries the same value, and the next request gets a new one.
    The nonce remembers the request it was made for, because ``g`` belongs
    to the app context and a test (or anything else) that keeps one app
    context open serves several requests in the same ``g``.

    Outside a request (an email rendered in an app context) the value is
    stable for that app context. Outside any app context it raises
    RuntimeError, as ``flask.g`` does.
    """
    owner = request._get_current_object() if has_request_context() else None
    kept = g.get(_NONCE_ATTR)
    if kept is not None and kept[0] is owner:
        return kept[1]
    nonce = secrets.token_urlsafe(NONCE_BYTES)
    setattr(g, _NONCE_ATTR, (owner, nonce))
    return nonce


def setting(app, key, default=None):
    """``key`` from the app config, then the environment, then ``default``."""
    value = app.config.get(key)
    if value is None:
        value = os.getenv(key)
    if value is None:
        return default
    return value


def flag(app, key, default: bool) -> bool:
    value = setting(app, key)
    if isinstance(value, bool):
        return value
    text = str(value if value is not None else "").strip().lower()
    if text in _TRUE:
        return True
    if text in _FALSE:
        return False
    return default


def _header_value(app, key, default):
    """A header's value, or None when the setting turns it off."""
    value = setting(app, key, default)
    if value is None or value is False:
        return None
    text = str(value).strip()
    if not text or text.lower() in ("off", "none", "false", "0"):
        return None
    return text


def _hsts_value(app) -> str | None:
    raw = setting(app, "SPLENT_HSTS_MAX_AGE", DEFAULT_HSTS_MAX_AGE)
    try:
        max_age = int(raw)
    except (TypeError, ValueError):
        logger.warning(
            "SPLENT_HSTS_MAX_AGE is %r, which is not a number of seconds. Using %s.",
            raw,
            DEFAULT_HSTS_MAX_AGE,
        )
        max_age = DEFAULT_HSTS_MAX_AGE
    if max_age <= 0:
        return None
    value = f"max-age={max_age}"
    if flag(app, "SPLENT_HSTS_INCLUDE_SUBDOMAINS", False):
        value += "; includeSubDomains"
        if flag(app, "SPLENT_HSTS_PRELOAD", False):
            value += "; preload"
    return value


def is_asset_request() -> bool:
    """Whether the request is for a static file or a feature asset."""
    return is_asset_endpoint(request.endpoint)


def is_signed_in(app) -> bool:
    """Whether the response is for a signed-in user.

    Read from what the request already loaded, never by loading the user
    here: a user already resolved by the view or a template, or the user id
    the session carries. Only the presence of a session cookie makes the
    session worth opening.
    """
    user = g.get("_login_user")
    if user is not None:
        return bool(getattr(user, "is_authenticated", False))
    cookie_name = app.config.get("SESSION_COOKIE_NAME", "session")
    if cookie_name not in request.cookies:
        return False
    try:
        from flask import session

        return bool(session.get("_user_id"))
    except Exception:
        return False


def _has_explicit_caching(response) -> bool:
    header = (response.headers.get("Cache-Control") or "").lower()
    return any(directive in header for directive in _EXPLICIT_CACHING)


class SecurityHeadersManager:
    """Registers the after-request hook that applies the policy above."""

    @staticmethod
    def init_app(app) -> None:
        app.after_request(SecurityHeadersManager.apply)

    @staticmethod
    def apply(response):
        app = current_app
        if not flag(app, "SPLENT_SECURITY_HEADERS", True):
            return response
        headers = response.headers

        headers.setdefault("X-Content-Type-Options", "nosniff")

        frame = _header_value(app, "SPLENT_FRAME_OPTIONS", DEFAULT_FRAME_OPTIONS)
        if frame:
            headers.setdefault("X-Frame-Options", frame.upper())

        referrer = _header_value(app, "SPLENT_REFERRER_POLICY", DEFAULT_REFERRER_POLICY)
        if referrer:
            headers.setdefault("Referrer-Policy", referrer)

        permissions = _header_value(
            app, "SPLENT_PERMISSIONS_POLICY", DEFAULT_PERMISSIONS_POLICY
        )
        if permissions:
            headers.setdefault("Permissions-Policy", permissions)

        csp = _header_value(app, "SPLENT_CONTENT_SECURITY_POLICY", None)
        if csp:
            name = (
                "Content-Security-Policy-Report-Only"
                if flag(app, "SPLENT_CSP_REPORT_ONLY", False)
                else "Content-Security-Policy"
            )
            headers.setdefault(name, csp)
        elif SecurityHeadersManager._composes(app, response):
            from splent_framework.assets.feature_assets import painted_features

            headers[csp_policy.HEADER] = csp_policy.compose(
                csp_nonce(), painted_features(), app
            )

        if request.is_secure:
            hsts = _hsts_value(app)
            if hsts:
                headers.setdefault("Strict-Transport-Security", hsts)
        else:
            SecurityHeadersManager._warn_if_proxy_ignored(app)

        if (
            flag(app, "SPLENT_NO_STORE_SIGNED_IN", True)
            and not is_asset_request()
            and not _has_explicit_caching(response)
            and is_signed_in(app)
        ):
            response.cache_control.no_store = True
            # The same URL answers differently to someone else.
            response.vary.add("Cookie")

        return response

    @staticmethod
    def _composes(app, response) -> bool:
        """Whether RESPONSE gets the policy composed from what it drew
        (managers/csp.py): an HTML page, with no policy of its view's own."""
        if csp_policy.mode(app) == csp_policy.OFF:
            return False
        if response.mimetype != "text/html" or is_asset_request():
            return False
        headers = response.headers
        return not (
            "Content-Security-Policy" in headers
            or "Content-Security-Policy-Report-Only" in headers
        )

    @staticmethod
    def _warn_if_proxy_ignored(app) -> None:
        """Say once when a proxy reports HTTPS and the app does not trust it.

        That is a TLS proxy in front of an app left at
        SPLENT_TRUSTED_PROXIES=0. The app then builds http:// links, never
        sends HSTS, and Secure cookies are the only thing still right.
        """
        if app.extensions.get(_WARNED_KEY):
            return
        proto = request.headers.get("X-Forwarded-Proto", "")
        if proto.split(",")[0].strip().lower() != "https":
            return
        app.extensions[_WARNED_KEY] = True
        logger.warning(
            "A proxy forwarded a request that arrived over HTTPS, but the app "
            "does not trust it, so it builds http:// links and sends no HSTS. "
            "Set SPLENT_TRUSTED_PROXIES to the number of proxies in front of "
            "the app (1 for a single reverse proxy)."
        )
