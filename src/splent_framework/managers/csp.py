"""The Content-Security-Policy of a response, composed from what it draws.

One policy for the whole app either forbids what a single page needs (the
WebAssembly of an in-browser runtime, the host a model is downloaded from)
or allows it on every page. So the policy is composed per response: a base,
the same for every page, plus what each feature drawn in that response asks
for, and only what the product approved.

The base::

    default-src 'self'; script-src 'self' 'nonce-<n>';
    style-src 'self' 'nonce-<n>'; style-src-attr 'unsafe-inline';
    img-src 'self' data: blob:; font-src 'self'; connect-src 'self';
    worker-src 'self'; object-src 'none'; base-uri 'self';
    form-action 'self'; frame-ancestors 'self'

``<n>`` is the request's nonce (``csp_nonce()``), which ``feature_script``,
``feature_style`` and any tag a template owns carry. ``style-src-attr
'unsafe-inline'`` stays while templates still write ``style=`` attributes.

A feature asks in ``splent.csp`` of its ``frontend/package.json``, which its
build carries into ``assets/meta/manifest.json``::

    "csp": {"script-src": ["'wasm-unsafe-eval'"],
            "connect-src": ["https://models.example.org"]}

and the product approves, in its pyproject.toml, one line per directive::

    [tool.splent.csp]
    sandbox = ["script-src 'wasm-unsafe-eval'",
               "connect-src https://models.example.org"]

A source a feature asks for and the product does not approve is not added,
and neither is one the product approves and the feature does not ask for.
Some never are, whoever asks: ``'unsafe-inline'``, ``'unsafe-eval'``,
``'unsafe-hashes'``, ``*``, any ``http:`` source, and ``data:`` or ``blob:``
in ``script-src``. product:validate says which requests are not approved
and which are forbidden.

The features drawn in a response are the view's own and those noted by
``feature_script``, ``feature_style``, the asset registry and the template
hooks (assets/feature_assets.py): a hook draws one feature's markup in
another's page, and its sources go with it.

Every HTML page gets it. A product with a ``[tool.splent.csp]`` table, an
empty one included, has reviewed what its features ask for, and the policy
is enforced (``Content-Security-Policy``): a script the page did not draw
with its nonce does not run, whatever got into the page. A product without
the table gets it as ``Content-Security-Policy-Report-Only``, which reports
in the browser's console what would break without breaking anything, until
it adds the table. product:create writes one, so a new product enforces it
from the start.

``SPLENT_CSP`` overrides that: ``enforce``, ``report-only`` or ``off``. A
policy written in ``SPLENT_CONTENT_SECURITY_POLICY`` is sent instead, as
written, and so is one a view set itself.
"""

import logging

from flask import current_app

logger = logging.getLogger(__name__)

#: Where the product's [tool.splent.csp] lands, by feature blueprint name.
APPROVED_CONFIG = "SPLENT_CSP_APPROVED"
#: "enforce", "report-only" or "off"; unset, enforce when the product has
#: its [tool.splent.csp] table and report-only when it has none.
MODE_SETTING = "SPLENT_CSP"
ENFORCE = "enforce"
REPORT_ONLY = "report-only"
OFF = "off"
HEADER = "Content-Security-Policy-Report-Only"
#: The header each mode sends the policy in.
HEADERS = {ENFORCE: "Content-Security-Policy", REPORT_ONLY: HEADER}

NONCE = "'nonce-{nonce}'"
BASE = (
    ("default-src", ("'self'",)),
    ("script-src", ("'self'", NONCE)),
    ("style-src", ("'self'", NONCE)),
    ("style-src-attr", ("'unsafe-inline'",)),
    ("img-src", ("'self'", "data:", "blob:")),
    ("font-src", ("'self'",)),
    ("connect-src", ("'self'",)),
    ("worker-src", ("'self'",)),
    ("object-src", ("'none'",)),
    ("base-uri", ("'self'",)),
    ("form-action", ("'self'",)),
    ("frame-ancestors", ("'self'",)),
)

#: The directives a feature may add sources to: where a page loads things
#: from, never where it may be framed or post its forms.
EXTENSIBLE = frozenset(
    {
        "script-src",
        "style-src",
        "img-src",
        "font-src",
        "connect-src",
        "worker-src",
        "frame-src",
        "media-src",
        "manifest-src",
    }
)
_NEVER = frozenset({"'unsafe-inline'", "'unsafe-eval'", "'unsafe-hashes'", "*"})
_NEVER_IN_SCRIPTS = frozenset({"data:", "blob:"})


