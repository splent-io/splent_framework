"""Parameters resolved at boot and read with param() (01 §5.2 P3, P4, P10).

Every test builds a product under tmp_path with fake features linked into
``<product>/features/<org>/<name>@<version>``, as product:derive lays them
out, and boots a bare Flask app through FeatureManager.register_features.

A feature's inject_config parsed its own variables, so a value of the
wrong type fell back to the default without a word, and the product's
choice reached the feature only if the environment carried it. A feature
that declares [tool.splent.config_schema] now has each key resolved by the
framework, default < product < environment, typed and checked, and the
trace says which layer decided.
"""

import logging
import os
import sys
import textwrap
import uuid

import pytest
from flask import Flask, render_template_string

from splent_framework.configuration import layers
from splent_framework.managers.feature_manager import FeatureError, FeatureManager
from splent_framework.managers.jinja_manager import JinjaManager
from splent_framework.params import param
from splent_framework.params import runtime
from splent_framework.refinement.registry import clear_registry
from splent_framework.settings import settings_schema

ORG = "pbtest-org"
ORG_SAFE = "pbtest_org"


class Workspace:
    def __init__(self, root, monkeypatch, app="pb_app"):
        self.root = root
        self.monkeypatch = monkeypatch
        self.app_name = app
        self.product = root / app
        (self.product / "features").mkdir(parents=True)
        self.suffix = uuid.uuid4().hex[:8]
        monkeypatch.setenv("WORKING_DIR", str(root))
        monkeypatch.setenv("SPLENT_APP", app)
        monkeypatch.delenv("SPLENT_ENV", raising=False)

    def name(self, short):
        return f"splent_feature_{short}{self.suffix}"

    def short(self, short):
        return f"{short}{self.suffix}"

    def write_product(self, features, config=""):
        entries = ", ".join(f'"{ORG}/{self.name(f)}@v1.0.0"' for f in features)
        text = f'[project]\nname = "{self.app_name}"\nversion = "1.0.0"\n\n'
        text += f"[tool.splent]\nfeatures = [{entries}]\n"
        if config:
            text += "\n[tool.splent.config]\n" + textwrap.dedent(config)
        (self.product / "pyproject.toml").write_text(text)

    def add_feature(self, short, *, tables="", config_py=None, init_body="pass"):
        name = self.name(short)
        root = self.root / ".cache" / f"{name}@v1.0.0"
        pkg = root / "src" / ORG_SAFE / name
        pkg.mkdir(parents=True)
        (pkg / "__init__.py").write_text(
            "from flask import Blueprint\n\n"
            f'{short}_bp = Blueprint("{short}{self.suffix}", __name__)\n\n\n'
            "def init_feature(app):\n"
            + textwrap.indent(textwrap.dedent(init_body), "    ")
        )
        (pkg / "config.py").write_text(
            textwrap.dedent(config_py or "def inject_config(app):\n    pass\n")
        )
        text = f'[project]\nname = "{name}"\nversion = "1.0.0"\n'
        if tables:
            text += "\n" + textwrap.dedent(tables)
        (root / "pyproject.toml").write_text(text)
        link_dir = self.product / "features" / ORG_SAFE
        link_dir.mkdir(parents=True, exist_ok=True)
        os.symlink(root, link_dir / f"{name}@v1.0.0")
        return root


@pytest.fixture
def ws(tmp_path, monkeypatch):
    saved_path = list(sys.path)
    monkeypatch.setitem(sys.modules, "splent_cli.utils.lifecycle", None)
    clear_registry()
    # Every key the fixtures declare: the suite may run where a product's
    # environment carries some of them (the release gate runs it in the
    # product's web container, which has theme's SITE_* and THEME_TOKENS).
    for key in (
        "GALLERY",
        "UPLOAD",
        "FORMS",
        "TOKEN",
        "LIMIT",
        "MODE",
        "LABELS",
        "SITE_NAME",
        "SITE_BRAND_MODE",
        "SITE_LOGO_SIZE",
        "THEME_TOKENS",
    ):
        monkeypatch.delenv(key, raising=False)
    yield Workspace(tmp_path, monkeypatch)
    sys.path[:] = saved_path
    for mod in [m for m in sys.modules if m.split(".")[0] == ORG_SAFE]:
        del sys.modules[mod]
    clear_registry()
    runtime.clear()
    settings_schema.clear_settings_schemas()


