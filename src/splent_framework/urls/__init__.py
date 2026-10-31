# splent_framework/urls/__init__.py
#
# The site's own address, for every absolute URL a page or a document gives
# out: a citation, a DOI's landing, the signposting of a record, its JSON-LD,
# a QR code, a link in a mail.
#
# A deployment names it: SERVER_NAME (and PREFERRED_URL_SCHEME, https by
# default there), read from the environment, never from the app's config,
# where it would also bind Flask's routing to that host. Then the address is
# that one, whatever the request's Host header says: behind two proxies the
# host the app sees may have lost its port or be an internal name, and a
# Host header is the client's to write. Without it (development), the
# address is the one the request reached, and outside a request
# http://localhost.

import os
from urllib.parse import urlsplit

from flask import current_app, has_app_context, has_request_context, request


def configured_root() -> str | None:
    """The address the deployment names, without a trailing slash, or None."""
    server = os.getenv("SERVER_NAME") or ""
    if has_app_context() and not server:
        server = current_app.config.get("SPLENT_SITE_SERVER_NAME") or ""
    server = server.strip().strip("/")
    if not server:
        return None
    if "://" in server:
        return server
    scheme = (os.getenv("PREFERRED_URL_SCHEME") or "").strip() or "https"
    return f"{scheme}://{server}"


def site_root() -> str:
    """The site's own address, without a trailing slash: the deployment's
    (configured_root), else the request's, else http://localhost."""
    configured = configured_root()
    if configured:
        return configured
    if has_request_context():
        return request.host_url.rstrip("/")
    return "http://localhost"


def absolute_url(path: str) -> str:
    """``path`` (from /) on the site's own address."""
    return f"{site_root()}/{str(path or '').lstrip('/')}"


def external_url_for(endpoint: str, **values) -> str:
    """``url_for(endpoint, **values)`` on the site's own address: the link a
    mail, a feed or a document gives out.

    ``url_for(..., _external=True)`` takes the host from the request's Host
    header, which is the client's to write: a reset link built from it can
    point anywhere. This one takes the deployment's address (configured_root)
    and keeps the path the app builds, its prefix included. Without one, in
    a request, it is the request's, as in development; outside a request it
    raises RuntimeError, as url_for does, since no address is known.
    """
    from flask import url_for

    values.pop("_external", None)
    root = configured_root()
    if has_request_context():
        if root is None:
            return url_for(endpoint, _external=True, **values)
        return _on_root(root, url_for(endpoint, **values))
    if root is None:
        raise RuntimeError(
            "No absolute link can be built outside a request without the "
            "site's address. Set SERVER_NAME."
        )
    with current_app.test_request_context("/", base_url=root):
        return url_for(endpoint, _external=True, **values)


def _on_root(root: str, path: str) -> str:
    """``path``, which the app built with its own prefix, on ``root``, which
    may name the same prefix."""
    parts = urlsplit(root)
    prefix = parts.path.rstrip("/")
    if prefix and (path == prefix or path.startswith(prefix + "/")):
        return f"{parts.scheme}://{parts.netloc}{path}"
    return root.rstrip("/") + path


def has_endpoint(name: str) -> bool:
    """Whether the app serves the endpoint ``name`` (a feature's page that
    may not be in this product), asked instead of importing the feature."""
    return has_app_context() and name in current_app.view_functions


def safe_next_url(candidate) -> str | None:
    """The ``next`` a form may send the reader to, or None when it must not.

    Only a path on this site qualifies. A full URL, a protocol-relative
    "//elsewhere.example", the backslash spelling browsers read the same
    way, or a scheme would make the form an open redirect, so those are
    ignored rather than refused with an error, since the reader did not
    write them.
    """
    if not isinstance(candidate, str):
        return None
    candidate = candidate.strip()
    if not candidate.startswith("/") or candidate[1:2] in ("/", "\\"):
        return None
    if any(ord(char) < 32 for char in candidate):
        return None
    parts = urlsplit(candidate)
    if parts.scheme or parts.netloc:
        return None
    return candidate
