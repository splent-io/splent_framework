"""
Tests for create_blueprint and the BaseBlueprint asset route, built on a
real feature package written to tmp_path and imported for real.

Covers naming, the template folder default, the subfolders the asset route
serves (vendor included, nested paths included), binary bytes and mimetypes,
the traversal guard on nested paths, and the workspace fallback that serves a
pinned snapshot's missing compiled files from the working copy.
"""

import importlib
import itertools
import logging
import os
import sys

import pytest
from flask import Flask

from splent_framework.blueprints.base_blueprint import BaseBlueprint, create_blueprint

ORG = "u5bp_org"
_counter = itertools.count()

# Bytes that are not valid UTF-8, as in a real woff2 or png file.
BINARY = bytes(range(256)) * 4


def _write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    mode = "wb" if isinstance(data, bytes) else "w"
    with open(path, mode) as f:
        f.write(data)


@pytest.fixture
def make_feature(tmp_path, monkeypatch):
    """Build an importable feature package and return a factory.

    The factory takes the package name prefix and the asset files to create
    (relative to assets/), and returns (import_name, pkg_dir). Every package
    gets a unique name so sys.modules never hands a test another test's
    module; sys.path and sys.modules are restored afterwards.
    """
    saved_path = list(sys.path)
    created: list[str] = []
    monkeypatch.delenv("WORKING_DIR", raising=False)

    def factory(prefix="splent_feature_", assets=None, root=None, with_assets=True):
        name = f"{prefix}u5demo{next(_counter)}"
        base = root or str(tmp_path / f"{name}@v1.0.0")
        src = os.path.join(base, "src")
        pkg_dir = os.path.join(src, ORG, name)
        _write(os.path.join(pkg_dir, "__init__.py"), "")
        if with_assets:
            os.makedirs(os.path.join(pkg_dir, "assets"), exist_ok=True)
        for rel, data in (assets or {}).items():
            _write(os.path.join(pkg_dir, "assets", rel), data)
        sys.path.insert(0, src)
        importlib.invalidate_caches()
        import_name = f"{ORG}.{name}"
        importlib.import_module(import_name)
        created.append(import_name)
        return import_name, pkg_dir

    yield factory

    sys.path[:] = saved_path
    for mod in list(sys.modules):
        if mod == ORG or mod.startswith(ORG + "."):
            sys.modules.pop(mod, None)


def _client(bp):
    app = Flask(__name__)
    app.config["TESTING"] = True
    app.register_blueprint(bp)
    return app, app.test_client()


# ---------------------------------------------------------------------------
# create_blueprint naming and template folder (P14-17)
# ---------------------------------------------------------------------------


def test_create_blueprint_strips_splent_feature_prefix(make_feature):
    import_name, _ = make_feature()
    bp = create_blueprint(import_name)
    assert isinstance(bp, BaseBlueprint)
    assert bp.name == import_name.rsplit(".", 1)[-1].replace("splent_feature_", "")
    assert not bp.name.startswith("splent_feature_")


def test_create_blueprint_keeps_name_without_prefix(make_feature):
    import_name, _ = make_feature(prefix="plain_")
    bp = create_blueprint(import_name)
    assert bp.name == import_name.rsplit(".", 1)[-1]
    assert bp.name.startswith("plain_")


def test_create_blueprint_forwards_kwargs(make_feature):
    import_name, _ = make_feature()
    bp = create_blueprint(import_name, url_prefix="/x")
    assert bp.url_prefix == "/x"


def test_template_folder_defaults_to_package_templates(make_feature):
    import_name, pkg_dir = make_feature()
    bp = create_blueprint(import_name)
    assert bp.template_folder == os.path.join(pkg_dir, "templates")


def test_explicit_template_folder_is_kept(make_feature):
    import_name, _ = make_feature()
    bp = create_blueprint(import_name, template_folder="custom")
    assert bp.template_folder == "custom"


def test_no_assets_dir_registers_no_assets_endpoint(make_feature):
    import_name, _ = make_feature(with_assets=False)
    bp = create_blueprint(import_name)
    app, _client_ = _client(bp)
    assert f"{bp.name}.assets" not in app.view_functions


