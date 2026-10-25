# splent_framework/assets/asset_registry.py
#
# SPL asset registry. Features DECLARE their stylesheets/scripts here (from
# init_feature) instead of hand-writing <link>/<script> tags in hooks or
# inlining JS into templates. The public shell renders get_assets("css") in
# <head> and get_assets("js") before </body>, DEDUPLICATED and ORDERED — so the
# cascade is deterministic and asset injection is consistent across features.
# No ad-hoc tags, no inline scripts: a feature ships a file under its blueprint's
# assets/ folder (served by the blueprint asset route) and registers it here.
#
# Cleared per app at feature-load (like the nav registry) so each product only
# emits the assets of ITS installed features. Registration is idempotent.
#
# Each asset names the shell it belongs to. A product renders through two
# shells, the public website and the signed-in application, and a stylesheet
# written for one of them breaks the other: the public reading styles and a
# skin's fonts do not belong over the panel's tables. Every asset registered
# before shells existed was written for the public shell, so that is the
# default, and a shell that asks for its assets without naming itself gets
# exactly what the public shell always got.

#
# An asset is global (every page of its shell, as always) or scoped to its
# blueprint: a library whose stylesheet styles global class names belongs
# only on the pages of the feature that uses it. A bundle the SPLENT
# toolchain built (subfolder="dist") takes its type, its integrity and its
# version from the feature's assets/meta/manifest.json.

#: The shells an asset can be registered for. "both" serves either shell.
ASSET_SHELLS = ("public", "app", "both")
#: The shells that render pages and ask for their assets.
RENDERING_SHELLS = ("public", "app")
#: Where an asset loads: every page of its shell, or its blueprint's pages.
ASSET_SCOPES = ("global", "blueprint")
#: How a script loads.
SCRIPT_TYPES = ("classic", "module")

_assets: list = []


class Asset(str):
    """An asset's URL, as get_assets returns it, which still reads as the
    plain string it always was. ``type`` is "classic" or "module" for a
    script, ``integrity`` its ``sha384-…`` when a production build says it,
    and ``feature`` the blueprint that serves it."""

    type: str | None = None
    integrity: str | None = None
    feature: str | None = None


def register_asset(
    kind: str,
    endpoint: str,
    order: int = 100,
    *,
    shell: str = "public",
    scope: str = "global",
    type: str | None = None,
    integrity: str | None = None,
    **params,
) -> None:
    """Declare a static asset served by a feature blueprint's asset route.

    Args:
        kind: "css" or "js".
        endpoint: the blueprint asset endpoint, e.g. "slider.assets".
        order: load order (lower first) — governs the cascade deterministically.
            Convention: theme base ~0, features ~100, skins ~200 (win last).
        shell: the shell that loads it, "public" (the default), "app" or
            "both". Keyword only, so it can never be read as a url_for
            argument.
        scope: "global" (the default), every page of its shell, or
            "blueprint", only the pages the endpoint's blueprint serves.
        type: "classic" or "module", for a script. Unset, a bundle takes it
            from its feature's manifest, and anything else is classic.
        integrity: the ``sha384-…`` the browser checks the file against.
            Unset, a bundle of a production build takes it from its
            feature's manifest.
        **params: url_for params for the asset route, e.g.
            subfolder="css", filename="slider.css".

    Raises:
        ValueError: when ``shell``, ``scope`` or ``type`` is not one of
        :data:`ASSET_SHELLS`, :data:`ASSET_SCOPES` or :data:`SCRIPT_TYPES`.

    Registering the same asset again keeps the first registration. When the
    second one names the other shell, the asset serves both, so a skin that
    registers one stylesheet for each shell in two calls gets what it meant.
    """
    if shell not in ASSET_SHELLS:
        # Before 1.20 an unknown keyword went to url_for, so shell="app"
        # rendered a panel stylesheet on the public site with ?shell=app in
        # its URL. A typo here must stop the boot instead.
        raise ValueError(
            f"register_asset({kind!r}, {endpoint!r}): shell must be 'public', "
            f"'app' or 'both', not {shell!r}"
        )
    if scope not in ASSET_SCOPES:
        raise ValueError(
            f"register_asset({kind!r}, {endpoint!r}): scope must be 'global' or "
            f"'blueprint', not {scope!r}"
        )
    if type is not None and type not in SCRIPT_TYPES:
        raise ValueError(
            f"register_asset({kind!r}, {endpoint!r}): type must be 'classic' or "
            f"'module', not {type!r}"
        )
    key = (kind, endpoint, tuple(sorted(params.items())))
    for a in _assets:
        if a["key"] == key:
            if a["shell"] != shell:
                a["shell"] = "both"
            return
    _assets.append(
        {
            "key": key,
            "kind": kind,
            "endpoint": endpoint,
            "params": params,
            "order": order,
            "shell": shell,
            "scope": scope,
            "type": type,
            "integrity": integrity,
        }
    )


