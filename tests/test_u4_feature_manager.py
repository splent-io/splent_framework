"""
FeatureManager.register_features against a real (temporary) workspace.

Every test builds a product under tmp_path with fake features linked into
``<product>/features/<org>/<name>@<version>``, the way product:derive lays
them out, and boots a bare Flask app through register_features.

Covers:
  P14-13  register_features end to end: SPLENT_APP, missing pyproject,
          SPLENT_ENV list selection, refinement validation, template
          overrides, registries cleared before loading.
  P14-06  lifecycle: 'active' is written only after the whole boot succeeds,
          and only for features that reached 'migrated' (or ship no
          migrations).
  P14-23  a malformed feature pyproject.toml is a FeatureError naming the
          feature and the file.
  P16-10  a malformed refinement declaration is reported in
          'Refinement validation failed:' with the feature and key path.

The CLI lifecycle module is replaced by an in-memory fake so no manifest is
written anywhere; one test uses the real CLI against a manifest in tmp_path.
"""

import os
import sys
import types
import uuid

import pytest
from flask import Flask

from splent_framework.managers.feature_manager import FeatureError, FeatureManager
from splent_framework.refinement.registry import (
    RefinementEntry,
    clear_registry,
    get_registry,
)

ORG = "u4test-org"
ORG_SAFE = "u4test_org"


# ---------------------------------------------------------------------------
# Workspace builders
# ---------------------------------------------------------------------------


def toml_list(items) -> str:
    return "[" + ", ".join(f'"{i}"' for i in items) + "]"


class Workspace:
    def __init__(self, root, monkeypatch, app="u4_app"):
        self.root = root
        self.app_name = app
        self.product = root / app
        self.product.mkdir()
        (self.product / "features").mkdir()
        self.suffix = uuid.uuid4().hex[:8]
        monkeypatch.setenv("WORKING_DIR", str(root))
        monkeypatch.setenv("SPLENT_APP", app)
        monkeypatch.delenv("SPLENT_ENV", raising=False)

    def name(self, short: str) -> str:
        """Unique package name, so sys.modules never mixes two tests."""
        return f"splent_feature_{short}{self.suffix}"

    def blueprint(self, short: str) -> str:
        return f"{short}{self.suffix}"

    def entry(self, short: str, version="v1.0.0") -> str:
        name = self.name(short)
        return f"{ORG}/{name}@{version}" if version else f"{ORG}/{name}"

    def write_product(self, features, features_dev=(), features_prod=()):
        text = f'[project]\nname = "{self.app_name}"\nversion = "1.0.0"\n\n'
        text += "[tool.splent]\n"
        text += f"features = {toml_list(features)}\n"
        if features_dev:
            text += f"features_dev = {toml_list(features_dev)}\n"
        if features_prod:
            text += f"features_prod = {toml_list(features_prod)}\n"
        (self.product / "pyproject.toml").write_text(text)

    def add_feature(
        self,
        short: str,
        *,
        version="v1.0.0",
        contract="",
        init_body="pass",
        templates=None,
        migrations=False,
        pyproject_text=None,
    ):
        """Create a feature under .cache and link it into the product."""
        name = self.name(short)
        dirname = f"{name}@{version}" if version else name
        root = self.root / ".cache" / dirname
        pkg = root / "src" / ORG_SAFE / name
        pkg.mkdir(parents=True)
        bp = self.blueprint(short)
        (pkg / "__init__.py").write_text(
            "from flask import Blueprint\n\n"
            f'{short}_bp = Blueprint("{bp}", __name__, template_folder="templates")\n\n\n'
            "def init_feature(app):\n"
            f"    {init_body}\n"
        )
        for path, body in (templates or {}).items():
            target = pkg / "templates" / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(body)
        if migrations:
            (pkg / "migrations").mkdir()
        if pyproject_text is None:
            pyproject_text = f'[project]\nname = "{name}"\nversion = "1.0.0"\n'
            if contract:
                pyproject_text += "\n" + contract
        (root / "pyproject.toml").write_text(pyproject_text)
        link_dir = self.product / "features" / ORG_SAFE
        link_dir.mkdir(parents=True, exist_ok=True)
        os.symlink(root, link_dir / dirname)
        return root


@pytest.fixture
def isolated_imports():
    """Restore sys.path and drop the fake feature modules after each test."""
    saved_path = list(sys.path)
    yield
    sys.path[:] = saved_path
    for mod in [m for m in sys.modules if m == ORG_SAFE or m.startswith(ORG_SAFE)]:
        del sys.modules[mod]
    clear_registry()