def boot(strict=False):
    app = Flask("pb_boot")
    app.config["TESTING"] = True
    FeatureManager(app, strict=strict).register_features()
    return app


MEDIA = """
[tool.splent.config]
GALLERY = true
UPLOAD = "100M"

[tool.splent.config_schema]
GALLERY = { type = "bool", bind = "runtime", label = "Public gallery" }
UPLOAD = { type = "size", bind = "deploy" }
"""

THEME = """
[tool.splent.config]
SITE_NAME = ""
SITE_BRAND_MODE = "both"
SITE_LOGO_SIZE = 40
THEME_TOKENS = {}

[tool.splent.config_schema]
SITE_NAME = { type = "str", bind = "runtime" }
SITE_BRAND_MODE = { type = "enum", choices = ["both", "logo", "text"], bind = "runtime" }
SITE_LOGO_SIZE = { type = "int", min = 16, max = 200, bind = "runtime" }
THEME_TOKENS = { type = "map", bind = "derivation" }
"""


class TestResolution:
    def test_the_default_is_typed(self, ws):
        ws.add_feature("media", tables=MEDIA)
        ws.write_product(["media"])
        app = boot()
        assert app.config["GALLERY"] is True
        assert app.config["UPLOAD"] == 100 * 1024**2
        entry = app.extensions["splent_config_trace"]["UPLOAD"]
        assert entry["layer"] == layers.FEATURE
        assert entry["param"] == "size"

    def test_the_product_decides_without_the_environment(self, ws):
        ws.add_feature("media", tables=MEDIA)
        ws.write_product(["media"], 'UPLOAD = "20M"\nGALLERY = false\n')
        app = boot()
        assert app.config["UPLOAD"] == 20 * 1024**2
        assert app.config["GALLERY"] is False
        entry = app.extensions["splent_config_trace"]["UPLOAD"]
        assert entry["layer"] == layers.PRODUCT
        assert entry["source"] == runtime.PRODUCT_PYPROJECT

    def test_inject_config_no_longer_overrides_the_product(self, ws):
        ws.add_feature(
            "media",
            tables=MEDIA,
            config_py="""
            def inject_config(app):
                app.config["UPLOAD"] = 100 * 1024 * 1024
            """,
        )
        ws.write_product(["media"], 'UPLOAD = "20M"\n')
        app = boot()
        assert app.config["UPLOAD"] == 20 * 1024**2
        entry = app.extensions["splent_config_trace"]["UPLOAD"]
        assert entry["prev_value"] == 100 * 1024**2

    def test_the_environment_carrying_the_product_value_is_the_product(
        self, ws, monkeypatch
    ):
        ws.add_feature("media", tables=MEDIA)
        ws.write_product(["media"], 'UPLOAD = "20M"\n')
        monkeypatch.setenv("UPLOAD", "20M")
        entry = boot().extensions["splent_config_trace"]["UPLOAD"]
        assert entry["layer"] == layers.PRODUCT
        assert "drift" not in entry

    def test_a_stale_merge_of_the_default_loses_to_the_product(self, ws, monkeypatch):
        ws.add_feature("media", tables=MEDIA)
        ws.write_product(["media"], 'UPLOAD = "20M"\n')
        monkeypatch.setenv("UPLOAD", "100M")
        assert boot().config["UPLOAD"] == 20 * 1024**2

    def test_the_deployment_decides_a_deploy_key(self, ws, monkeypatch):
        ws.add_feature("media", tables=MEDIA)
        ws.write_product(["media"], 'UPLOAD = "20M"\n')
        monkeypatch.setenv("UPLOAD", "1G")
        app = boot()
        assert app.config["UPLOAD"] == 1024**3
        entry = app.extensions["splent_config_trace"]["UPLOAD"]
        assert entry["layer"] == layers.ENVIRONMENT
        assert "drift" not in entry

    def test_the_environment_over_a_derivation_key_is_drift(self, ws, monkeypatch):
        ws.add_feature(
            "captcha",
            tables="""
            [tool.splent.config]
            FORMS = ["signup"]

            [tool.splent.config_schema]
            FORMS = { type = "list", choices = ["signup", "login", "contact"] }
            """,
        )
        ws.write_product(["captcha"], 'FORMS = ["signup", "login"]\n')
        monkeypatch.setenv("FORMS", "contact")
        app = boot()
        assert app.config["FORMS"] == ["contact"]
        entry = app.extensions["splent_config_trace"]["FORMS"]
        assert entry["layer"] == layers.ENVIRONMENT
        assert entry["drift"] is True
        assert entry["overruled_source"] == runtime.PRODUCT_PYPROJECT
        assert entry["overruled_value"] == ["signup", "login"]

    def test_drift_from_the_default_when_the_product_says_nothing(
        self, ws, monkeypatch
    ):
        ws.add_feature(
            "captcha",
            tables="""
            [tool.splent.config_schema]
            FORMS = { type = "list", default = ["signup"] }
            """,
        )
        ws.write_product(["captcha"])
        monkeypatch.setenv("FORMS", '["a,b"]')
        app = boot()
        assert app.config["FORMS"] == ["a,b"]
        entry = app.extensions["splent_config_trace"]["FORMS"]
        assert entry["drift"] is True
        assert entry["overruled_value"] == ["signup"]

    def test_a_value_an_earlier_feature_handed_over_beats_the_default(
        self, ws, monkeypatch
    ):
        ws.add_feature(
            "provider",
            config_py="""
            def inject_config(app):
                app.config["FORMS"] = ["login"]
            """,
        )
        ws.add_feature(
            "captcha",
            tables="""
            [tool.splent.config]
            FORMS = ["signup"]

            [tool.splent.config_schema]
            FORMS = { type = "list" }
            """,
        )
        ws.write_product(["provider", "captcha"])
        monkeypatch.setenv("FORMS", "signup")
        assert boot().config["FORMS"] == ["login"]

    def test_what_an_earlier_init_feature_set_beats_the_default(self, ws):
        """A skin that loads before the theme keeps its palette: the theme's
        empty THEME_TOKENS default does not replace it."""
        ws.add_feature(
            "skin",
            init_body='app.config["THEME_TOKENS"] = {"primary": "#123456"}',
        )
        ws.add_feature("theme", tables=THEME)
        ws.write_product(["skin", "theme"])
        app = boot()
        assert app.config["THEME_TOKENS"] == {"primary": "#123456"}
        entry = app.extensions["splent_config_trace"]["THEME_TOKENS"]
        assert entry["layer"] == layers.FEATURE
        assert entry["source"].endswith(ws.name("skin"))

    def test_the_product_still_beats_an_earlier_init_feature(self, ws):
        ws.add_feature(
            "skin",
            init_body='app.config["THEME_TOKENS"] = {"primary": "#123456"}',
        )
        ws.add_feature("theme", tables=THEME)
        ws.write_product(["skin", "theme"], 'THEME_TOKENS = { primary = "#000" }\n')
        assert boot().config["THEME_TOKENS"] == {"primary": "#000"}

    def test_the_product_config_py_counts_as_the_product(self, ws):
        ws.add_feature("media", tables=MEDIA)
        ws.write_product(["media"])
        app = Flask("pb_boot")
        app.extensions[layers.PRODUCT_VALUES] = {"UPLOAD": "5M"}
        FeatureManager(app, strict=False).register_features()
        assert app.config["UPLOAD"] == 5 * 1024**2
        assert app.extensions["splent_config_trace"]["UPLOAD"]["layer"] == "product"

    def test_a_feature_without_a_schema_is_left_alone(self, ws, monkeypatch):
        ws.add_feature(
            "plain",
            tables='[tool.splent.config]\nLIMIT = "7"\n',
            config_py="""
            import os

            def inject_config(app):
                app.config["LIMIT"] = os.getenv("LIMIT", "3")
            """,
        )
        ws.write_product(["plain"], 'LIMIT = "nine"\n')
        app = boot()
        assert app.config["LIMIT"] == "3"
        assert "param" not in app.extensions["splent_config_trace"]["LIMIT"]


