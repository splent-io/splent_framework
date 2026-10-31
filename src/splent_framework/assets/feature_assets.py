# splent_framework/assets/feature_assets.py
"""A feature's bundles, drawn from the manifest its build wrote (SD-01).

A feature with ``frontend/`` builds in the SPLENT toolchain, which writes
``assets/meta/manifest.json`` beside the bundles in ``assets/dist``: each
entry with its files and its type (a classic script or a module), each file
with its sha256 and, in a production build, its sha384. A template draws an
entry with ``feature_script`` and ``feature_style`` instead of writing the
tags itself, and gets:

* the URL with ``?v=`` the file's content hash, the same on every replica
  and every install of one wheel, so the asset route caches it for good;
* ``integrity`` (SRI) when the build is a production one, so the browser
  runs exactly the bytes the release built;
* the request's CSP nonce, and ``defer`` (a module is deferred already), so
  scripts run in the order of the document once it is parsed;
* the bundles of the features it consumes an API from (``splent.consumes``)
  first, once per response, so a provider runs before its consumers;
* ``window.SPLENT.ready(feature)``, a promise that settles once every
  bundle of that feature drawn on the page has run, for code that cannot
  wait in document order (``SPLENT.ready("uploads").then(...)``).

A feature without a manifest (a legacy build, or one never built) gets the
tag it had before: ``<feature>/dist/<entry>.bundle.js`` with ``?v=`` its
modification time and no integrity.

Every feature drawn in a response is noted, by these helpers, the asset
registry and the template hooks, and the view's own: that list is what the
response's Content-Security-Policy is composed from (managers/csp.py).
"""

import json
import logging
import os

from flask import current_app, g, has_request_context, request, url_for
from markupsafe import Markup, escape

logger = logging.getLogger(__name__)

FEATURE_PREFIX = "splent_feature_"
MANIFEST = ("meta", "manifest.json")
#: How much of a file's sha256 its URL carries as ``?v=``.
VERSION_LENGTH = 16

_PAINTED = "_splent_painted_features"
_EMITTED = "_splent_emitted_entries"
_RUNTIME = "_splent_runtime_emitted"

# {path: (mtime, manifest)}: a manifest is read again only when its file
# changes, which a watch build does on every emit.
_cache: dict = {}

# window.SPLENT.ready: the promise of a feature settles once every script
# tagged data-splent-feature="<it>" has loaded. A script's load event does
# not bubble, so it is caught on the way down, in the capture phase.
RUNTIME = (
    "(function(){var S=window.SPLENT=window.SPLENT||{};if(S.ready)return;"
    "var w={};function slot(n){if(!w[n]){var r,p=new Promise(function(x){r=x;});"
    "w[n]={p:p,r:r};}return w[n];}"
    "S.ready=function(n){return slot(n).p;};"
    'document.addEventListener("load",function(e){var t=e.target;'
    'if(!t||t.tagName!=="SCRIPT")return;var n=t.getAttribute("data-splent-feature");'
    'if(!n)return;t.setAttribute("data-splent-loaded","");'
    'var all=document.querySelectorAll("script[data-splent-feature]:not([data-splent-loaded])");'
    'for(var i=0;i<all.length;i++){if(all[i].getAttribute("data-splent-feature")===n)return;}'
    "slot(n).r();},true);})();"
)


def short_name(feature: str) -> str:
    """``splent_feature_uploads`` or ``uploads``: the name of its blueprint."""
    return feature.removeprefix(FEATURE_PREFIX)


# ── Manifests ──────────────────────────────────────────────────────────


def manifest_path(feature: str, app=None) -> str | None:
    """Where the manifest of FEATURE is, through its blueprint, or None."""
    app = app or current_app
    blueprint = app.blueprints.get(short_name(feature))
    resolver = getattr(blueprint, "_resolve_asset_path", None)
    if resolver is None:
        return None
    path, _base = resolver(*MANIFEST)
    return path


