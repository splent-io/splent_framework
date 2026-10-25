"""Long browser caching for asset URLs that name their version.

Every asset URL the app builds carries ``?v=<mtime>``, the modification time
of the file behind it, whether it comes from the asset registry, from
``url_for("static", ...)`` in a product template or from
``url_for("<feature>.assets", ...)`` in a feature template. The URL changes
whenever the file does, so a browser may keep what it fetched under that URL
for as long as it likes. A versioned response is therefore sent with
``Cache-Control: public, max-age=<a year>, immutable`` and a returning
visitor fetches no stylesheet or script at all.

A bundle the SPLENT toolchain built (``assets/dist`` of a feature with a
``assets/meta/manifest.json``) is drawn by ``feature_script`` with ``?v=``
the start of its sha256 instead, which the manifest records and which is
the same on every replica, and that version is cached the same way.

Only a URL whose version matches the file served is cached this way. An
unversioned URL, or one with a stale or made up version, keeps Flask's
default (revalidate every time), so nothing written before this, and no
link to an old file, can be stuck in a cache.

Settings, read from the product config first and the environment second:

``SPLENT_ASSET_MAX_AGE``
    Seconds a versioned asset may be cached. A year by default, ``0`` turns
    the long caching off.

``SPLENT_ASSET_VERSIONING``
    ``false`` stops adding ``?v=`` to the URLs ``url_for`` builds. The asset
    registry still versions what it renders.
"""

import logging
import os

from flask import current_app, request
from werkzeug.security import safe_join

logger = logging.getLogger(__name__)

VERSION_ARG = "v"
DEFAULT_ASSET_MAX_AGE = 31536000


def is_asset_endpoint(endpoint: str | None) -> bool:
    """The app's static route, a blueprint's static route or a feature's
    asset route (BaseBlueprint registers it as ``<feature>.assets``)."""
    if not endpoint:
        return False
    return endpoint == "static" or endpoint.endswith((".static", ".assets"))


def asset_path(endpoint: str, values: dict, app=None) -> str | None:
    """The file an asset URL serves, or None when there is none."""
    app = app or current_app
    values = values or {}
    filename = values.get("filename")
    if not filename or not is_asset_endpoint(endpoint):
        return None
    if endpoint == "static":
        folder = app.static_folder
    else:
        blueprint_name, kind = endpoint.rsplit(".", 1)
        blueprint = app.blueprints.get(blueprint_name)
        if blueprint is None:
            return None
        if kind == "assets":
            resolver = getattr(blueprint, "_resolve_asset_path", None)
            if resolver is None:
                return None
            path, _base = resolver(values.get("subfolder"), filename)
            return path
        folder = blueprint.static_folder
    if not folder:
        return None
    path = safe_join(folder, filename)
    return path if path and os.path.isfile(path) else None


def asset_version(endpoint: str, values: dict, app=None) -> int | None:
    """The version an asset URL carries, its file's modification time."""
    try:
        path = asset_path(endpoint, values, app)
        return int(os.path.getmtime(path)) if path else None
    except Exception:
        # Best effort: an asset whose file cannot be found or read is simply
        # served unversioned, never a broken page.
        return None


def _setting(app, key, default):
    value = app.config.get(key)
    if value is None:
        value = os.getenv(key)
    return default if value is None or value == "" else value


def _max_age(app) -> int:
    raw = _setting(app, "SPLENT_ASSET_MAX_AGE", DEFAULT_ASSET_MAX_AGE)
    try:
        return max(0, int(raw))
    except (TypeError, ValueError):
        logger.warning(
            "SPLENT_ASSET_MAX_AGE is %r, which is not a number of seconds. Using %s.",
            raw,
            DEFAULT_ASSET_MAX_AGE,
        )
        return DEFAULT_ASSET_MAX_AGE


def _versioning_on(app) -> bool:
    raw = _setting(app, "SPLENT_ASSET_VERSIONING", True)
    if isinstance(raw, bool):
        return raw
    return str(raw).strip().lower() not in ("0", "false", "no", "off")


class StaticCacheManager:
    """Versions the asset URLs the app builds and caches the versioned ones."""

    @staticmethod
    def init_app(app) -> None:
        app.url_defaults(StaticCacheManager.add_version)
        app.after_request(StaticCacheManager.cache_versioned)

    @staticmethod
    def add_version(endpoint, values) -> None:
        """Add ``v=<mtime>`` to an asset URL that does not name one."""
        if VERSION_ARG in values or not is_asset_endpoint(endpoint):
            return
        app = current_app
        if not _versioning_on(app):
            return
        version = asset_version(endpoint, values, app)
        if version is not None:
            values[VERSION_ARG] = version

    @staticmethod
    def cache_versioned(response):
        if response.status_code not in (200, 206, 304):
            return response
        if not is_asset_endpoint(request.endpoint):
            return response
        requested = request.args.get(VERSION_ARG)
        if not requested:
            return response
        app = current_app
        max_age = _max_age(app)
        if not max_age:
            return response
        values = request.view_args or {}
        version = asset_version(request.endpoint, values, app)
        if version is None or str(version) != requested:
            # A bundle the SPLENT toolchain built carries the start of its
            # content hash instead, from its feature's manifest.
            from splent_framework.assets.feature_assets import dist_version

            if dist_version(request.endpoint, values, app) != requested:
                return response
        cache = response.cache_control
        cache.no_cache = None
        cache.public = True
        cache.max_age = max_age
        cache.immutable = True
        return response
