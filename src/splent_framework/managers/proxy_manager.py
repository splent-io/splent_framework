"""Tell the application how many reverse proxies it sits behind.

``request.remote_addr`` is the address of whoever opened the TCP connection.
Behind a reverse proxy that is the proxy, for every caller in the world, so
anything keyed on it collapses into a single bucket: a per caller rate limit
becomes a global one that any stranger can hold against everybody else. Exposed
directly, the peer address is correct and ``X-Forwarded-For`` is a header the
caller writes themselves, so trusting it there hands the attacker an infinite
supply of identities.

Both mistakes are the same mistake, which is why this is one switch and not
two. ``SPLENT_TRUSTED_PROXIES`` is the NUMBER of proxies in front of this app:

    0   (default) nothing is in front. remote_addr is the peer and no
        forwarding header is believed. Correct for `splent product:up` and for
        any container published straight onto a port.

    1   one reverse proxy (nginx, Traefik, Caddy, a single load balancer).
        remote_addr becomes the last address the proxy appended, which is the
        real client.

    2+  that many hops, for a CDN in front of a load balancer.

It is a count rather than a boolean because ProxyFix reads the Nth entry from
the right of ``X-Forwarded-For``. Setting it higher than the real number of
proxies lets a caller inject entries that get read as the client address, so
the value has to match the deployment rather than be turned "on".

Only the headers a proxy overwrites can be believed. The usual nginx setup
rewrites ``X-Forwarded-For``, ``X-Forwarded-Proto`` and ``X-Forwarded-Host``
and passes ``X-Forwarded-Prefix`` and ``X-Forwarded-Port`` through untouched,
so whatever the caller wrote there reaches the app as if the proxy had said
it, and every external URL (a password reset link, a redirect) is built from
it. Those two are therefore not trusted unless the deployment says its proxy
sets them, through ``SPLENT_TRUSTED_PROXY_HEADERS``:

    SPLENT_TRUSTED_PROXY_HEADERS=prefix        an app mounted under a path
    SPLENT_TRUSTED_PROXY_HEADERS=prefix,port   and on a non standard port
"""

import logging
import os

logger = logging.getLogger(__name__)

CONFIG_KEY = "SPLENT_TRUSTED_PROXIES"
HEADERS_KEY = "SPLENT_TRUSTED_PROXY_HEADERS"
# The forwarding headers a proxy does not always overwrite, by the name used
# in SPLENT_TRUSTED_PROXY_HEADERS.
OPTIONAL_HEADERS = ("prefix", "port")


class ProxyManager:
    """Install Werkzeug's ProxyFix when the deployment says to."""

    @staticmethod
    def init_app(app) -> None:
        hops = ProxyManager._hops(app)
        if hops <= 0:
            return
        from werkzeug.middleware.proxy_fix import ProxyFix

        extra = ProxyManager._extra_headers(app)
        app.wsgi_app = ProxyFix(
            app.wsgi_app,
            x_for=hops,
            x_proto=hops,
            x_host=hops,
            x_port=hops if "port" in extra else 0,
            x_prefix=hops if "prefix" in extra else 0,
        )
        logger.info("Trusting %s reverse prox(y/ies) in front of this app.", hops)

    @staticmethod
    def _extra_headers(app) -> set[str]:
        # Same precedence as the count: the product config, then the
        # environment. A list or a comma separated string, with or without
        # the X-Forwarded- in front of each name.
        raw = app.config.get(HEADERS_KEY)
        if raw is None:
            raw = os.getenv(HEADERS_KEY, "")
        names = raw.split(",") if isinstance(raw, str) else list(raw or [])
        extra = set()
        for name in names:
            key = str(name).strip().lower().removeprefix("x-forwarded-")
            if not key:
                continue
            if key in OPTIONAL_HEADERS:
                extra.add(key)
            else:
                logger.warning(
                    "%s names %r, which is not one of %s. Ignoring it.",
                    HEADERS_KEY,
                    name,
                    ", ".join(OPTIONAL_HEADERS),
                )
        return extra

    @staticmethod
    def _hops(app) -> int:
        # A product may pin it in its config.py; otherwise it is a deployment
        # detail and belongs in the environment beside the proxy that created
        # it. Config wins so a product can refuse to believe the environment.
        raw = app.config.get(CONFIG_KEY)
        if raw is None:
            raw = os.getenv(CONFIG_KEY, "0")
        if raw == "":
            return 0
        try:
            hops = int(raw)
        except (TypeError, ValueError):
            logger.warning(
                "%s is %r, which is not a number of proxies. Reading it as 0, "
                "so client addresses are taken from the connection itself.",
                CONFIG_KEY,
                raw,
            )
            return 0
        return max(0, hops)