class TestRefused:
    def test_a_wrong_value_in_the_environment_stops_the_boot(self, ws, monkeypatch):
        ws.add_feature("media", tables=MEDIA)
        ws.write_product(["media"])
        monkeypatch.setenv("UPLOAD", "20Q")
        with pytest.raises(FeatureError) as raised:
            boot()
        message = str(raised.value)
        assert f"media{ws.suffix} cannot start" in message
        assert "UPLOAD: the environment: expected a size" in message
        assert "got '20Q'" in message

    def test_a_wrong_value_in_the_product_stops_the_boot(self, ws):
        ws.add_feature("media", tables=MEDIA)
        ws.write_product(["media"], 'GALLERY = "perhaps"\n')
        with pytest.raises(FeatureError, match=r"GALLERY: product pyproject"):
            boot()

    def test_a_runtime_key_logs_a_wrong_environment_value(
        self, ws, monkeypatch, caplog
    ):
        ws.add_feature("media", tables=MEDIA)
        ws.write_product(["media"])
        monkeypatch.setenv("GALLERY", "perhaps")
        with caplog.at_level(logging.ERROR, logger="splent_framework.params.runtime"):
            app = boot()
        assert app.config["GALLERY"] is True
        assert "GALLERY" in caplog.text and "perhaps" in caplog.text

    def test_a_declaration_that_cannot_be_used_stops_the_boot(self, ws):
        ws.add_feature(
            "media",
            tables='[tool.splent.config_schema]\nUPLOAD = { type = "bytes" }\n',
        )
        ws.write_product(["media"])
        with pytest.raises(FeatureError, match="type is 'bytes'"):
            boot()

    def test_a_required_key_nobody_sets(self, ws):
        ws.add_feature(
            "remote",
            tables="""
            [tool.splent.config]
            MODE = "<SET>"

            [tool.splent.config_schema]
            MODE = { type = "enum", choices = ["a", "b"], required = true }
            """,
        )
        ws.write_product(["remote"])
        with pytest.raises(FeatureError, match="MODE: required"):
            boot()

    def test_a_required_key_the_environment_sets(self, ws, monkeypatch):
        ws.add_feature(
            "remote",
            tables="""
            [tool.splent.config_schema]
            MODE = { type = "enum", choices = ["a", "b"], required = true, bind = "deploy" }
            """,
        )
        ws.write_product(["remote"])
        monkeypatch.setenv("MODE", "b")
        assert boot().config["MODE"] == "b"

    def test_a_secret_in_the_product_pyproject(self, ws):
        ws.add_feature(
            "remote",
            tables='[tool.splent.config_schema]\nTOKEN = { type = "secret" }\n',
        )
        ws.write_product(["remote"], 'TOKEN = "hunter2"\n')
        with pytest.raises(FeatureError) as raised:
            boot()
        assert "committed" in str(raised.value)
        assert "hunter2" not in str(raised.value)

    def test_a_secret_from_the_environment_is_marked(self, ws, monkeypatch):
        ws.add_feature(
            "remote",
            tables='[tool.splent.config_schema]\nTOKEN = { type = "secret" }\n',
        )
        ws.write_product(["remote"])
        monkeypatch.setenv("TOKEN", "hunter2")
        app = boot()
        assert app.config["TOKEN"] == "hunter2"
        assert app.extensions["splent_config_trace"]["TOKEN"]["secret"] is True
        assert app.extensions[runtime.PARAMS_KEY].secrets() == {"TOKEN"}


