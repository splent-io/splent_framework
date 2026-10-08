"""
Tests for the SPL asset registry: dedupe, ordering, kinds, unresolvable
endpoints and the ?v=<mtime> cache-busting, against real BaseBlueprints with
an assets folder in tmp_path.
"""

import os
from unittest.mock import MagicMock, patch

import pytest
from flask import Blueprint, Flask

from splent_framework.assets import asset_registry
from splent_framework.assets.asset_registry import (
    clear_assets,
    get_assets,
    register_asset,
)
from splent_framework.blueprints.base_blueprint import BaseBlueprint

MTIME = 1_700_000_000


@pytest.fixture(autouse=True)
def _clean_registry():
    clear_assets()
    yield
    clear_assets()


def _feature_blueprint(tmp_path, name, files):
    """A BaseBlueprint named *name* whose assets/ holds *files* (rel paths)."""
    root = tmp_path / name
    for rel in files:
        path = root / "assets" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"/* {rel} */")
        os.utime(path, (MTIME, MTIME))
    fake_module = MagicMock()
    fake_module.__file__ = str(root / "__init__.py")
    import_name = f"u5_assets_{name}"
    with patch.dict("sys.modules", {import_name: fake_module}):
        return BaseBlueprint(name, import_name)


@pytest.fixture
def app(tmp_path):
    application = Flask(__name__)
    application.config["TESTING"] = True
    application.register_blueprint(
        _feature_blueprint(tmp_path, "alpha", ["css/a.css", "js/a.js"])
    )
    application.register_blueprint(
        _feature_blueprint(tmp_path, "beta", ["css/b.css", "js/b.js"])
    )
    application.register_blueprint(_feature_blueprint(tmp_path, "skin", ["css/s.css"]))
    return application


def _css(endpoint, filename, order=100, **extra):
    register_asset(
        "css", endpoint, order=order, subfolder="css", filename=filename, **extra
    )


def test_registering_the_same_asset_twice_emits_one_tag(app):
    _css("alpha.assets", "a.css")
    _css("alpha.assets", "a.css")
    # Same key: dropped at registration, the first order wins.
    _css("alpha.assets", "a.css", order=5)
    assert len(asset_registry._assets) == 1
    assert asset_registry._assets[0]["order"] == 100
    with app.test_request_context():
        assert get_assets("css") == [f"/alpha/css/a.css?v={MTIME}"]


def test_two_registrations_resolving_to_the_same_href_emit_one_tag(app):
    # Different keys (an extra url_for argument), same final URL: deduped by
    # href in get_assets.
    _css("alpha.assets", "a.css")
    _css("alpha.assets", "a.css", _external=False)
    assert len(asset_registry._assets) == 2
    with app.test_request_context():
        assert get_assets("css") == [f"/alpha/css/a.css?v={MTIME}"]


def test_assets_come_out_by_order_then_endpoint(app):
    _css("skin.assets", "s.css", order=200)
    _css("beta.assets", "b.css", order=100)
    _css("alpha.assets", "a.css", order=100)
    with app.test_request_context():
        hrefs = get_assets("css")
    assert [h.split("?")[0] for h in hrefs] == [
        "/alpha/css/a.css",
        "/beta/css/b.css",
        "/skin/css/s.css",
    ]


def test_lower_order_wins_regardless_of_registration_order(app):
    _css("alpha.assets", "a.css", order=300)
    _css("skin.assets", "s.css", order=0)
    with app.test_request_context():
        hrefs = get_assets("css")
    assert [h.split("?")[0] for h in hrefs] == ["/skin/css/s.css", "/alpha/css/a.css"]


def test_kinds_are_kept_apart(app):
    _css("alpha.assets", "a.css")
    register_asset("js", "alpha.assets", subfolder="js", filename="a.js")
    register_asset("js", "beta.assets", subfolder="js", filename="b.js")
    with app.test_request_context():
        css = get_assets("css")
        js = get_assets("js")
        other = get_assets("font")
    assert [h.split("?")[0] for h in css] == ["/alpha/css/a.css"]
    assert [h.split("?")[0] for h in js] == ["/alpha/js/a.js", "/beta/js/b.js"]
    assert other == []


def test_an_endpoint_nobody_registered_is_skipped_not_raised(app):
    _css("ghost.assets", "g.css", order=0)
    _css("alpha.assets", "a.css")
    with app.test_request_context():
        assert get_assets("css") == [f"/alpha/css/a.css?v={MTIME}"]


def test_the_url_carries_the_files_mtime(app, tmp_path):
    _css("beta.assets", "b.css")
    with app.test_request_context():
        assert get_assets("css") == [f"/beta/css/b.css?v={MTIME}"]
    # Editing the file changes the URL, so the browser refetches it.
    path = tmp_path / "beta" / "assets" / "css" / "b.css"
    os.utime(path, (MTIME + 60, MTIME + 60))
    with app.test_request_context():
        assert get_assets("css") == [f"/beta/css/b.css?v={MTIME + 60}"]


def test_a_missing_file_gets_no_version(app):
    _css("alpha.assets", "missing.css")
    with app.test_request_context():
        assert get_assets("css") == ["/alpha/css/missing.css"]


def test_a_plain_blueprint_gets_no_version(app):
    plain = Blueprint("plain", __name__)
    plain.add_url_rule("/plain/<subfolder>/<filename>", "assets", lambda **kw: "")
    app.register_blueprint(plain)
    _css("plain.assets", "p.css")
    with app.test_request_context():
        assert get_assets("css") == ["/plain/css/p.css"]


def test_clear_assets_drops_everything(app):
    _css("alpha.assets", "a.css")
    clear_assets()
    with app.test_request_context():
        assert get_assets("css") == []