@pytest.fixture
def ws(tmp_path, monkeypatch, isolated_imports, fake_lifecycle):
    return Workspace(tmp_path, monkeypatch)


@pytest.fixture
def app():
    app = Flask(__name__)
    app.config["TESTING"] = True
    return app


# ---------------------------------------------------------------------------
# In-memory stand-in for splent_cli.utils.lifecycle / manifest
# ---------------------------------------------------------------------------


class FakeLifecycle:
    STATES = ["declared", "installed", "migrated", "active"]

    def __init__(self):
        self.states: dict[str, str] = {}
        self.advanced: list[tuple[str, str]] = []

    @staticmethod
    def key_for(entry: str) -> str:
        org, _, rest = entry.partition("/")
        return f"{org.replace('-', '_').replace('.', '_')}/{rest}"

    def resolve_feature_key_from_entry(self, entry):
        org, _, rest = entry.partition("/")
        name, _, version = rest.partition("@")
        return (
            self.key_for(entry),
            org.replace("-", "_"),
            name,
            version or None,
        )

    def state_rank(self, state):
        if state is None:
            return -1
        return self.STATES.index(state) if state in self.STATES else -1

    def get_feature_state(self, product_path, key):
        return self.states.get(key)

    def advance_state(self, product_path, product_name, key, *, to, **kwargs):
        self.advanced.append((key, to))
        self.states[key] = to


@pytest.fixture
def fake_lifecycle(monkeypatch):
    fake = FakeLifecycle()
    lifecycle = types.ModuleType("splent_cli.utils.lifecycle")
    lifecycle.advance_state = fake.advance_state
    lifecycle.resolve_feature_key_from_entry = fake.resolve_feature_key_from_entry
    lifecycle.state_rank = fake.state_rank
    manifest = types.ModuleType("splent_cli.utils.manifest")
    manifest.get_feature_state = fake.get_feature_state
    monkeypatch.setitem(sys.modules, "splent_cli.utils.lifecycle", lifecycle)
    monkeypatch.setitem(sys.modules, "splent_cli.utils.manifest", manifest)
    return fake


# ---------------------------------------------------------------------------
# P14-13: register_features end to end
# ---------------------------------------------------------------------------


