"""Refinement checks at boot (FeatureManager.register_features).

Every test builds a product under tmp_path with fake features linked into
``<product>/features/<org>/<name>@<version>``, the way product:derive lays
them out, and boots a bare Flask app through register_features.

Regression tests for the refinement study (refine_study/):

  e10_startup_validation
      Declared duplicate overrides stopped the start; everything else (the
      same column, a method over the base's, a stray template) went through.
  e8_load_order
      A refiner listed before its base loaded first.

Now the boot builds facts from the selected features (registry, imported
mixin classes, base model classes, template folders) and runs the shared
conflict rules before any mixin is applied, in strict and lenient mode
alike; the load order follows ``refines``; declared hook overrides are
applied (or warned about) once every feature has loaded.
"""

import logging
import os
import sys
import textwrap
import uuid

import pytest
from flask import Flask
from flask_sqlalchemy import SQLAlchemy

import splent_framework.db as framework_db
from splent_framework.hooks import template_hooks
from splent_framework.managers.feature_manager import FeatureError, FeatureManager
from splent_framework.refinement import conflicts, model_extender
from splent_framework.refinement.conflicts import MixinAttribute
from splent_framework.refinement.registry import clear_registry, get_registry
from splent_framework.services.service_locator import get_service_class

ORG = "rbtest-org"
ORG_SAFE = "rbtest_org"
LOGGER = "splent_framework.managers.feature_manager"


def toml_list(items) -> str:
    return "[" + ", ".join(f'"{i}"' for i in items) + "]"


class Workspace:
    def __init__(self, root, monkeypatch, app="rb_app"):
        self.root = root
        self.app_name = app
        self.product = root / app
        (self.product / "features").mkdir(parents=True)
        self.suffix = uuid.uuid4().hex[:8]
        monkeypatch.setenv("WORKING_DIR", str(root))
        monkeypatch.setenv("SPLENT_APP", app)
        monkeypatch.delenv("SPLENT_ENV", raising=False)

    def name(self, short: str) -> str:
        return f"splent_feature_{short}{self.suffix}"

    def import_name(self, short: str) -> str:
        return f"{ORG_SAFE}.{self.name(short)}"

    def table(self, short: str) -> str:
        return f"{short}_{self.suffix}"

    def entry(self, short: str) -> str:
        return f"{ORG}/{self.name(short)}@v1.0.0"

    def write_product(self, features, uvl=None):
        text = f'[project]\nname = "{self.app_name}"\nversion = "1.0.0"\n\n'
        text += f"[tool.splent]\nfeatures = {toml_list(features)}\n"
        if uvl is not None:
            (self.product / "uvl").mkdir(exist_ok=True)
            (self.product / "uvl" / "model.uvl").write_text(uvl)
            text += '\n[tool.splent.uvl]\nfile = "model.uvl"\n'
        (self.product / "pyproject.toml").write_text(text)

    def add_feature(
        self, short, *, contract="", init_body="pass", templates=None, files=None
    ):
        name = self.name(short)
        root = self.root / ".cache" / f"{name}@v1.0.0"
        pkg = root / "src" / ORG_SAFE / name
        pkg.mkdir(parents=True)
        (pkg / "__init__.py").write_text(
            "from flask import Blueprint\n\n"
            f'{short}_bp = Blueprint("{short}{self.suffix}", __name__, '
            'template_folder="templates")\n\n\n'
            "def init_feature(app):\n"
            + textwrap.indent(textwrap.dedent(init_body), "    ")
        )
        # Strict mode wants config.inject_config in every feature.
        (pkg / "config.py").write_text("def inject_config(app):\n    pass\n")
        for path, body in (templates or {}).items():
            target = pkg / "templates" / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(body)
        for filename, body in (files or {}).items():
            (pkg / filename).write_text(textwrap.dedent(body))
        text = f'[project]\nname = "{name}"\nversion = "1.0.0"\n'
        if contract:
            text += "\n" + textwrap.dedent(contract)
        (root / "pyproject.toml").write_text(text)
        link_dir = self.product / "features" / ORG_SAFE
        link_dir.mkdir(parents=True, exist_ok=True)
        os.symlink(root, link_dir / f"{name}@v1.0.0")
        return root

    # -- contracts -------------------------------------------------------

    def extensible(self, *, models=(), templates=(), services=(), hooks=()):
        return (
            "[tool.splent.contract.extensible]\n"
            f"models = {toml_list(models)}\n"
            f"templates = {toml_list(templates)}\n"
            f"services = {toml_list(services)}\n"
            f"hooks = {toml_list(hooks)}\n"
        )

    def refinement(self, base, *, models=None, templates=(), services=(), hooks=()):
        text = f'[tool.splent.refinement]\nrefines = "{self.name(base)}"\n'
        if models:
            items = ", ".join(
                f'{{ target = "{t}", mixin = "{m}" }}' for t, m in models.items()
            )
            text += f"[tool.splent.refinement.extends]\nmodels = [{items}]\n"
        parts = []
        for key, targets in (
            ("templates", templates),
            ("services", services),
            ("hooks", hooks),
        ):
            if targets:
                items = ", ".join(f'{{ target = "{t}" }}' for t in targets)
                parts.append(f"{key} = [{items}]")
        if parts:
            text += "[tool.splent.refinement.overrides]\n" + "\n".join(parts) + "\n"
        return text