def test_assets_dir_registers_assets_endpoint(make_feature):
    import_name, _ = make_feature(assets={"js/app.js": "x"})
    bp = create_blueprint(import_name)
    app, _ = _client(bp)
    assert f"{bp.name}.assets" in app.view_functions
    with app.test_request_context():
        from flask import url_for

        assert (
            url_for(f"{bp.name}.assets", subfolder="js", filename="app.js")
            == f"/{bp.name}/js/app.js"
        )


# ---------------------------------------------------------------------------
# Serving: vendor, binary, mimetypes, nested paths (P14-19, P14-17)
# ---------------------------------------------------------------------------


def test_vendor_subfolder_is_served(make_feature):
    import_name, _ = make_feature(assets={"vendor/lib.js": "window.lib = 1;"})
    bp = create_blueprint(import_name)
    _, client = _client(bp)
    resp = client.get(f"/{bp.name}/vendor/lib.js")
    assert resp.status_code == 200
    assert resp.data == b"window.lib = 1;"
    assert "javascript" in resp.content_type


def test_serves_binary_vendor_asset(make_feature):
    import_name, _ = make_feature(assets={"vendor/font.woff2": BINARY})
    bp = create_blueprint(import_name)
    _, client = _client(bp)
    resp = client.get(f"/{bp.name}/vendor/font.woff2")
    assert resp.status_code == 200
    assert resp.data == BINARY
    assert resp.mimetype == "font/woff2"


def test_svg_mimetype(make_feature):
    svg = '<svg xmlns="http://www.w3.org/2000/svg"></svg>'
    import_name, _ = make_feature(assets={"vendor/icon.svg": svg})
    bp = create_blueprint(import_name)
    _, client = _client(bp)
    resp = client.get(f"/{bp.name}/vendor/icon.svg")
    assert resp.status_code == 200
    assert resp.mimetype == "image/svg+xml"


def test_png_bytes_and_mimetype(make_feature):
    import_name, _ = make_feature(assets={"dist/logo.png": BINARY})
    bp = create_blueprint(import_name)
    _, client = _client(bp)
    resp = client.get(f"/{bp.name}/dist/logo.png")
    assert resp.status_code == 200
    assert resp.data == BINARY
    assert resp.mimetype == "image/png"


def test_unknown_extension_is_octet_stream(make_feature):
    import_name, _ = make_feature(assets={"dist/data.u5unknown": BINARY})
    bp = create_blueprint(import_name)
    _, client = _client(bp)
    resp = client.get(f"/{bp.name}/dist/data.u5unknown")
    assert resp.status_code == 200
    assert resp.mimetype == "application/octet-stream"


def test_css_keeps_css_mimetype(make_feature):
    import_name, _ = make_feature(assets={"css/a.css": "body{}"})
    bp = create_blueprint(import_name)
    _, client = _client(bp)
    resp = client.get(f"/{bp.name}/css/a.css")
    assert resp.status_code == 200
    assert resp.mimetype == "text/css"


def test_nested_vendor_path_served(make_feature):
    import_name, _ = make_feature(assets={"vendor/leaflet/images/marker.png": BINARY})
    bp = create_blueprint(import_name)
    _, client = _client(bp)
    resp = client.get(f"/{bp.name}/vendor/leaflet/images/marker.png")
    assert resp.status_code == 200
    assert resp.data == BINARY


def test_nested_traversal_is_blocked(make_feature):
    import_name, pkg_dir = make_feature(assets={"vendor/leaflet/a.js": "x"})
    _write(os.path.join(pkg_dir, "secret.txt"), "super secret")
    bp = create_blueprint(import_name)
    _, client = _client(bp)
    resp = client.get(f"/{bp.name}/vendor/leaflet/../../../secret.txt")
    assert resp.status_code in (403, 404)
    assert b"super secret" not in resp.data
    resp = client.get(f"/{bp.name}/vendor/leaflet/%2e%2e/%2e%2e/%2e%2e/secret.txt")
    assert resp.status_code in (403, 404)
    assert b"super secret" not in resp.data