def forbidden(directive: str, source: str) -> str | None:
    """Why SOURCE may never be added to DIRECTIVE, or None when it may."""
    lowered = source.lower()
    if directive not in EXTENSIBLE:
        return f"{directive} is not a directive a feature adds to"
    if lowered in _NEVER:
        return f"{source} undoes what the policy is for"
    if lowered == "http:" or lowered.startswith("http://"):
        return f"{source} is plain HTTP"
    if directive == "script-src" and lowered in _NEVER_IN_SCRIPTS:
        return f"{source} in script-src runs code no file holds"
    return None


def parse_approvals(raw) -> dict[str, dict[str, list[str]]]:
    """``[tool.splent.csp]`` as ``{feature: {directive: [sources]}}``.

    Raises ValueError for what is not a table of lists of
    ``"<directive> <source> ..."`` strings, or names a source that is never
    added.
    """
    if not isinstance(raw, dict):
        raise ValueError('it must be a table: <feature> = ["<directive> <source> ..."]')
    approvals: dict[str, dict[str, list[str]]] = {}
    for feature, lines in raw.items():
        if not isinstance(lines, list) or not all(isinstance(x, str) for x in lines):
            raise ValueError(
                f"{feature} must be a list of strings, each a directive and its "
                'sources: "connect-src https://example.org"'
            )
        directives: dict[str, list[str]] = {}
        for line in lines:
            directive, *sources = line.split()
            if not sources:
                raise ValueError(f'{feature}: "{line}" names a directive and no source')
            for source in sources:
                why = forbidden(directive.lower(), source)
                if why:
                    raise ValueError(f'{feature}: "{line}": {why}')
                kept = directives.setdefault(directive.lower(), [])
                if source not in kept:
                    kept.append(source)
        approvals[feature.removeprefix("splent_feature_")] = directives
    return approvals


def requested(manifest: dict | None) -> dict[str, list[str]]:
    """What a feature's build says it asks for, ``{directive: [sources]}``."""
    raw = (manifest or {}).get("csp") or {}
    if not isinstance(raw, dict):
        return {}
    asked = {}
    for directive, sources in raw.items():
        if isinstance(sources, str):
            sources = sources.split()
        if isinstance(sources, list):
            asked[str(directive).lower()] = [str(s) for s in sources]
    return asked


def granted(asked: dict, approved: dict) -> dict[str, list[str]]:
    """The sources both asked for and approved, never a forbidden one."""
    found = {}
    for directive, sources in asked.items():
        allowed = approved.get(directive) or []
        kept = [
            source
            for source in sources
            if source in allowed and forbidden(directive, source) is None
        ]
        if kept:
            found[directive] = kept
    return found


def mode(app) -> str:
    """ENFORCE, REPORT_ONLY or OFF, for this app."""
    from splent_framework.managers.security_headers_manager import setting

    value = setting(app, MODE_SETTING)
    text = str(value).strip().lower() if value is not None else ""
    if text in ("", "auto"):
        reviewed = app.config.get(APPROVED_CONFIG) is not None
        return ENFORCE if reviewed else REPORT_ONLY
    if text in (OFF, "false", "0", "no", "none"):
        return OFF
    if text in (ENFORCE, "on", "true", "1", "yes"):
        return ENFORCE
    if text != REPORT_ONLY:
        logger.warning(
            "%s is %r, which is none of enforce, report-only or off; the "
            "policy is sent report-only.",
            MODE_SETTING,
            value,
        )
    return REPORT_ONLY


def compose(nonce: str, features, app=None) -> str:
    """The policy of a response that drew FEATURES (blueprint names)."""
    from splent_framework.assets.feature_assets import manifest_of

    app = app or current_app
    approvals = app.config.get(APPROVED_CONFIG) or {}
    directives = {name: list(sources) for name, sources in BASE}
    for feature in features:
        approved = approvals.get(feature)
        if not approved:
            continue
        for directive, sources in granted(
            requested(manifest_of(feature, app)), approved
        ).items():
            # A directive the base leaves out falls back to default-src, so
            # it starts from there: frame-src https://x alone would also
            # refuse the product's own frames.
            kept = directives.setdefault(directive, list(directives["default-src"]))
            if kept == ["'none'"]:
                kept.clear()
            for source in sources:
                if source not in kept:
                    kept.append(source)
    nonced = f"'nonce-{nonce}'"
    return "; ".join(
        f"{name} {' '.join(nonced if source == NONCE else source for source in sources)}"
        for name, sources in directives.items()
    )