@pytest.fixture
def fresh_db(monkeypatch):
    """Feature models declared on a db of their own, never the global one."""
    fresh = SQLAlchemy()
    monkeypatch.setattr(framework_db, "db", fresh)
    monkeypatch.setattr(model_extender, "db", fresh)
    return fresh


@pytest.fixture
def ws(tmp_path, monkeypatch, fresh_db):
    saved_path = list(sys.path)
    saved_hooks = {k: list(v) for k, v in template_hooks._hooks.items()}
    monkeypatch.setitem(sys.modules, "splent_cli.utils.lifecycle", None)
    template_hooks.clear_hooks()
    clear_registry()
    yield Workspace(tmp_path, monkeypatch)
    sys.path[:] = saved_path
    for mod in [m for m in sys.modules if m.split(".")[0] == ORG_SAFE]:
        del sys.modules[mod]
    clear_registry()
    template_hooks.clear_hooks()
    template_hooks._hooks.update(saved_hooks)


def boot(strict=False):
    app = Flask("rb_boot")
    app.config["TESTING"] = True
    FeatureManager(app, strict=strict).register_features()
    return app


BASE_MODELS = """
from splent_framework.db import db


class Thing(db.Model):
    __tablename__ = "{table}"
    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(50))

    def display_name(self):
        return "base"
"""


def base_with_model(ws, **extra):
    ws.add_feature(
        "base",
        contract=ws.extensible(models=["Thing"], **extra),
        files={"models.py": BASE_MODELS.format(table=ws.table("thing"))},
    )


def thing(ws):
    return sys.modules[ws.import_name("base") + ".models"].Thing


# ---------------------------------------------------------------------------
# Model conflicts found before any mixin is applied
# ---------------------------------------------------------------------------


class TestModelConflicts:
    @pytest.mark.parametrize("strict", [False, True])
    def test_the_same_column_from_two_refiners_stops_the_start(self, ws, strict):
        base_with_model(ws)
        for short, kind in (("twofa", "db.String(10)"), ("audit", "db.Integer")):
            ws.add_feature(
                short,
                contract=ws.refinement("base", models={"Thing": "Mixin"}),
                files={
                    "models.py": (
                        "from splent_framework.db import db\n\n\n"
                        "class Mixin:\n"
                        f"    status = db.Column({kind})\n"
                        f"    only_{short} = db.Column(db.Integer)\n"
                    )
                },
            )
        ws.write_product([ws.entry("base"), ws.entry("twofa"), ws.entry("audit")])

        with pytest.raises(FeatureError) as raised:
            boot(strict)

        expected = conflicts.attribute_twice(
            "Thing",
            "status",
            ws.name("base"),
            ws.name("twofa"),
            ws.name("audit"),
        )
        assert str(raised.value) == conflicts.format_conflicts([expected])
        # Checked before any mixin was applied.
        columns = set(thing(ws).__table__.c.keys())
        assert columns == {"id", "email"}

    def test_every_conflict_is_listed_at_once(self, ws):
        base_with_model(ws)
        ws.add_feature(
            "twofa",
            contract=ws.refinement("base", models={"Thing": "Mixin"}),
            files={
                "models.py": """
                from splent_framework.db import db


                class Mixin:
                    email = db.Column(db.String(10))

                    def display_name(self):
                        return "twofa"
                """
            },
        )
        ws.write_product([ws.entry("base"), ws.entry("twofa")])

        with pytest.raises(FeatureError) as raised:
            boot()

        base, twofa = ws.name("base"), ws.name("twofa")
        assert str(raised.value) == conflicts.format_conflicts(
            [
                conflicts.shadows_base(
                    twofa, base, "Thing", "display_name", MixinAttribute("method")
                ),
                conflicts.shadows_base(
                    twofa, base, "Thing", "email", MixinAttribute("column")
                ),
            ]
        )

    def test_a_marked_method_replaces_the_base_one(self, ws):
        base_with_model(ws)
        ws.add_feature(
            "twofa",
            contract=ws.refinement("base", models={"Thing": "Mixin"}),
            init_body="""
            from .models import Mixin
            from splent_framework.refinement import refine_model

            refine_model("Thing", Mixin)
            """,
            files={
                "models.py": """
                from typing import override

                from splent_framework.db import db


                class Mixin:
                    otp = db.Column(db.String(10))

                    @override
                    def display_name(self):
                        return "twofa"
                """
            },
        )
        ws.write_product([ws.entry("base"), ws.entry("twofa")])

        boot(strict=True)

        model = thing(ws)
        assert model().display_name() == "twofa"
        assert model.__table__.c.otp.info["splent_refiner"] == ws.name("twofa")


