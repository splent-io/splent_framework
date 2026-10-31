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
