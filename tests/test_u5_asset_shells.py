"""The shell an asset belongs to (register_asset(..., shell=...)).

Covers:
- the default is the public shell, and get_assets without a shell answers
  what it always answered, so the catalog's calls are unchanged
- "app" and "both" reach the application shell, "public" and "both" the
  public one
- shell is keyword only and validated, so it never reaches url_for again
- registering the same asset for the other shell widens it to both
"""

import os
from unittest.mock import MagicMock, patch

import pytest
from flask import Flask

from splent_framework.assets import asset_registry
from splent_framework.assets.asset_registry import (
    ASSET_SHELLS,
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
    root = tmp_path / name
    for rel in files:
        path = root / "assets" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"/* {rel} */")
        os.utime(path, (MTIME, MTIME))
    fake_module = MagicMock()
    fake_module.__file__ = str(root / "__init__.py")
    import_name = f"u5_shells_{name}"
    with patch.dict("sys.modules", {import_name: fake_module}):
        return BaseBlueprint(name, import_name)


@pytest.fixture
def app(tmp_path):
    application = Flask(__name__)
    application.config["TESTING"] = True
    application.register_blueprint(
        _feature_blueprint(
            tmp_path, "theme", ["css/public.css", "css/shell.css", "js/shell.js"]
        )
    )
    application.register_blueprint(
        _feature_blueprint(tmp_path, "skin", ["css/skin.css", "css/skin_app.css"])
    )
    application.register_blueprint(
        _feature_blueprint(tmp_path, "slider", ["css/slider.css", "js/slider.js"])
    )
    return application


def paths(hrefs):
    return [href.split("?")[0] for href in hrefs]


class TestTheCatalogsCallsAreUnchanged:
    """Every register_asset of the catalog: kind, endpoint, order=,
    subfolder=, filename=, with no shell."""

    def test_an_asset_without_a_shell_belongs_to_the_public_shell(self, app):
        register_asset(
            "css", "slider.assets", order=100, subfolder="css", filename="slider.css"
        )
        assert asset_registry._assets[0]["shell"] == "public"
        with app.test_request_context():
            assert get_assets("css") == [f"/slider/css/slider.css?v={MTIME}"]
            assert get_assets("css", shell="public") == get_assets("css")
            assert get_assets("css", shell="app") == []

    def test_the_theme_and_a_skin_keep_their_cascade(self, app):
        register_asset(
            "css", "skin.assets", order=200, subfolder="css", filename="skin.css"
        )
        register_asset(
            "css", "theme.assets", order=0, subfolder="css", filename="public.css"
        )
        register_asset(
            "css", "slider.assets", order=100, subfolder="css", filename="slider.css"
        )
        register_asset(
            "js", "slider.assets", order=100, subfolder="js", filename="slider.js"
        )
        with app.test_request_context():
            assert paths(get_assets("css")) == [
                "/theme/css/public.css",
                "/slider/css/slider.css",
                "/skin/css/skin.css",
            ]
            assert paths(get_assets("js")) == ["/slider/js/slider.js"]

    def test_order_may_still_be_passed_by_position(self, app):
        register_asset(
            "css", "slider.assets", 5, subfolder="css", filename="slider.css"
        )
        assert asset_registry._assets[0]["order"] == 5


class TestShells:
    def test_the_values(self):
        assert ASSET_SHELLS == ("public", "app", "both")

    def test_each_shell_gets_its_own_and_both(self, app):
        register_asset(
            "css", "theme.assets", order=0, subfolder="css", filename="public.css"
        )
        register_asset(
            "css",
            "theme.assets",
            order=0,
            shell="app",
            subfolder="css",
            filename="shell.css",
        )
        register_asset(
            "css",
            "skin.assets",
            order=200,
            shell="both",
            subfolder="css",
            filename="skin.css",
        )
        with app.test_request_context():
            assert paths(get_assets("css")) == [
                "/theme/css/public.css",
                "/skin/css/skin.css",
            ]
            assert paths(get_assets("css", shell="app")) == [
                "/theme/css/shell.css",
                "/skin/css/skin.css",
            ]

    def test_shell_never_reaches_url_for(self, app):
        register_asset(
            "css", "theme.assets", shell="app", subfolder="css", filename="shell.css"
        )
        assert asset_registry._assets[0]["params"] == {
            "subfolder": "css",
            "filename": "shell.css",
        }
        with app.test_request_context():
            (href,) = get_assets("css", shell="app")
        assert "shell=" not in href
        assert href == f"/theme/css/shell.css?v={MTIME}"

    @pytest.mark.parametrize("value", ["admin", "", None, "APP", "all"])
    def test_register_asset_refuses_an_unknown_shell(self, value):
        with pytest.raises(ValueError, match="shell must be 'public', 'app' or 'both'"):
            register_asset(
                "css", "theme.assets", shell=value, subfolder="css", filename="x.css"
            )
        assert asset_registry._assets == []

    @pytest.mark.parametrize("value", ["both", "admin", ""])
    def test_get_assets_asks_for_the_shell_rendering_the_page(self, app, value):
        with app.test_request_context():
            with pytest.raises(ValueError, match="shell must be 'public' or 'app'"):
                get_assets("css", shell=value)

    def test_shell_is_keyword_only_in_get_assets(self, app):
        with app.test_request_context():
            with pytest.raises(TypeError):
                get_assets("css", "app")

    def test_the_same_asset_for_the_other_shell_serves_both(self, app):
        for shell in ("public", "app"):
            register_asset(
                "css",
                "skin.assets",
                order=200,
                shell=shell,
                subfolder="css",
                filename="skin.css",
            )
        assert len(asset_registry._assets) == 1
        assert asset_registry._assets[0]["shell"] == "both"
        with app.test_request_context():
            assert paths(get_assets("css")) == ["/skin/css/skin.css"]
            assert paths(get_assets("css", shell="app")) == ["/skin/css/skin.css"]

    def test_the_same_asset_for_the_same_shell_stays_put(self, app):
        register_asset(
            "css", "skin.assets", shell="app", subfolder="css", filename="skin_app.css"
        )
        register_asset(
            "css", "skin.assets", shell="app", subfolder="css", filename="skin_app.css"
        )
        assert [a["shell"] for a in asset_registry._assets] == ["app"]
        with app.test_request_context():
            assert get_assets("css") == []

    def test_js_follows_the_same_rule(self, app):
        register_asset(
            "js", "theme.assets", shell="app", subfolder="js", filename="shell.js"
        )
        register_asset("js", "slider.assets", subfolder="js", filename="slider.js")
        with app.test_request_context():
            assert paths(get_assets("js", shell="app")) == ["/theme/js/shell.js"]
            assert paths(get_assets("js")) == ["/slider/js/slider.js"]

    def test_the_jinja_global_takes_the_shell(self, app):
        from flask import render_template_string

        from splent_framework.managers.jinja_manager import JinjaManager

        JinjaManager(app)
        register_asset("css", "theme.assets", subfolder="css", filename="public.css")
        register_asset(
            "css", "theme.assets", shell="app", subfolder="css", filename="shell.css"
        )
        with app.test_request_context():
            public = render_template_string("{{ get_assets('css') | join(',') }}")
            shell = render_template_string(
                "{{ get_assets('css', shell='app') | join(',') }}"
            )
        assert paths(public.split(",")) == ["/theme/css/public.css"]
        assert paths(shell.split(",")) == ["/theme/css/shell.css"]