# ---------------------------------------------------------------------------
# Templates, chains and duplicate declarations
# ---------------------------------------------------------------------------


class TestDeclarationConflicts:
    def test_an_undeclared_template_of_the_base_stops_the_start(self, ws):
        """e5: a stray copy of the base's users.html."""
        ws.add_feature(
            "base",
            contract=ws.extensible(templates=["base/list.html"]),
            templates={"base/list.html": "BASE", "base/users.html": "BASE users"},
        )
        ws.add_feature(
            "sso",
            contract=ws.refinement("base", templates=["base/list.html"]),
            templates={"base/list.html": "SSO", "base/users.html": "SSO users"},
        )
        ws.write_product([ws.entry("base"), ws.entry("sso")])

        with pytest.raises(FeatureError) as raised:
            boot()
        expected = conflicts.undeclared_template(
            ws.name("sso"), ws.name("base"), "base/users.html"
        )
        assert expected.message in str(raised.value)

    def test_a_declared_template_that_is_not_shipped_stops_the_start(self, ws):
        ws.add_feature(
            "base",
            contract=ws.extensible(templates=["base/list.html"]),
            templates={"base/list.html": "BASE"},
        )
        ws.add_feature(
            "sso", contract=ws.refinement("base", templates=["base/list.html"])
        )
        ws.write_product([ws.entry("base"), ws.entry("sso")])

        with pytest.raises(FeatureError) as raised:
            boot()
        expected = conflicts.missing_template(
            ws.name("sso"), ws.name("base"), "base/list.html"
        )
        assert expected.message in str(raised.value)

    def test_two_refiners_declaring_one_service_stop_the_start(self, ws):
        """e10: it stopped the start already; the wording is shared now."""
        ws.add_feature("base", contract=ws.extensible(services=["ThingService"]))
        for short in ("twofa", "sso"):
            ws.add_feature(
                short, contract=ws.refinement("base", services=["ThingService"])
            )
        ws.write_product([ws.entry("base"), ws.entry("twofa"), ws.entry("sso")])

        with pytest.raises(FeatureError) as raised:
            boot()
        expected = conflicts.duplicate_override(
            "services",
            "ThingService",
            ws.name("twofa"),
            ws.name("sso"),
            ws.name("base"),
        )
        assert str(raised.value) == conflicts.format_conflicts([expected])

    def test_a_chain_stops_the_start(self, ws):
        ws.add_feature("base", contract=ws.extensible(templates=["base/list.html"]))
        ws.add_feature(
            "middle",
            contract=ws.extensible(templates=["base/list.html"])
            + ws.refinement("base"),
        )
        ws.add_feature("top", contract=ws.refinement("middle"))
        ws.write_product([ws.entry("base"), ws.entry("middle"), ws.entry("top")])

        with pytest.raises(FeatureError) as raised:
            boot()
        expected = conflicts.chain(ws.name("top"), ws.name("middle"), ws.name("base"))
        assert str(raised.value) == conflicts.format_conflicts([expected])

    def test_clean_refiners_boot(self, ws):
        """The shape of editions and edition_staff over events."""
        base_with_model(ws, templates=["base/list.html"])
        ws.add_feature(
            "editions",
            contract=ws.refinement(
                "base", models={"Thing": "EditionMixin"}, templates=["base/list.html"]
            ),
            init_body="""
            from .models import EditionMixin
            from splent_framework.refinement import refine_model

            refine_model("Thing", EditionMixin)
            """,
            templates={"base/list.html": "EDITIONS", "editions/index.html": "own"},
            files={
                "models.py": (
                    "from splent_framework.db import db\n\n\n"
                    "class EditionMixin:\n"
                    "    edition_id = db.Column(db.Integer)\n"
                )
            },
        )
        ws.add_feature(
            "staff",
            contract=ws.refinement("base", models={"Thing": "OwnerMixin"}),
            files={
                "models.py": (
                    "from splent_framework.db import db\n\n\n"
                    "class OwnerMixin:\n"
                    "    created_by = db.Column(db.Integer)\n"
                )
            },
        )
        ws.write_product([ws.entry("base"), ws.entry("editions"), ws.entry("staff")])

        app = boot(strict=True)

        assert {"edition_id", "created_by"} <= set(thing(ws).__table__.c.keys())
        assert app.jinja_env.get_template("base/list.html").render() == "EDITIONS"


