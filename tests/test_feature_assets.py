"""A feature's bundles drawn from the manifest its build wrote (SD-01).

Covers:
- feature_script: the URL with the content hash, integrity only from a
  production build, the nonce, defer or type module, providers first and
  once per response, the SPLENT.ready runtime once
- feature_style: the entry's stylesheet
- a legacy feature without a manifest keeps the tag it had
- the asset registry: scope, and the type, integrity and version of a bundle
- the static cache keeps a bundle under its content version
"""

import base64
import hashlib
import json
from unittest.mock import MagicMock, patch

import pytest
from flask import Flask, render_template_string

from splent_framework.assets import feature_assets
from splent_framework.assets.asset_registry import (
    clear_assets,
    get_assets,
    register_asset,
    render_assets,
)
from splent_framework.blueprints.base_blueprint import BaseBlueprint
from splent_framework.managers.jinja_manager import JinjaManager
from splent_framework.managers.static_cache_manager import StaticCacheManager


@pytest.fixture(autouse=True)
def _clean():
    clear_assets()
    feature_assets._cache.clear()
    yield
    clear_assets()


def _sha(algorithm, data: bytes) -> str:
    return hashlib.new(algorithm, data).hexdigest()


def _feature(tmp_path, name, *, entries=None, mode="production", consumes=None):
    """A BaseBlueprint whose assets/dist holds a bundle per entry, and the
    manifest a build would write for them. ENTRIES None: no manifest."""
    root = tmp_path / name
    dist = root / "assets" / "dist"
    dist.mkdir(parents=True)
    files = {}
    described = {}
    for entry, (kind, css) in (entries or {}).items():
        bundle = dist / f"{entry}.bundle.js"
        bundle.write_bytes(f"/* {entry} */".encode())
        names = [bundle.name]
        files[bundle.name] = bundle.read_bytes()
        styles = []
        if css:
            sheet = dist / f"{entry}.css"
            sheet.write_bytes(f".{entry}{{}}".encode())
            files[sheet.name] = sheet.read_bytes()
            styles.append(sheet.name)
        described[entry] = {"type": kind, "js": names, "css": styles}
    if entries is None:
        (dist / f"{name}.bundle.js").write_text("/* legacy */")
    else:
        meta = root / "assets" / "meta"
        meta.mkdir()
        manifest = {
            "schema": 1,
            "mode": mode,
            "entries": described,
            "files": {
                filename: {
                    "size": len(data),
                    "sha256": _sha("sha256", data),
                    **(
                        {
                            "sha384": base64.b64encode(
                                hashlib.sha384(data).digest()
                            ).decode()
                        }
                        if mode == "production"
                        else {}
                    ),
                }
                for filename, data in files.items()
            },
            "consumes": consumes or {},
            "csp": {},
        }
        (meta / "manifest.json").write_text(json.dumps(manifest))
    module = MagicMock()
    module.__file__ = str(root / "__init__.py")
    import_name = f"feature_assets_{name}"
    with patch.dict("sys.modules", {import_name: module}):
        return BaseBlueprint(name, import_name)


@pytest.fixture
def app(tmp_path):
    application = Flask(__name__)
    application.config["TESTING"] = True
    JinjaManager(application)
    StaticCacheManager.init_app(application)
    application.register_blueprint(
        _feature(tmp_path, "uploads", entries={"uploads": ("classic", False)})
    )
    application.register_blueprint(
        _feature(
            tmp_path,
            "notes",
            entries={"notes": ("classic", True), "editor": ("module", False)},
            consumes={"SPLENT.uploads.upload": {"feature": "uploads", "range": "^1"}},
        )
    )
    application.register_blueprint(
        _feature(
            tmp_path, "draft", entries={"draft": ("classic", False)}, mode="development"
        )
    )
    application.register_blueprint(_feature(tmp_path, "oldie"))
    return application


def render(app, source):
    with app.test_request_context("/"):
        return render_template_string(source)


def scripts(html):
    import re

    return re.findall(r"<script[^>]*src=[^>]*>", html)


def test_a_production_bundle_carries_its_hash_integrity_and_nonce(app, tmp_path):
    html = render(app, "{{ feature_script('uploads') }}")
    (tag,) = scripts(html)
    data = (tmp_path / "uploads" / "assets" / "dist" / "uploads.bundle.js").read_bytes()
    assert f'src="/uploads/dist/uploads.bundle.js?v={_sha("sha256", data)[:16]}"' in tag
    assert " defer" in tag
    digest = base64.b64encode(hashlib.sha384(data).digest()).decode()
    assert f'integrity="sha384-{digest}"' in tag
    assert 'nonce="' in tag
    assert 'data-splent-feature="uploads"' in tag


def test_a_development_bundle_has_no_integrity(app):
    (tag,) = scripts(render(app, "{{ feature_script('draft') }}"))
    assert "integrity" not in tag