class TestRegisterFeatures:
    def test_requires_splent_app(self, ws, app, monkeypatch):
        monkeypatch.delenv("SPLENT_APP")
        with pytest.raises(FeatureError, match="SPLENT_APP not set"):
            FeatureManager(app, strict=False).register_features()

    def test_missing_product_pyproject_raises_feature_error(self, ws, app):
        with pytest.raises(FeatureError, match="pyproject.toml not found"):
            FeatureManager(app, strict=False).register_features()

    def test_loads_base_features_in_order(self, ws, app):
        ws.add_feature("alpha")
        ws.add_feature("beta")
        ws.write_product([ws.entry("alpha"), ws.entry("beta")])
        FeatureManager(app, strict=False).register_features()
        assert list(app.blueprints) == [ws.blueprint("alpha"), ws.blueprint("beta")]

    def test_splent_env_dev_adds_features_dev_only(self, ws, app, monkeypatch):
        ws.add_feature("base")
        ws.add_feature("devonly")
        # features_prod names a feature that does not exist: loading it fails.
        ws.write_product(
            [ws.entry("base")],
            features_dev=[ws.entry("devonly")],
            features_prod=[ws.entry("prodonly")],
        )
        monkeypatch.setenv("SPLENT_ENV", "dev")
        FeatureManager(app, strict=False).register_features()
        assert set(app.blueprints) == {ws.blueprint("base"), ws.blueprint("devonly")}

    def test_splent_env_production_alias_selects_features_prod(
        self, ws, app, monkeypatch
    ):
        ws.add_feature("base")
        ws.add_feature("prodonly")
        ws.write_product(
            [ws.entry("base")],
            features_dev=[ws.entry("devonly")],
            features_prod=[ws.entry("prodonly")],
        )
        monkeypatch.setenv("SPLENT_ENV", "production")
        FeatureManager(app, strict=False).register_features()
        assert set(app.blueprints) == {
            ws.blueprint("base"),
            ws.blueprint("prodonly"),
        }

    def test_without_splent_env_loads_base_only(self, ws, app):
        ws.add_feature("base")
        ws.write_product(
            [ws.entry("base")],
            features_dev=[ws.entry("devonly")],
            features_prod=[ws.entry("prodonly")],
        )
        FeatureManager(app, strict=False).register_features()
        assert list(app.blueprints) == [ws.blueprint("base")]

    def test_invalid_refinement_refuses_to_start(self, ws, app):
        base = ws.name("base")
        ws.add_feature("base", contract="[tool.splent.contract.extensible]\n")
        ws.add_feature(
            "refiner",
            contract=(
                "[tool.splent.refinement]\n"
                f'refines = "{base}"\n'
                "[[tool.splent.refinement.overrides.templates]]\n"
                'target = "base/list.html"\n'
            ),
        )
        ws.write_product([ws.entry("base"), ws.entry("refiner")])
        with pytest.raises(FeatureError) as exc_info:
            FeatureManager(app, strict=False).register_features()
        msg = str(exc_info.value)
        assert msg.startswith("Refinement validation failed:")
        assert f"{ws.name('refiner')}: overrides template 'base/list.html'" in msg
        # Validation runs before any feature loads.
        assert app.blueprints == {}

    def test_template_override_prepends_refiner_folder(self, ws, app):
        base = ws.name("base")
        target = f"{ws.blueprint('base')}/list.html"
        ws.add_feature(
            "base",
            contract=(f'[tool.splent.contract.extensible]\ntemplates = ["{target}"]\n'),
            templates={target: "BASE"},
        )
        ws.add_feature(
            "refiner",
            contract=(
                "[tool.splent.refinement]\n"
                f'refines = "{base}"\n'
                "[[tool.splent.refinement.overrides.templates]]\n"
                f'target = "{target}"\n'
            ),
            templates={target: "REFINED"},
        )
        ws.write_product([ws.entry("base"), ws.entry("refiner")])
        FeatureManager(app, strict=False).register_features()

        entries = get_registry().all_entries()
        assert [(e.category, e.target, e.refiner) for e in entries] == [
            ("template", target, ws.name("refiner"))
        ]
        assert entries[0].refiner_import == f"{ORG_SAFE}.{ws.name('refiner')}"
        assert app.jinja_env.get_template(target).render() == "REFINED"

    def test_registries_are_cleared_before_loading(self, ws, app):
        from splent_framework.assets.asset_registry import get_assets, register_asset
        from splent_framework.nav.nav_registry import get_nav_items, register_nav_item
        from splent_framework.services import file_access

        register_nav_item("stale", "Stale", "/stale")
        register_asset("css", "stale.assets", filename="stale.css")
        file_access.register_file_access_resolver("stale", lambda item, user: True)
        get_registry().register(
            RefinementEntry(
                refiner="stale_r", base="stale_b", category="template", target="t"
            )
        )

        ws.add_feature("base")
        ws.write_product([ws.entry("base")])
        FeatureManager(app, strict=False).register_features()

        assert get_nav_items() == []
        assert get_assets("css") == []
        assert "stale" not in file_access._resolvers
        assert get_registry().all_entries() == []

    def test_menus_are_cleared_before_loading(self, ws, app):
        from splent_framework.nav.menu_registry import (
            get_menu_items,
            get_menu_sections,
            get_user_menu_items,
            register_menu_item,
            register_menu_section,
            register_user_menu_item,
        )

        register_menu_item("stale", "Stale", href="/stale")
        register_user_menu_item("stale", "Stale", href="/stale")
        register_menu_section("stale", "Stale", 1)

        ws.add_feature("base")
        ws.write_product([ws.entry("base")])
        FeatureManager(app, strict=False).register_features()

        assert get_menu_items() == []
        assert get_user_menu_items() == []
        assert "stale" not in [s.key for s in get_menu_sections()]

    def test_register_features_runs_once(self, ws, app):
        ws.add_feature("base")
        ws.write_product([ws.entry("base")])
        manager = FeatureManager(app, strict=False)
        manager.register_features()
        manager.register_features()
        assert list(app.blueprints) == [ws.blueprint("base")]


# ---------------------------------------------------------------------------
# P14-23 / P16-10: malformed declarations name the feature
# ---------------------------------------------------------------------------