# ---------------------------------------------------------------------------
# Load order follows refines (item 4)
# ---------------------------------------------------------------------------


class TestLoadOrder:
    def test_a_refiner_listed_first_loads_after_its_base(self, ws):
        """e8: refine_service raised KeyError when the refiner came first."""
        ws.add_feature(
            "base",
            contract=ws.extensible(services=["ThingService"]),
            init_body="""
            from splent_framework.services.service_locator import register_service

            class ThingService:
                def describe(self):
                    return "base"

            register_service(app, "ThingService", ThingService)
            """,
        )
        ws.add_feature(
            "tags",
            contract=ws.refinement("base", services=["ThingService"]),
            init_body="""
            from .services import WithTags
            from splent_framework.refinement import refine_service

            refine_service(app, "ThingService", WithTags)
            """,
            files={
                "services.py": """
                class WithTags:
                    def describe(self):
                        return super().describe() + "+tags"
                """
            },
        )
        ws.write_product([ws.entry("tags"), ws.entry("base")])

        app = boot(strict=True)

        assert list(app.blueprints) == [f"base{ws.suffix}", f"tags{ws.suffix}"]
        assert get_service_class(app, "ThingService")().describe() == "base+tags"

    def test_the_uvl_names_appear_in_the_suggestion(self, ws):
        ws.add_feature("base", contract=ws.extensible(services=["S"]))
        for short in ("twofa", "sso"):
            ws.add_feature(short, contract=ws.refinement("base", services=["S"]))
        uvl = (
            "features\n    App\n        optional\n"
            f"            base {{package '{ws.name('base')}'}}\n"
            f"            two_factor {{package '{ws.name('twofa')}'}}\n"
            f"            single_sign_on {{package '{ws.name('sso')}'}}\n"
        )
        ws.write_product(
            [ws.entry("base"), ws.entry("twofa"), ws.entry("sso")], uvl=uvl
        )
        with pytest.raises(FeatureError, match=r"!\(two_factor & single_sign_on\)"):
            boot()


# ---------------------------------------------------------------------------
# Hooks and services declared by refiners
# ---------------------------------------------------------------------------


HOOK_SLOT = "layout.footer"


def hooks_py(text, *, replace=False):
    call = "replace_template_hook" if replace else "register_template_hook"
    return (
        f"from splent_framework.hooks.template_hooks import {call}\n\n\n"
        "def footer():\n"
        f"    return {text!r}\n\n\n"
        f"{call}({HOOK_SLOT!r}, footer)\n"
    )