def get_assets(kind: str, *, shell: str = "public") -> list:
    """Resolved asset URLs of a kind, ordered by (order, endpoint) and deduped.

    ``shell`` is the shell rendering the page, "public" (the default) or
    "app". It gets the assets registered for it and those registered for
    "both". Without it the answer is the public shell's, which is every
    asset registered without a shell, as before shells existed.

    url_for is resolved at call time, so invoke this from the template (request
    context). Assets whose route can't be resolved are skipped, not raised.

    Raises:
        ValueError: when ``shell`` is not one of :data:`RENDERING_SHELLS`.
    """
    from flask import has_request_context, request, url_for

    from splent_framework.assets import feature_assets

    if shell not in RENDERING_SHELLS:
        raise ValueError(
            f"get_assets({kind!r}): shell must be 'public' or 'app', the shell "
            f"rendering the page, not {shell!r}"
        )
    blueprint = request.blueprint if has_request_context() else None
    seen = set()
    out = []
    for a in sorted(_assets, key=lambda x: (x["order"], x["endpoint"])):
        if a["kind"] != kind:
            continue
        if a.get("shell", "public") not in (shell, "both"):
            continue
        feature = a["endpoint"].rsplit(".", 1)[0]
        if a.get("scope") == "blueprint" and feature != blueprint:
            continue
        manifest = filename = None
        params = dict(a["params"])
        if params.get("subfolder") == "dist" and "v" not in params:
            # A bundle's version is its content hash, as feature_script's.
            manifest = feature_assets.manifest_of(feature)
            filename = params.get("filename") or ""
            version = feature_assets.content_version(manifest, filename)
            if version:
                params["v"] = version
        try:
            href = url_for(a["endpoint"], **params)
        except Exception:
            continue
        # Cache-bust by the asset file's modification time: the asset route
        # serves without a version in the path, so a browser would keep an old
        # CSS/JS after a feature changes it. Appending ?v=<mtime> makes the URL
        # change with the file, so an edited stylesheet is refetched on the
        # next load instead of a stale one lingering.
        # The app factory's StaticCacheManager already adds it from url_for;
        # this covers an app built without it.
        version = _asset_version(a["endpoint"], a["params"])
        if version is not None and not _has_version(href):
            separator = "&" if "?" in href else "?"
            href = f"{href}{separator}v={version}"
        if href not in seen:
            seen.add(href)
            asset = Asset(href)
            asset.feature = feature
            asset.integrity = a.get("integrity") or feature_assets.integrity(
                manifest, filename or ""
            )
            if kind == "js":
                asset.type = (
                    a.get("type")
                    or feature_assets.entry_type(manifest, filename or "")
                    or "classic"
                )
            feature_assets.mark_painted(feature)
            out.append(asset)
    return out


def render_assets(kind: str, *, shell: str = "public"):
    """The tags of get_assets(KIND, shell=SHELL), with what each needs: a
    stylesheet's ``<link>``; a script's ``<script>``, deferred, or of type
    module; the integrity of a production bundle; the request's CSP nonce.
    A shell writes ``{{ render_assets('js', shell='app') }}`` instead of
    looping over get_assets."""
    from markupsafe import Markup, escape

    from splent_framework.managers.security_headers_manager import csp_nonce

    nonce = escape(csp_nonce())
    tags = []
    for asset in get_assets(kind, shell=shell):
        checked = f' integrity="{escape(asset.integrity)}"' if asset.integrity else ""
        if kind == "css":
            tags.append(
                f'<link rel="stylesheet" href="{escape(asset)}"{checked} nonce="{nonce}">'
            )
        elif asset.type == "module":
            tags.append(
                f'<script type="module" src="{escape(asset)}"{checked} '
                f'nonce="{nonce}"></script>'
            )
        else:
            tags.append(
                f'<script src="{escape(asset)}" defer{checked} nonce="{nonce}"></script>'
            )
    return Markup("\n".join(tags))


def _asset_version(endpoint, params):
    """Modification time of the asset file behind a route, or None. Resolved
    through the blueprint that owns the route, the same way the asset route
    itself finds the file."""
    from splent_framework.managers.static_cache_manager import asset_version

    return asset_version(endpoint, params)


def _has_version(href: str) -> bool:
    from urllib.parse import parse_qs, urlsplit

    return "v" in parse_qs(urlsplit(href).query)


def clear_assets() -> None:
    """Drop all registered assets. Called per app before feature load."""
    _assets.clear()