def test_nested_traversal_into_sibling_subfolder_is_blocked(make_feature):
    # A file that IS an asset, but in another subfolder: the guard is per
    # subfolder, so vendor/../css/a.css must not be served through vendor.
    import_name, _ = make_feature(assets={"vendor/x.js": "x", "css/a.css": "body{}"})
    bp = create_blueprint(import_name)
    _, client = _client(bp)
    resp = client.get(f"/{bp.name}/vendor/sub/../../css/a.css")
    assert resp.status_code in (403, 404)


def test_subfolder_outside_whitelist_is_404(make_feature):
    import_name, _ = make_feature(assets={"templates/x.html": "x"})
    bp = create_blueprint(import_name)
    _, client = _client(bp)
    assert client.get(f"/{bp.name}/templates/x.html").status_code == 404


# ---------------------------------------------------------------------------
# Workspace fallback for pinned snapshots (P14-17, P14-22)
# ---------------------------------------------------------------------------


def _pinned_with_working_copy(make_feature, tmp_path, monkeypatch):
    """A pinned snapshot without dist/, and a working copy that has it."""
    import_name, pkg_dir = make_feature(assets={"js/app.js": "snapshot"})
    name = import_name.rsplit(".", 1)[-1]
    workspace = tmp_path / "workspace"
    ws_pkg = workspace / name / "src" / ORG / name
    _write(str(ws_pkg / "assets" / "dist" / f"{name}.bundle.js"), "compiled")
    _write(str(ws_pkg / "assets" / "js" / "app.js"), "working copy")
    _write(str(ws_pkg / "secret.txt"), "super secret")
    monkeypatch.setenv("WORKING_DIR", str(workspace))
    return import_name, name


def test_missing_compiled_asset_is_looked_up_at_workspace_root(
    make_feature, tmp_path, monkeypatch
):
    import_name, name = _pinned_with_working_copy(make_feature, tmp_path, monkeypatch)
    bp = create_blueprint(import_name)
    _, client = _client(bp)
    resp = client.get(f"/{bp.name}/dist/{name}.bundle.js")
    assert resp.status_code == 200
    assert resp.data == b"compiled"


def test_snapshot_file_wins_over_working_copy(make_feature, tmp_path, monkeypatch):
    import_name, _ = _pinned_with_working_copy(make_feature, tmp_path, monkeypatch)
    bp = create_blueprint(import_name)
    _, client = _client(bp)
    resp = client.get(f"/{bp.name}/js/app.js")
    assert resp.status_code == 200
    assert resp.data == b"snapshot"


def test_workspace_fallback_is_logged_at_debug(
    make_feature, tmp_path, monkeypatch, caplog
):
    import_name, name = _pinned_with_working_copy(make_feature, tmp_path, monkeypatch)
    bp = create_blueprint(import_name)
    with caplog.at_level(
        logging.DEBUG, logger="splent_framework.blueprints.base_blueprint"
    ):
        path, _base = bp._resolve_asset_path("dist", f"{name}.bundle.js")
    assert path is not None
    records = [
        r
        for r in caplog.records
        if r.name == "splent_framework.blueprints.base_blueprint"
        and r.levelno == logging.DEBUG
    ]
    assert records, "the working-copy fallback should leave a debug line"
    assert any("working copy" in r.getMessage() for r in records)


def test_workspace_fallback_traversal_is_blocked(make_feature, tmp_path, monkeypatch):
    import_name, _ = _pinned_with_working_copy(make_feature, tmp_path, monkeypatch)
    bp = create_blueprint(import_name)
    _, client = _client(bp)
    resp = client.get(f"/{bp.name}/dist/../../secret.txt")
    assert resp.status_code in (403, 404)
    assert b"super secret" not in resp.data


def test_without_working_dir_missing_compiled_asset_is_404(make_feature):
    import_name, _ = make_feature(assets={"js/app.js": "x"})
    bp = create_blueprint(import_name)
    _, client = _client(bp)
    assert client.get(f"/{bp.name}/dist/missing.js").status_code == 404