def manifest_of(feature: str, app=None) -> dict | None:
    """The manifest FEATURE's build wrote, or None for a legacy feature."""
    path = manifest_path(feature, app)
    if not path:
        return None
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        return None
    kept = _cache.get(path)
    if kept and kept[0] == mtime:
        return kept[1]
    try:
        with open(path, encoding="utf-8") as handle:
            manifest = json.load(handle)
    except (OSError, ValueError) as e:
        logger.warning("%s cannot be read, so it is ignored: %s", path, e)
        manifest = None
    if not isinstance(manifest, dict):
        manifest = None
    _cache[path] = (mtime, manifest)
    return manifest


def content_version(manifest: dict | None, filename: str) -> str | None:
    """The ``?v=`` of FILENAME in assets/dist: the start of its sha256."""
    entry = ((manifest or {}).get("files") or {}).get(filename) or {}
    sha256 = entry.get("sha256")
    return sha256[:VERSION_LENGTH] if isinstance(sha256, str) else None


def integrity(manifest: dict | None, filename: str) -> str | None:
    """``sha384-<digest>`` of FILENAME, only from a production build."""
    if not manifest or manifest.get("mode") != "production":
        return None
    entry = (manifest.get("files") or {}).get(filename) or {}
    digest = entry.get("sha384")
    return f"sha384-{digest}" if isinstance(digest, str) and digest else None


def entry_type(manifest: dict | None, filename: str) -> str | None:
    """``classic`` or ``module``: the type of the entry FILENAME belongs to."""
    for entry in ((manifest or {}).get("entries") or {}).values():
        if filename in (entry.get("js") or []):
            return entry.get("type") or "classic"
    return None


def dist_version(endpoint: str, values: dict, app=None) -> str | None:
    """The content version of the assets/dist file a ``<feature>.assets``
    URL names, which the static cache accepts as well as the mtime."""
    if not endpoint or not endpoint.endswith(".assets"):
        return None
    if (values or {}).get("subfolder") != "dist":
        return None
    manifest = manifest_of(endpoint.rsplit(".", 1)[0], app)
    return content_version(manifest, (values or {}).get("filename") or "")


# ── What a response draws ──────────────────────────────────────────────


def _owned(attr: str, factory):
    """A per-request value of ``g``, which remembers the request it was made
    for: a test that keeps one app context serves several requests in it."""
    owner = request._get_current_object() if has_request_context() else None
    kept = g.get(attr)
    if kept is not None and kept[0] is owner:
        return kept[1]
    value = factory()
    setattr(g, attr, (owner, value))
    return value


def mark_painted(feature: str | None) -> None:
    """Note that FEATURE drew something in the response being rendered."""
    if not feature or not has_request_context():
        return
    painted = _owned(_PAINTED, list)
    name = short_name(feature)
    if name not in painted:
        painted.append(name)


def painted_features() -> list[str]:
    """The features drawn in this response, by blueprint name: the ones
    noted, and the one whose view serves it."""
    if not has_request_context():
        return []
    painted = list(_owned(_PAINTED, list))
    if request.blueprint and request.blueprint not in painted:
        painted.insert(0, request.blueprint)
    return painted


def _entry_name(feature: str, manifest: dict, entry: str | None) -> str:
    entries = manifest.get("entries") or {}
    if entry is not None:
        if entry not in entries:
            raise ValueError(
                f"{short_name(feature)} has no entry {entry!r}: its build has "
                f"{', '.join(sorted(entries)) or 'none'}."
            )
        return entry
    if short_name(feature) in entries:
        return short_name(feature)
    if len(entries) == 1:
        return next(iter(entries))
    raise ValueError(
        f"{short_name(feature)} builds {', '.join(sorted(entries)) or 'no entry'}: "
        "name the one to draw, feature_script(feature, entry)."
    )


def _attributes(**attrs) -> str:
    parts = []
    for name, value in attrs.items():
        name = name.rstrip("_").replace("_", "-")
        if value is True:
            parts.append(f" {name}")
        elif value:
            parts.append(f' {name}="{escape(value)}"')
    return "".join(parts)