class TestHooks:
    def test_a_declared_replacement_takes_over_the_base_part(self, ws):
        ws.add_feature(
            "base",
            contract=ws.extensible(hooks=[HOOK_SLOT]),
            files={"hooks.py": hooks_py("[base]")},
        )
        ws.add_feature("other", files={"hooks.py": hooks_py("[other]")})
        ws.add_feature(
            "twofa",
            contract=ws.refinement("base", hooks=[HOOK_SLOT]),
            files={"hooks.py": hooks_py("[2fa]", replace=True)},
        )
        ws.write_product([ws.entry("twofa"), ws.entry("base"), ws.entry("other")])

        boot(strict=True)

        # Load order base, twofa, other: the base's callback goes, the one
        # added later by another feature stays.
        assert str(template_hooks.render_template_hooks(HOOK_SLOT)) == "[2fa][other]"

    def test_an_undeclared_replacement_stops_the_start(self, ws):
        ws.add_feature(
            "base",
            contract=ws.extensible(hooks=[HOOK_SLOT]),
            files={"hooks.py": hooks_py("[base]")},
        )
        ws.add_feature(
            "twofa",
            contract=ws.refinement("base"),
            files={"hooks.py": hooks_py("[2fa]", replace=True)},
        )
        ws.write_product([ws.entry("base"), ws.entry("twofa")])

        with pytest.raises(FeatureError, match="without declaring it"):
            boot()

    def test_a_declared_override_never_replaced_is_warned(self, ws, caplog):
        ws.add_feature(
            "base",
            contract=ws.extensible(hooks=[HOOK_SLOT]),
            files={"hooks.py": hooks_py("[base]")},
        )
        ws.add_feature(
            "twofa",
            contract=ws.refinement("base", hooks=[HOOK_SLOT]),
            files={"hooks.py": hooks_py("[2fa]")},
        )
        ws.write_product([ws.entry("base"), ws.entry("twofa")])

        with caplog.at_level(logging.WARNING, logger=LOGGER):
            boot()

        warnings = [r.getMessage() for r in caplog.records if r.name == LOGGER]
        assert warnings == [
            f"{ws.name('twofa')} declares an override of the hook {HOOK_SLOT} of "
            f"{ws.name('base')}, but never calls replace_template_hook for it, so "
            f"the callbacks of {ws.name('base')} stay in the slot. Call "
            "replace_template_hook in its hooks.py, or remove the declaration."
        ]

    def test_a_replacement_imported_before_the_boot_is_applied_after_it(self, ws):
        ws.add_feature(
            "base",
            contract=ws.extensible(hooks=[HOOK_SLOT]),
            files={"hooks.py": hooks_py("[base]")},
        )
        twofa = ws.add_feature(
            "twofa",
            contract=ws.refinement("base", hooks=[HOOK_SLOT]),
            files={"hooks.py": hooks_py("[2fa]", replace=True)},
        )
        ws.write_product([ws.entry("base"), ws.entry("twofa")])
        # The refiner's hooks.py runs before any product has booted.
        sys.path.insert(0, str(twofa / "src"))
        __import__(ws.import_name("twofa") + ".hooks")
        assert len(template_hooks._pending) == 1

        boot(strict=True)

        assert str(template_hooks.render_template_hooks(HOOK_SLOT)) == "[2fa]"
        assert template_hooks._pending == []

    def test_an_undeclared_refine_service_stops_the_start(self, ws):
        ws.add_feature(
            "base",
            contract=ws.extensible(services=["ThingService"]),
            init_body="""
            from splent_framework.services.service_locator import register_service

            class ThingService:
                pass

            register_service(app, "ThingService", ThingService)
            """,
        )
        ws.add_feature(
            "tags",
            contract=ws.refinement("base"),
            init_body="""
            from .services import WithTags
            from splent_framework.refinement import refine_service

            refine_service(app, "ThingService", WithTags)
            """,
            files={"services.py": "class WithTags:\n    pass\n"},
        )
        ws.write_product([ws.entry("base"), ws.entry("tags")])

        with pytest.raises(FeatureError) as raised:
            boot()
        assert (
            f"{ws.name('tags')} refines the service ThingService without declaring it"
            in str(raised.value)
        )

    def test_registry_knows_the_product(self, ws):
        ws.add_feature("base", contract=ws.extensible(services=["S"]))
        ws.add_feature("tags", contract=ws.refinement("base"))
        ws.write_product([ws.entry("base"), ws.entry("tags")])

        boot()

        registry = get_registry()
        assert registry.ready
        assert registry.features == {
            ws.name("base"): ws.import_name("base"),
            ws.name("tags"): ws.import_name("tags"),
        }
        # A refiner that declares nothing else is still known as one.
        assert registry.refines_of(ws.name("tags")) == ws.name("base")


# ---------------------------------------------------------------------------
# Item 4 in a built image: the order comes from splent.contracts.json
# ---------------------------------------------------------------------------


