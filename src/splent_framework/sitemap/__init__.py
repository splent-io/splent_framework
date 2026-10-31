"""The site's sitemap, which every feature with public pages adds to.

courses served /sitemap.xml for the whole site with its own pages alone,
citation drew another of the datasets, and the theme's robots.txt named
courses' by its endpoint. A feature says what it has to show::

    def init_feature(app):
        register_sitemap(app, "courses", public_entries)

    def public_entries():
        yield external_url_for("courses.index"), None
        for page in visible_pages():
            yield external_url_for("courses.page", slug=page.slug), page.updated_at

and the framework answers /sitemap.xml (the sitemaps.org protocol) with the
entries of every feature, and /sitemap/<name>.xml with one feature's.
``has_sitemap()`` says whether there is anything to point robots.txt at.

An entry is ``(loc, lastmod)``: the absolute address (external_url_for, the
site's own address whatever Host the request came with), and when it last
changed (a date, a datetime, read as UTC when it has no zone, or None).
Entries are the anonymous visitor's view whoever asks: a sitemap is cached
by crawlers for days and must never name an address that answers 404. A
provider that fails is left out, with the error in the log, rather than
taking the sitemap with it.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from datetime import date, datetime, timezone
from xml.sax.saxutils import escape

from flask import Blueprint, Response, abort, current_app

logger = logging.getLogger(__name__)

EXTENSION = "splent_sitemaps"
BLUEPRINT = "splent_sitemap"
#: The most addresses one sitemap may hold (sitemaps.org).
MOST_URLS = 50_000

Entries = Callable[[], Iterable[tuple]]


def register_sitemap(app, name: str, entries: Entries) -> None:
    """Add ``entries`` (a function yielding (loc, lastmod)) as ``name``."""
    app.extensions.setdefault(EXTENSION, {})[name] = entries


def has_sitemap(app=None) -> bool:
    app = app or current_app
    return bool(app.extensions.get(EXTENSION))


def _lastmod(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def render_sitemap(names: list[str] | None = None) -> Response:
    """The urlset of the providers ``names`` (all by default)."""
    providers = current_app.extensions.get(EXTENSION, {})
    chosen = names if names is not None else list(providers)
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">',
    ]
    count = 0
    full = False
    for name in chosen:
        entries = providers.get(name)
        if entries is None or full:
            continue
        try:
            for loc, lastmod in entries():
                if count >= MOST_URLS:
                    full = True
                    break
                lines.append(f"  <url><loc>{escape(loc)}</loc>")
                stamp = _lastmod(lastmod)
                if stamp:
                    lines.append(f"    <lastmod>{escape(stamp)}</lastmod>")
                lines.append("  </url>")
                count += 1
        except Exception:  # noqa: BLE001 - one provider never takes the rest
            logger.exception("The sitemap entries of %s could not be read", name)
    if full:
        logger.warning(
            "The sitemap holds %s addresses, the most one may; the rest are left out.",
            MOST_URLS,
        )
    lines.append("</urlset>")
    return Response("\n".join(lines) + "\n", mimetype="application/xml")


def _whole():
    if not has_sitemap():
        abort(404)
    return render_sitemap()


def _one(name: str):
    if name not in current_app.extensions.get(EXTENSION, {}):
        abort(404)
    return render_sitemap([name])


def init_app(app) -> None:
    """Serve /sitemap.xml and /sitemap/<name>.xml. A feature that still
    serves /sitemap.xml itself (a courses of before) was registered first,
    and keeps answering it."""
    if BLUEPRINT in app.blueprints:
        return
    blueprint = Blueprint(BLUEPRINT, __name__)
    blueprint.add_url_rule("/sitemap.xml", endpoint="sitemap", view_func=_whole)
    blueprint.add_url_rule("/sitemap/<name>.xml", endpoint="part", view_func=_one)
    app.register_blueprint(blueprint)