def _url(feature: str, filename: str, version: str | None) -> str:
    values = {"subfolder": "dist", "filename": filename}
    if version:
        values["v"] = version
    return url_for(f"{short_name(feature)}.assets", **values)


def _nonce() -> str:
    from splent_framework.managers.security_headers_manager import csp_nonce

    return csp_nonce()


def _runtime_tag() -> str:
    """The SPLENT.ready runtime, once per response, before the first script."""
    drawn = _owned(_RUNTIME, lambda: [False])
    if drawn[0]:
        return ""
    drawn[0] = True
    return f'<script nonce="{escape(_nonce())}">{RUNTIME}</script>\n'


def _script_tags(feature: str, entry: str | None, defer: bool, seen: set) -> list:
    name = short_name(feature)
    if name not in current_app.blueprints:
        # A feature the product does not have draws nothing: a template may
        # name an optional one.
        return []
    manifest = manifest_of(name)
    if manifest is None:
        key = (name, entry or name)
        emitted = _owned(_EMITTED, set)
        if key in emitted:
            return []
        emitted.add(key)
        mark_painted(name)
        src = url_for(
            f"{name}.assets", subfolder="dist", filename=f"{entry or name}.bundle.js"
        )
        return [
            f"<script{_attributes(src=src, defer=defer, nonce=_nonce())}"
            f' data-splent-feature="{escape(name)}"></script>'
        ]
    entry = _entry_name(name, manifest, entry)
    key = (name, entry)
    emitted = _owned(_EMITTED, set)
    if key in emitted or key in seen:
        return []
    seen.add(key)
    tags = []
    # The providers of what this entry consumes run first.
    for wanted in (manifest.get("consumes") or {}).values():
        provider = (wanted or {}).get("feature") if isinstance(wanted, dict) else None
        if provider and short_name(provider) != name:
            tags += _script_tags(provider, None, defer, seen)
    emitted.add(key)
    mark_painted(name)
    described = (manifest.get("entries") or {}).get(entry) or {}
    module = described.get("type") == "module"
    for filename in described.get("js") or []:
        attrs = {
            "type": "module" if module else None,
            "src": _url(name, filename, content_version(manifest, filename)),
            "defer": defer and not module,
            "integrity": integrity(manifest, filename),
            "nonce": _nonce(),
        }
        tags.append(
            f"<script{_attributes(**attrs)}"
            f' data-splent-feature="{escape(name)}"></script>'
        )
    return tags


def feature_script(feature: str, entry: str | None = None, *, defer: bool = True):
    """The ``<script>`` tags of FEATURE's ENTRY, providers first.

    ENTRY defaults to the one named after the feature, or the only one. A
    classic entry is ``defer``; ``defer=False`` keeps a blocking script for
    a page whose inline code still calls the bundle while the page parses.
    Drawing an entry already drawn in this response draws nothing, and so
    does a feature the product does not have.
    """
    tags = _script_tags(feature, entry, defer, set())
    if not tags:
        return Markup("")
    # Every attribute of the tags went through _attributes or escape().
    return Markup(_runtime_tag() + "\n".join(tags))  # splent: allow markup-from-string


def feature_style(feature: str, entry: str | None = None):
    """The ``<link rel="stylesheet">`` of FEATURE's ENTRY, from its build.

    A legacy feature, or an entry whose build wrote no stylesheet, draws
    nothing: their stylesheets live in assets/css, as before.
    """
    name = short_name(feature)
    if name not in current_app.blueprints:
        return Markup("")
    manifest = manifest_of(name)
    if manifest is None:
        return Markup("")
    entry = _entry_name(name, manifest, entry)
    mark_painted(name)
    links = []
    for filename in ((manifest.get("entries") or {}).get(entry) or {}).get("css") or []:
        attrs = {
            "rel": "stylesheet",
            "href": _url(name, filename, content_version(manifest, filename)),
            "integrity": integrity(manifest, filename),
            "nonce": _nonce(),
        }
        links.append(f"<link{_attributes(**attrs)}>")
    return Markup("\n".join(links))