class TestOrderFromTheSnapshot:
    """A built image ships pip-installed features without their pyproject;
    product:build writes their refinement metadata to splent.contracts.json,
    the same source the registry reads there."""

    def install(self, site, ws, short):
        name = ws.name(short)
        pkg = site / ORG_SAFE / name
        pkg.mkdir(parents=True)
        (pkg / "__init__.py").write_text(
            "from flask import Blueprint\n\n"
            f'bp = Blueprint("{short}{ws.suffix}", __name__)\n\n\n'
            "def init_feature(app):\n    pass\n"
        )
        links = ws.product / "features" / ORG_SAFE
        links.mkdir(parents=True, exist_ok=True)
        cache = ws.root / ".splent_cache" / "features" / ORG_SAFE / f"{name}@v1.0.0"
        os.symlink(cache, links / f"{name}@v1.0.0")  # dangling, as in the image

    def test_a_refiner_listed_first_loads_after_its_base(self, ws, monkeypatch):
        import json

        site = ws.root / "site-packages"
        monkeypatch.syspath_prepend(str(site))
        for short in ("tags", "base"):
            self.install(site, ws, short)
        ws.write_product([ws.entry("tags"), ws.entry("base")])
        (ws.product / "splent.contracts.json").write_text(
            json.dumps(
                {
                    "format": 1,
                    "features": {
                        ws.name("base"): {"entry": ws.entry("base")},
                        ws.name("tags"): {
                            "entry": ws.entry("tags"),
                            "refinement": {"refines": ws.name("base")},
                        },
                    },
                }
            )
        )

        app = boot()

        assert list(app.blueprints) == [f"base{ws.suffix}", f"tags{ws.suffix}"]
        assert FeatureManager.read_refines(
            str(ws.product), [ws.entry("tags"), ws.entry("base")]
        ) == {ws.name("tags"): ws.name("base")}


class TestReadRefines:
    def test_from_the_feature_pyprojects(self, ws):
        ws.add_feature("base")
        ws.add_feature("tags", contract=ws.refinement("base"))
        ws.add_feature("plain")
        entries = [ws.entry("tags"), ws.entry("base"), ws.entry("plain")]
        ws.write_product(entries)

        assert FeatureManager.read_refines(str(ws.product), entries) == {
            ws.name("tags"): ws.name("base")
        }

    def test_missing_metadata_is_no_refinement(self, ws):
        ws.write_product([ws.entry("ghost")])
        assert FeatureManager.read_refines(str(ws.product), [ws.entry("ghost")]) == {}


# ---------------------------------------------------------------------------
# Review holes: early imports, wrapped callbacks and shared mixins
# ---------------------------------------------------------------------------


def _package_dir(ws, short):
    return (
        ws.root
        / ".cache"
        / f"{ws.name(short)}@v1.0.0"
        / "src"
        / ORG_SAFE
        / (ws.name(short))
    )


def _import_hooks_from_init(ws, short):
    """Make the feature's __init__ import its hooks module, a common layout."""
    init = _package_dir(ws, short) / "__init__.py"
    init.write_text("from . import hooks  # noqa: F401\n" + init.read_text())


PARTIAL_HOOKS = """
import functools

from splent_framework.hooks.template_hooks import {call}


def footer(label):
    return label


{call}({slot!r}, functools.partial(footer, {text!r}))
"""


class TestEarlyImportForTheCheck:
    def test_a_refiner_init_importing_its_hooks_still_takes_over_the_slot(self, ws):
        """The boot check imports the refiner's models before its base loads.
        A replacement made then must wait for the base's callbacks."""
        base_with_model(ws, hooks=[HOOK_SLOT])
        (_package_dir(ws, "base") / "hooks.py").write_text(hooks_py("[base]"))
        ws.add_feature(
            "twofa",
            contract=ws.refinement(
                "base", models={"Thing": "Mixin"}, hooks=[HOOK_SLOT]
            ),
            files={
                "models.py": """
                from splent_framework.db import db


                class Mixin:
                    otp = db.Column(db.String(10))
                """,
                "hooks.py": hooks_py("[2fa]", replace=True),
            },
        )
        _import_hooks_from_init(ws, "twofa")
        ws.write_product([ws.entry("base"), ws.entry("twofa")])

        boot(strict=True)

        assert str(template_hooks.render_template_hooks(HOOK_SLOT)) == "[2fa]"
        assert "otp" in thing(ws).__table__.c

    def test_a_skipped_import_is_warned(self, ws, caplog):
        base_with_model(ws)
        ws.add_feature(
            "twofa",
            contract=ws.refinement("base", models={"Thing": "Mixin"}),
            files={"models.py": "raise RuntimeError('broken on purpose')\n"},
        )
        ws.write_product([ws.entry("base"), ws.entry("twofa")])

        with caplog.at_level(
            logging.WARNING, logger="splent_framework.refinement.facts"
        ):
            # The loader reports the broken module in its turn.
            with pytest.raises(FeatureError, match="broken on purpose"):
                boot(strict=False)

        warnings = [
            r.getMessage()
            for r in caplog.records
            if r.name == "splent_framework.refinement.facts"
        ]
        assert len(warnings) == 1
        assert ws.name("twofa") in warnings[0]
        assert "broken on purpose" in warnings[0]
        assert "the boot check" in warnings[0]