def test_a_module_entry_is_a_module_and_not_deferred(app):
    # notes consumes from uploads, whose classic bundle comes first.
    provider, tag = scripts(render(app, "{{ feature_script('notes', 'editor') }}"))
    assert "uploads.bundle.js" in provider and " defer" in provider
    assert 'type="module"' in tag
    assert "defer" not in tag


def test_the_provider_of_what_an_entry_consumes_comes_first_and_once(app):
    html = render(
        app,
        "{{ feature_script('notes') }}{{ feature_script('uploads') }}"
        "{{ feature_script('notes') }}",
    )
    found = [tag.split("/dist/")[1].split("?")[0] for tag in scripts(html)]
    assert found == ["uploads.bundle.js", "notes.bundle.js"]


def test_the_ready_runtime_comes_once_before_the_first_script(app):
    html = render(app, "{{ feature_script('uploads') }}{{ feature_script('draft') }}")
    assert html.count("S.ready=function") == 1
    assert html.index("S.ready=function") < html.index("uploads.bundle.js")


def test_each_response_draws_its_own(app):
    with app.test_request_context("/"):
        first = render_template_string("{{ feature_script('uploads') }}")
    with app.test_request_context("/"):
        second = render_template_string("{{ feature_script('uploads') }}")
    assert scripts(first) and scripts(second)


def test_defer_false_keeps_a_blocking_script(app):
    (tag,) = scripts(render(app, "{{ feature_script('uploads', defer=False) }}"))
    assert "defer" not in tag


def test_an_entry_the_build_does_not_have_fails_the_render(app):
    with pytest.raises(ValueError, match="no entry 'missing'"):
        render(app, "{{ feature_script('notes', 'missing') }}")


def test_two_entries_and_none_named_after_the_feature_ask_for_one(app, tmp_path):
    app.register_blueprint(
        _feature(
            tmp_path,
            "pair",
            entries={"one": ("classic", False), "two": ("classic", False)},
        )
    )
    with pytest.raises(ValueError, match="name the one to draw"):
        render(app, "{{ feature_script('pair') }}")


def test_a_feature_the_product_lacks_draws_nothing(app):
    assert (
        render(app, "{{ feature_script('absent') }}{{ feature_style('absent') }}") == ""
    )


def test_a_legacy_feature_keeps_its_tag(app):
    (tag,) = scripts(render(app, "{{ feature_script('oldie') }}"))
    assert 'src="/oldie/dist/oldie.bundle.js?v=' in tag
    assert "integrity" not in tag


def test_the_style_of_an_entry(app):
    html = render(app, "{{ feature_style('notes') }}")
    assert '<link rel="stylesheet" href="/notes/dist/notes.css?v=' in html
    assert "integrity=" in html
    assert render(app, "{{ feature_style('oldie') }}") == ""


def test_the_full_name_of_a_feature_works_too(app):
    assert scripts(render(app, "{{ feature_script('splent_feature_uploads') }}"))


def test_what_a_page_draws_is_noted(app):
    with app.test_request_context("/"):
        render_template_string("{{ feature_script('notes') }}")
        assert feature_assets.painted_features() == ["uploads", "notes"]


# ── The asset registry ─────────────────────────────────────────────────


def test_a_registered_bundle_takes_its_version_type_and_integrity(app):
    register_asset("js", "notes.assets", subfolder="dist", filename="editor.bundle.js")
    with app.test_request_context("/"):
        (asset,) = get_assets("js")
        assert "?v=" in asset and asset.type == "module"
        assert asset.integrity.startswith("sha384-")
        html = str(render_assets("js"))
    assert '<script type="module" src="/notes/dist/editor.bundle.js?v=' in html
    assert 'nonce="' in html


def test_a_blueprint_scoped_asset_loads_on_its_blueprint_only(app):
    register_asset(
        "css", "notes.assets", scope="blueprint", subfolder="dist", filename="notes.css"
    )
    with app.test_request_context("/"):
        assert get_assets("css") == []
    # Any URL the blueprint answers is one of its pages.
    with app.test_request_context("/notes/dist/notes.css"):
        assert len(get_assets("css")) == 1


def test_an_unknown_scope_or_type_stops_the_boot():
    with pytest.raises(ValueError, match="scope"):
        register_asset("js", "x.assets", scope="page", filename="x.js")
    with pytest.raises(ValueError, match="type"):
        register_asset("js", "x.assets", type="esm", filename="x.js")


def test_a_bundle_under_its_content_version_is_cached_for_good(app):
    with app.test_request_context("/"):
        (tag,) = scripts(render_template_string("{{ feature_script('uploads') }}"))
    url = tag.split('src="')[1].split('"')[0]
    response = app.test_client().get(url)
    assert response.status_code == 200
    assert "immutable" in response.headers["Cache-Control"]
    stale = app.test_client().get(url.split("?")[0] + "?v=0000")
    assert "immutable" not in (stale.headers.get("Cache-Control") or "")