class TestMalformedDeclarations:
    def test_malformed_feature_pyproject_raises_feature_error(self, ws, app):
        ws.add_feature("broken", pyproject_text="[project\nname = ")
        ws.write_product([ws.entry("broken")])
        with pytest.raises(FeatureError) as exc_info:
            FeatureManager(app, strict=False).register_features()
        msg = str(exc_info.value)
        link = ws.product / "features" / ORG_SAFE / f"{ws.name('broken')}@v1.0.0"
        assert ws.name("broken") in msg
        assert str(link / "pyproject.toml") in msg
        assert "Invalid TOML" in msg

    def test_malformed_refinement_is_reported_not_raised(self, ws, app):
        base = ws.name("base")
        ws.add_feature("base", contract="[tool.splent.contract.extensible]\n")
        ws.add_feature(
            "refiner",
            contract=(
                "[tool.splent.refinement]\n"
                f'refines = "{base}"\n'
                "[[tool.splent.refinement.extends.models]]\n"
                'target = "User"\n'
            ),
        )
        ws.write_product([ws.entry("base"), ws.entry("refiner")])
        with pytest.raises(FeatureError) as exc_info:
            FeatureManager(app, strict=False).register_features()
        msg = str(exc_info.value)
        assert msg.startswith("Refinement validation failed:")
        assert (
            f'{ws.name("refiner")}: refinement.extends.models[0] is missing "mixin"'
            in msg
        )

    def test_malformed_extensible_contract_is_reported(self, ws, app):
        ws.add_feature(
            "base",
            contract='[tool.splent.contract.extensible]\ntemplates = "a.html"\n',
        )
        ws.write_product([ws.entry("base")])
        with pytest.raises(FeatureError) as exc_info:
            FeatureManager(app, strict=False).register_features()
        assert (
            f"{ws.name('base')}: contract.extensible.templates must be a list, got str"
            in str(exc_info.value)
        )


# ---------------------------------------------------------------------------
# [tool.splent.layout.menu]: the product hides and orders menu entries
# ---------------------------------------------------------------------------


class TestLayoutMenu:
    def _write(self, ws, table: str):
        ws.add_feature("base")
        ws.write_product([ws.entry("base")])
        path = ws.product / "pyproject.toml"
        path.write_text(path.read_text() + "\n" + table)

    def test_the_table_reaches_the_app_config(self, ws, app):
        self._write(
            ws,
            "[tool.splent.layout.menu]\n"
            'hide = ["explore", " zenodo "]\n'
            "order = { datasets = 10 }\n",
        )
        FeatureManager(app, strict=False).register_features()
        assert app.config["SPLENT_LAYOUT_MENU"] == {
            "hide": ["explore", "zenodo"],
            "order": {"datasets": 10},
        }
        trace = app.extensions["splent_config_trace"]["SPLENT_LAYOUT_MENU"]
        assert trace["action"] == "set"
        assert "[tool.splent.layout.menu]" in trace["source"]

    def test_without_the_table_the_config_is_untouched(self, ws, app):
        self._write(ws, '[tool.splent.layout]\nhooks = ["layout.scripts"]\n')
        FeatureManager(app, strict=False).register_features()
        assert "SPLENT_LAYOUT_MENU" not in app.config
        assert "SPLENT_LAYOUT_MENU" not in app.extensions.get("splent_config_trace", {})

    def test_the_table_wins_over_a_value_from_config_py(self, ws, app):
        app.config["SPLENT_LAYOUT_MENU"] = {"hide": ["from_config"]}
        self._write(ws, '[tool.splent.layout.menu]\nhide = ["from_pyproject"]\n')
        FeatureManager(app, strict=False).register_features()
        assert app.config["SPLENT_LAYOUT_MENU"]["hide"] == ["from_pyproject"]

    def test_a_malformed_table_stops_the_boot(self, ws, app):
        self._write(ws, '[tool.splent.layout.menu]\nhide = "explore"\n')
        with pytest.raises(FeatureError) as exc_info:
            FeatureManager(app, strict=False).register_features()
        msg = str(exc_info.value)
        assert "[tool.splent.layout.menu]" in msg
        assert str(ws.product / "pyproject.toml") in msg
        assert "hide must be a list" in msg

    def test_unknown_keys_once_the_features_loaded(self, ws, app):
        from splent_framework.nav.menu_registry import unknown_menu_keys

        ws.add_feature(
            "menus",
            init_body=(
                "from splent_framework.nav.menu_registry import register_menu_item; "
                'register_menu_item("explore", "Explore", href="/explore")'
            ),
        )
        ws.write_product([ws.entry("menus")])
        path = ws.product / "pyproject.toml"
        path.write_text(
            path.read_text()
            + '\n[tool.splent.layout.menu]\nhide = ["explore", "typo"]\n'
        )
        FeatureManager(app, strict=False).register_features()
        assert unknown_menu_keys(app) == ["typo"]