class TestWrappedHookCallbacks:
    def test_an_undeclared_replacement_with_a_partial_stops_the_start(self, ws):
        """The caller is the feature whose code calls replace_template_hook,
        not the module of the callable it passes."""
        ws.add_feature(
            "base",
            contract=ws.extensible(hooks=[HOOK_SLOT]),
            files={"hooks.py": hooks_py("[base]")},
        )
        ws.add_feature(
            "intruder",
            files={
                "hooks.py": PARTIAL_HOOKS.format(
                    call="replace_template_hook", slot=HOOK_SLOT, text="[x]"
                )
            },
        )
        ws.write_product([ws.entry("base"), ws.entry("intruder")])

        with pytest.raises(FeatureError, match="declares no refinement"):
            boot(strict=False)

    def test_a_base_partial_is_taken_over_by_its_refiner(self, ws):
        ws.add_feature(
            "base",
            contract=ws.extensible(hooks=[HOOK_SLOT]),
            files={
                "hooks.py": PARTIAL_HOOKS.format(
                    call="register_template_hook", slot=HOOK_SLOT, text="[base]"
                )
            },
        )
        ws.add_feature(
            "twofa",
            contract=ws.refinement("base", hooks=[HOOK_SLOT]),
            files={"hooks.py": hooks_py("[2fa]", replace=True)},
        )
        ws.write_product([ws.entry("base"), ws.entry("twofa")])

        boot(strict=True)

        assert str(template_hooks.render_template_hooks(HOOK_SLOT)) == "[2fa]"


class TestSharedMixin:
    def test_a_mixin_from_another_feature_is_applied_once(self, ws, caplog):
        """The loader names the refiner; refine_model in init_feature finds
        it from the calling feature, not from the mixin's module."""
        base_with_model(ws)
        ws.add_feature(
            "shared",
            files={
                "mixins.py": """
                from splent_framework.db import db


                class SharedMixin:
                    tagged = db.Column(db.Integer)
                """
            },
        )
        ws.add_feature(
            "twofa",
            contract=ws.refinement("base", models={"Thing": "SharedMixin"}),
            init_body="""
            from .models import SharedMixin
            from splent_framework.refinement import refine_model

            assert refine_model("Thing", SharedMixin)
            """,
            files={
                "models.py": (
                    f"from {ws.import_name('shared')}.mixins import SharedMixin"
                    "  # noqa: F401\n"
                )
            },
        )
        ws.write_product([ws.entry("base"), ws.entry("shared"), ws.entry("twofa")])

        with caplog.at_level(logging.WARNING):
            boot(strict=False)

        column = thing(ws).__table__.c.tagged
        assert column.info["splent_refiner"] == ws.name("twofa")
        assert not [
            r for r in caplog.records if "without declaring it" in r.getMessage()
        ]


class TestColumnNameMessages:
    def test_a_column_named_like_a_base_column_names_it(self, ws):
        base_with_model(ws)
        ws.add_feature(
            "twofa",
            contract=ws.refinement("base", models={"Thing": "Mixin"}),
            files={
                "models.py": """
                from splent_framework.db import db


                class Mixin:
                    mail2 = db.Column("email", db.String(9))
                """
            },
        )
        ws.write_product([ws.entry("base"), ws.entry("twofa")])

        with pytest.raises(FeatureError) as error:
            boot(strict=False)

        message = str(error.value)
        assert "already defines Thing.email" in message
        assert "Thing.mail2" not in message