class TestSnapshot:
    def test_a_built_image_reads_the_schema_from_the_snapshot(self, ws, monkeypatch):
        import json

        ws.add_feature("media")
        ws.write_product(["media"], 'UPLOAD = "20M"\n')
        # The image ships no feature pyproject.toml: only the snapshot.
        (ws.root / ".cache" / f"{ws.name('media')}@v1.0.0" / "pyproject.toml").unlink()
        snapshot = {
            "format": 1,
            "features": {
                ws.name("media"): {
                    "entry": f"{ORG}/{ws.name('media')}@v1.0.0",
                    "config_schema": {
                        "UPLOAD": {"type": "size", "bind": "deploy", "default": 1024}
                    },
                }
            },
        }
        (ws.product / "splent.contracts.json").write_text(json.dumps(snapshot))
        app = boot()
        assert app.config["UPLOAD"] == 20 * 1024**2


class TestParam:
    def test_param_reads_the_resolved_value(self, ws):
        ws.add_feature("media", tables=MEDIA)
        ws.write_product(["media"], 'UPLOAD = "20M"\n')
        app = boot()
        with app.app_context():
            assert param(ws.short("media"), "UPLOAD") == 20 * 1024**2
            assert param(ws.name("media"), "GALLERY") is True

    def test_a_key_the_feature_does_not_declare(self, ws):
        ws.add_feature("media", tables=MEDIA)
        ws.write_product(["media"])
        app = boot()
        with (
            app.app_context(),
            pytest.raises(LookupError, match="declares no parameter"),
        ):
            param(ws.short("media"), "GALERY")

    def test_in_a_template(self, ws):
        ws.add_feature("media", tables=MEDIA)
        ws.write_product(["media"], "GALLERY = false\n")
        app = boot()
        JinjaManager(app)
        with app.test_request_context():
            text = render_template_string(
                "{{ param('%s', 'GALLERY') }}" % ws.short("media")
            )
        assert text == "False"

    def test_the_panel_wins_for_a_runtime_key(self, ws, monkeypatch):
        ws.add_feature(
            "media",
            tables=MEDIA,
            init_body="""
            from splent_framework.settings.settings_schema import register_settings

            register_settings("%s", "Media")
            """
            % ws.short("media"),
        )
        ws.write_product(["media"])
        app = boot()
        (field,) = settings_schema.get_schema(ws.short("media"))["fields"]
        assert field["key"] == "gallery"
        assert field["env"] == "GALLERY"
        assert field["label"] == "Public gallery"
        stored = {settings_schema.setting_key(ws.short("media"), "gallery"): "0"}
        monkeypatch.setattr(settings_schema, "_stored_values", lambda: stored)
        with app.app_context():
            assert param(ws.short("media"), "GALLERY") is False
            # The deploy key has no panel field: the panel cannot touch it.
            assert param(ws.short("media"), "UPLOAD") == 100 * 1024**2

    def test_a_panel_value_of_the_wrong_type_is_logged_and_passed_over(
        self, ws, monkeypatch, caplog
    ):
        ws.add_feature(
            "media",
            tables=MEDIA,
            init_body="""
            from splent_framework.settings.settings_schema import register_settings

            register_settings("%s", "Media")
            """
            % ws.short("media"),
        )
        ws.write_product(["media"])
        app = boot()
        stored = {settings_schema.setting_key(ws.short("media"), "gallery"): "maybe"}
        monkeypatch.setattr(settings_schema, "_stored_values", lambda: stored)
        with app.app_context(), caplog.at_level(logging.WARNING):
            assert param(ws.short("media"), "GALLERY") is True
        assert "maybe" in caplog.text

    def test_a_value_an_editor_of_its_own_stored_is_read(self, ws, monkeypatch):
        """The theme's Appearance editor stores SITE_NAME through
        SettingsService as site_name, and registers no schema: param() did
        not see it, and kept the boot's value."""
        ws.add_feature("theme", tables=THEME)
        ws.write_product(["theme"], 'SITE_NAME = "acmehub"\n')
        app = boot()
        stored = {"site_name": "My hub", "site_logo_size": "64"}
        monkeypatch.setattr(settings_schema, "_stored_values", lambda: stored)
        with app.app_context():
            assert param(ws.short("theme"), "SITE_NAME") == "My hub"
            assert param(ws.short("theme"), "SITE_LOGO_SIZE") == 64
            # A key the editor never stored is the boot's.
            assert param(ws.short("theme"), "SITE_BRAND_MODE") == "both"

    def test_nothing_stored_is_the_boots_value(self, ws, monkeypatch):
        ws.add_feature("theme", tables=THEME)
        ws.write_product(["theme"], 'SITE_NAME = "acmehub"\n')
        app = boot()
        monkeypatch.setattr(
            settings_schema, "_stored_values", lambda: {"site_name": ""}
        )
        with app.app_context():
            assert param(ws.short("theme"), "SITE_NAME") == "acmehub"

    def test_only_a_runtime_key_reads_what_an_editor_stored(self, ws, monkeypatch):
        ws.add_feature("theme", tables=THEME)
        ws.write_product(["theme"])
        app = boot()
        stored = {"theme_tokens": '{"primary": "#000000"}'}
        monkeypatch.setattr(settings_schema, "_stored_values", lambda: stored)
        with app.app_context():
            assert param(ws.short("theme"), "THEME_TOKENS") == {}

    def test_the_panels_field_is_asked_before_the_key(self, ws, monkeypatch):
        """With a schema registered too, the panel stores the field under
        <feature>_<field>; that one decides."""
        ws.add_feature(
            "media",
            tables=MEDIA,
            init_body="""
            from splent_framework.settings.settings_schema import register_settings

            register_settings("%s", "Media")
            """
            % ws.short("media"),
        )
        ws.write_product(["media"])
        app = boot()
        panel = settings_schema.setting_key(ws.short("media"), "gallery")
        assert runtime.stored_keys(
            runtime.current_registry().lookup(ws.short("media"), "GALLERY")
        ) == [panel, "gallery"]
        stored = {panel: "0", "gallery": "1"}
        monkeypatch.setattr(settings_schema, "_stored_values", lambda: stored)
        with app.app_context():
            assert param(ws.short("media"), "GALLERY") is False
        monkeypatch.setattr(settings_schema, "_stored_values", lambda: {"gallery": "0"})
        with app.app_context():
            assert param(ws.short("media"), "GALLERY") is False

    def test_a_key_with_its_features_prefix_is_one_key(self, ws):
        """MEDIA_PUBLIC_GALLERY of media: the panel's field is
        public_gallery, stored as media_public_gallery, the key in small
        letters, so both ways of storing meet."""
        from splent_framework.params.schema import Param

        gallery = Param(
            feature="splent_feature_media",
            key="MEDIA_PUBLIC_GALLERY",
            type="bool",
            bind="runtime",
        )
        settings_schema.register_settings(
            "media",
            "Media",
            [{"key": "public_gallery", "type": "bool", "env": "MEDIA_PUBLIC_GALLERY"}],
        )
        assert runtime.stored_keys(gallery) == ["media_public_gallery"]

    def test_register_settings_without_runtime_parameters(self, ws):
        ws.add_feature(
            "plain",
            init_body="""
            from splent_framework.settings.settings_schema import register_settings

            register_settings("plain", "Plain")
            """,
        )
        ws.write_product(["plain"])
        with pytest.raises(FeatureError, match="declares no bind"):
            boot()