# ---------------------------------------------------------------------------
# P14-06: lifecycle state written after a successful boot, from 'migrated'
# ---------------------------------------------------------------------------


class TestLifecycleAdvance:
    def test_failed_boot_does_not_mark_earlier_features_active(
        self, ws, app, fake_lifecycle
    ):
        ws.add_feature("first")
        ws.add_feature("second", init_body='raise RuntimeError("boom")')
        ws.write_product([ws.entry("first"), ws.entry("second")])
        with pytest.raises(FeatureError, match="boom"):
            FeatureManager(app, strict=False).register_features()
        assert fake_lifecycle.advanced == []

    def test_installed_feature_with_migrations_is_not_advanced(
        self, ws, app, fake_lifecycle
    ):
        ws.add_feature("withmig", migrations=True)
        ws.write_product([ws.entry("withmig")])
        key = FakeLifecycle.key_for(ws.entry("withmig"))
        fake_lifecycle.states[key] = "installed"
        FeatureManager(app, strict=False).register_features()
        assert fake_lifecycle.advanced == []
        assert fake_lifecycle.states[key] == "installed"

    def test_untracked_feature_with_migrations_is_not_advanced(
        self, ws, app, fake_lifecycle
    ):
        ws.add_feature("withmig", migrations=True)
        ws.write_product([ws.entry("withmig")])
        FeatureManager(app, strict=False).register_features()
        assert fake_lifecycle.advanced == []

    def test_migrated_feature_becomes_active(self, ws, app, fake_lifecycle):
        ws.add_feature("withmig", migrations=True)
        ws.write_product([ws.entry("withmig")])
        key = FakeLifecycle.key_for(ws.entry("withmig"))
        fake_lifecycle.states[key] = "migrated"
        FeatureManager(app, strict=False).register_features()
        assert fake_lifecycle.advanced == [(key, "active")]

    def test_feature_without_migrations_becomes_active_from_installed(
        self, ws, app, fake_lifecycle
    ):
        ws.add_feature("nomig")
        ws.write_product([ws.entry("nomig")])
        key = FakeLifecycle.key_for(ws.entry("nomig"))
        fake_lifecycle.states[key] = "installed"
        FeatureManager(app, strict=False).register_features()
        assert fake_lifecycle.advanced == [(key, "active")]

    def test_failed_template_override_marks_nothing_active(
        self, ws, app, fake_lifecycle, monkeypatch
    ):
        ws.add_feature("nomig")
        ws.write_product([ws.entry("nomig")])

        def boom(self, registry):
            raise FeatureError("override failed")

        monkeypatch.setattr(FeatureManager, "_apply_template_overrides", boom)
        with pytest.raises(FeatureError, match="override failed"):
            FeatureManager(app, strict=False).register_features()
        assert fake_lifecycle.advanced == []

    def test_without_cli_installed_boot_still_succeeds(self, ws, app, monkeypatch):
        monkeypatch.setitem(sys.modules, "splent_cli.utils.lifecycle", None)
        ws.add_feature("nomig")
        ws.write_product([ws.entry("nomig")])
        FeatureManager(app, strict=False).register_features()
        assert list(app.blueprints) == [ws.blueprint("nomig")]


class TestLifecycleWithRealCli:
    """Same rule through the real CLI manifest, written under tmp_path."""

    def test_only_migrated_or_migrationless_features_become_active(
        self, tmp_path, monkeypatch, isolated_imports, app
    ):
        pytest.importorskip("splent_cli.utils.lifecycle")
        from splent_cli.utils.lifecycle import resolve_feature_key_from_entry
        from splent_cli.utils.manifest import get_feature_state, set_feature_state

        ws = Workspace(tmp_path, monkeypatch)
        ws.add_feature("pending", migrations=True)
        ws.add_feature("done", migrations=True)
        ws.add_feature("light")
        entries = [ws.entry("pending"), ws.entry("done"), ws.entry("light")]
        ws.write_product(entries)
        product = str(ws.product)
        keys = {}
        for entry, state in zip(entries, ["installed", "migrated", "installed"]):
            key, ns, name, version = resolve_feature_key_from_entry(entry)
            keys[entry] = key
            set_feature_state(
                product,
                ws.app_name,
                key,
                state,
                namespace=ns,
                name=name,
                version=version,
                mode="pinned",
            )

        FeatureManager(app, strict=False).register_features()

        assert get_feature_state(product, keys[entries[0]]) == "installed"
        assert get_feature_state(product, keys[entries[1]]) == "active"
        assert get_feature_state(product, keys[entries[2]]) == "active"
