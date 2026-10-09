"""Versioned asset URLs are cached for a long time, unversioned ones are not.

Every asset URL the app builds carries ``?v=<mtime>``. A response to such a
URL may be kept for a year, because the URL changes with the file. A URL
without a version, or with a version that does not match the file, keeps
Flask's default of revalidating every time.
"""

import os
from unittest.mock import MagicMock, patch

import pytest
from flask import Flask, render_template_string, url_for

from splent_framework.assets.asset_registry import (
    clear_assets,
    get_assets,
    register_asset,
)
from splent_framework.blueprints.base_blueprint import BaseBlueprint
from splent_framework.managers.static_cache_manager import (
    StaticCacheManager,
    asset_version,
)

MTIME = 1_700_000_000
YEAR = 31536000


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.delenv("SPLENT_ASSET_MAX_AGE", raising=False)
    monkeypatch.delenv("SPLENT_ASSET_VERSIONING", raising=False)
    clear_assets()
    yield
    clear_assets()


def _write(path, text="x"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    os.utime(path, (MTIME, MTIME))


def _feature(tmp_path, name, files):
    root = tmp_path / name
    for rel in files:
        _write(root / "assets" / rel)
    fake_module = MagicMock()
    fake_module.__file__ = str(root / "__init__.py")
    import_name = f"static_cache_{name}"
    with patch.dict("sys.modules", {import_name: fake_module}):
        return BaseBlueprint(name, import_name)


@pytest.fixture
def app(tmp_path):
    static = tmp_path / "static"
    _write(static / "css" / "app.css")
    app = Flask(__name__, static_folder=str(static))
    app.register_blueprint(_feature(tmp_path, "slider", ["css/slider.css"]))
    StaticCacheManager.init_app(app)
    return app


def _cache_control(app, url):
    response = app.test_client().get(url)
    assert response.status_code == 200, url
    return response.headers.get("Cache-Control") or ""


class TestUrlsCarryTheVersion:
    def test_product_static(self, app):
        with app.test_request_context():
            assert url_for("static", filename="css/app.css") == (
                f"/static/css/app.css?v={MTIME}"
            )

    def test_feature_asset(self, app):
        with app.test_request_context():
            url = url_for("slider.assets", subfolder="css", filename="slider.css")
        assert url == f"/slider/css/slider.css?v={MTIME}"

    def test_in_a_template(self, app):
        with app.test_request_context():
            html = render_template_string(
                "{{ url_for('static', filename='css/app.css') }}"
            )
        assert html == f"/static/css/app.css?v={MTIME}"

    def test_a_missing_file_gets_no_version(self, app):
        with app.test_request_context():
            assert url_for("static", filename="css/gone.css") == "/static/css/gone.css"

    def test_an_explicit_version_is_kept(self, app):
        with app.test_request_context():
            url = url_for("static", filename="css/app.css", v="release-7")
        assert url == "/static/css/app.css?v=release-7"

    def test_the_registry_does_not_version_twice(self, app):
        register_asset("css", "slider.assets", subfolder="css", filename="slider.css")
        with app.test_request_context():
            assert get_assets("css") == [f"/slider/css/slider.css?v={MTIME}"]

    def test_versioning_can_be_turned_off(self, app):
        app.config["SPLENT_ASSET_VERSIONING"] = False
        with app.test_request_context():
            assert url_for("static", filename="css/app.css") == "/static/css/app.css"

    def test_a_non_asset_endpoint_is_untouched(self, app):
        app.add_url_rule("/page/<filename>", "page", lambda filename: filename)
        with app.test_request_context():
            assert url_for("page", filename="css") == "/page/css"

    def test_the_version_is_the_files_mtime(self, app):
        with app.app_context():
            assert asset_version("static", {"filename": "css/app.css"}) == MTIME
            assert asset_version("static", {"filename": "../outside.css"}) is None


class TestVersionedResponsesAreCachedLong:
    def test_product_static(self, app):
        cache = _cache_control(app, f"/static/css/app.css?v={MTIME}")
        assert "public" in cache
        assert f"max-age={YEAR}" in cache
        assert "immutable" in cache
        assert "no-cache" not in cache

    def test_feature_asset(self, app):
        cache = _cache_control(app, f"/slider/css/slider.css?v={MTIME}")
        assert f"max-age={YEAR}" in cache
        assert "immutable" in cache

    def test_max_age_is_configurable(self, app, monkeypatch):
        monkeypatch.setenv("SPLENT_ASSET_MAX_AGE", "3600")
        cache = _cache_control(app, f"/static/css/app.css?v={MTIME}")
        assert "max-age=3600" in cache

    def test_zero_turns_it_off(self, app):
        app.config["SPLENT_ASSET_MAX_AGE"] = 0
        cache = _cache_control(app, f"/static/css/app.css?v={MTIME}")
        assert "max-age" not in cache


class TestUnversionedResponsesAreNotBroken:
    @pytest.mark.parametrize(
        "url",
        [
            "/static/css/app.css",
            "/slider/css/slider.css",
            # Stale or made up: not this file's version.
            f"/static/css/app.css?v={MTIME - 1}",
            "/static/css/app.css?v=anything",
        ],
    )
    def test_they_keep_revalidating(self, app, url):
        cache = _cache_control(app, url)
        assert "immutable" not in cache
        assert "max-age" not in cache

    def test_a_missing_asset_is_still_404(self, app):
        response = app.test_client().get(f"/static/css/gone.css?v={MTIME}")
        assert response.status_code == 404
        assert "immutable" not in (response.headers.get("Cache-Control") or "")

    def test_an_edited_file_gets_a_new_url(self, app):
        path = os.path.join(app.static_folder, "css", "app.css")
        os.utime(path, (MTIME + 60, MTIME + 60))
        with app.test_request_context():
            assert url_for("static", filename="css/app.css").endswith(
                f"?v={MTIME + 60}"
            )
        # The old URL is no longer this file's version.
        assert "immutable" not in _cache_control(app, f"/static/css/app.css?v={MTIME}")