class TestCast:
    def test_an_unreadable_int_is_said(self, caplog):
        field = {"key": "count", "type": "int", "default": "4", "env": "COUNT"}
        with caplog.at_level(logging.WARNING):
            assert settings_schema._cast(field, "four") == 4
        assert "COUNT" in caplog.text and "'four'" in caplog.text

    def test_an_unreadable_bool_keeps_its_old_answer_and_is_said(self, caplog):
        field = {"key": "on", "type": "bool", "default": "1"}
        with caplog.at_level(logging.WARNING):
            assert settings_schema._cast(field, "maybe") is False
        assert "maybe" in caplog.text

    def test_a_readable_value_is_not_said(self, caplog):
        with caplog.at_level(logging.WARNING):
            settings_schema._cast({"key": "n", "type": "int", "default": 1}, "2")
            settings_schema._cast({"key": "b", "type": "bool", "default": None}, None)
        assert caplog.text == ""


class TestTheWordsOfTheProduct:
    def _write(self, ws, wording):
        ws.add_feature("media", tables=MEDIA)
        ws.write_product(["media"])
        path = ws.product / "pyproject.toml"
        path.write_text(path.read_text() + f"\n[tool.splent.wording]\n{wording}\n")

    def test_they_are_read_at_boot(self, ws):
        self._write(ws, '"Sent" = { es = "Entregada" }')
        assert boot().extensions["splent_wording"] == {"Sent": {"es": "Entregada"}}

    def test_a_wrong_one_stops_the_boot(self, ws):
        self._write(ws, '"Sent" = 3')
        with pytest.raises(FeatureError, match="wording.*\n.*Sent"):
            boot()
