"""Declarative refinement extensions: model mixins and route modules.

Model mixins ([tool.splent.refinement.extends] models) used to be applied
while the BASE feature integrated, importing 'splent_io.<refiner>.models'.
That had two faults. The org was hardcoded, so a refiner from any other
namespace never added its columns. And the import happened before the
refiner's own pinned src was on sys.path, so in development Python took the
first copy it found (the editable working copy at the workspace root) and
the pinned snapshot never ran. Mixins are now applied when the refiner
itself integrates, from its own already-imported package.

Route extensions ([tool.splent.refinement.extends] routes) were parsed,
validated and stored, and then nothing imported them, so the refiner's
routes answered 404. Flask also refuses new routes on a blueprint already
registered, so the refiner's module is imported right before the base
registers its blueprints.
"""

import importlib
import os
import sys
import types
import uuid

import pytest
from flask import Flask

from splent_framework.managers.feature_loader import (
    FeatureEntryParser,
    FeatureError,
    FeatureIntegrator,
    FeatureLoader,
)
from splent_framework.refinement import model_extender
from splent_framework.refinement.registry import RefinementEntry, RefinementRegistry


@pytest.fixture
def app():
    app = Flask("u3_refiner_app")
    app.config["TESTING"] = True
    return app


@pytest.fixture
def isolated():
    """Restore sys.path and drop every module the test created."""
    saved_path = list(sys.path)
    before = set(sys.modules)
    yield
    sys.path[:] = saved_path
    for mod in set(sys.modules) - before:
        del sys.modules[mod]
    importlib.invalidate_caches()


@pytest.fixture
def applied(monkeypatch):
    """Record apply_model_mixin calls instead of touching SQLAlchemy."""
    calls = _Calls()

    def record(model_name, mixin_cls, *, refiner=None):
        calls.append((model_name, mixin_cls))
        calls.refiners.append(refiner)
        return True

    monkeypatch.setattr(model_extender, "apply_model_mixin", record)
    return calls


class _Calls(list):
    """The (model, mixin) pairs applied, plus the refiner passed with each."""

    def __init__(self):
        super().__init__()
        self.refiners = []


def _package(src_root, org, name, files):
    pkg = src_root / org / name
    pkg.mkdir(parents=True)
    files = {"__init__.py": "", **files}
    for filename, body in files.items():
        (pkg / filename).write_text(body)
    importlib.invalidate_caches()
    return pkg


def _blueprint_init(short, where="pinned"):
    return (
        "from flask import Blueprint\n"
        f"WHERE = {where!r}\n"
        f"{short}_bp = Blueprint({short!r}, __name__)\n"
    )


def _pinned(features_dir, org, name, files, version="v1.0.0"):
    feature_dir = features_dir / org / f"{name}@{version}"
    _package(feature_dir / "src", org, name, files)
    return feature_dir


def _load(features_dir, app, registry, entry):
    ref = FeatureEntryParser().parse(entry)
    integrator = FeatureIntegrator(app, strict=False, registry=registry)
    FeatureLoader(str(features_dir), integrator).load(ref)
    return ref


# ---------------------------------------------------------------------------
# P14-02 / P14-10: model mixins
# ---------------------------------------------------------------------------


MIXIN_MODELS = "class RefMixin:\n    EXTRA = 'from {where}'\n"


def test_pinned_refiner_with_model_extension_loads_pinned_snapshot(
    tmp_path, app, applied, isolated
):
    org = "splent_io"
    tag = uuid.uuid4().hex[:8]
    base = f"splent_feature_u3base_{tag}"
    refiner = f"splent_feature_u3ref_{tag}"
    features_dir = tmp_path / "product" / "features"

    _pinned(features_dir, org, base, {"__init__.py": _blueprint_init("u3base")})
    pinned_dir = _pinned(
        features_dir,
        org,
        refiner,
        {
            "__init__.py": _blueprint_init("u3ref"),
            "models.py": MIXIN_MODELS.format(where="pinned"),
        },
    )
    # The editable working copy at the workspace root, which NamespaceManager
    # puts on sys.path before any feature loads.
    workspace_src = tmp_path / "workspace" / refiner / "src"
    _package(
        workspace_src,
        org,
        refiner,
        {
            "__init__.py": _blueprint_init("u3ref", where="workspace"),
            "models.py": MIXIN_MODELS.format(where="workspace"),
        },
    )
    sys.path.insert(0, str(workspace_src))

    registry = RefinementRegistry()
    registry.register(
        RefinementEntry(
            refiner=refiner,
            base=base,
            category="model",
            target="Thing",
            replacement="RefMixin",
            action="extend",
        )
    )

    _load(features_dir, app, registry, f"splent-io/{base}@v1.0.0")
    assert f"{org}.{refiner}" not in sys.modules
    assert applied == []

    _load(features_dir, app, registry, f"splent-io/{refiner}@v1.0.0")

    pinned_src = os.path.abspath(pinned_dir / "src")
    module = sys.modules[f"{org}.{refiner}"]
    assert module.WHERE == "pinned"
    assert module.__file__.startswith(pinned_src + os.sep)
    assert [(name, cls.EXTRA) for name, cls in applied] == [("Thing", "from pinned")]


def test_model_extension_from_custom_org_refiner(tmp_path, app, applied, isolated):
    tag = uuid.uuid4().hex[:8]
    base_org = f"u3base_{tag}"
    refiner_org = f"alice_{tag}"
    features_dir = tmp_path / "product" / "features"
    _pinned(
        features_dir,
        base_org,
        "splent_feature_notes",
        {"__init__.py": _blueprint_init("notes")},
    )
    _pinned(
        features_dir,
        refiner_org,
        "splent_feature_notes_tags",
        {
            "__init__.py": _blueprint_init("notes_tags"),
            "models.py": MIXIN_MODELS.format(where="alice"),
        },
    )
    registry = RefinementRegistry()
    registry.register(
        RefinementEntry(
            refiner="splent_feature_notes_tags",
            base="splent_feature_notes",
            category="model",
            target="Notes",
            replacement="RefMixin",
            action="extend",
        )
    )

    _load(features_dir, app, registry, f"{base_org}/splent_feature_notes@v1.0.0")
    _load(
        features_dir,
        app,
        registry,
        f"{refiner_org}/splent_feature_notes_tags@v1.0.0",
    )

    assert len(applied) == 1
    model_name, mixin_cls = applied[0]
    assert model_name == "Notes"
    assert mixin_cls.__module__ == f"{refiner_org}.splent_feature_notes_tags.models"


def test_mixin_is_applied_before_the_refiners_init_feature(
    tmp_path, app, isolated, monkeypatch
):
    events = app.config.setdefault("U3_EVENTS", [])

    def record(model_name, mixin_cls, **kw):
        events.append(("mixin", model_name))
        return True

    monkeypatch.setattr(model_extender, "apply_model_mixin", record)
    org = f"u3order_{uuid.uuid4().hex[:8]}"
    features_dir = tmp_path / "product" / "features"
    _pinned(
        features_dir, org, "splent_feature_b", {"__init__.py": _blueprint_init("b")}
    )
    _pinned(
        features_dir,
        org,
        "splent_feature_r",
        {
            "__init__.py": _blueprint_init("r")
            + "def init_feature(app):\n"
            + "    app.config['U3_EVENTS'].append(('init', 'r'))\n",
            "models.py": MIXIN_MODELS.format(where="r"),
        },
    )
    registry = RefinementRegistry()
    registry.register(
        RefinementEntry(
            refiner="splent_feature_r",
            base="splent_feature_b",
            category="model",
            target="B",
            replacement="RefMixin",
        )
    )

    _load(features_dir, app, registry, f"{org}/splent_feature_b@v1.0.0")
    assert events == []
    _load(features_dir, app, registry, f"{org}/splent_feature_r@v1.0.0")

    assert events == [("mixin", "B"), ("init", "r")]


def test_missing_mixin_class_warns_in_lenient_and_raises_in_strict(
    tmp_path, app, applied, isolated, caplog
):
    tag = uuid.uuid4().hex[:8]
    org = f"u3miss_{tag}"
    features_dir = tmp_path / "product" / "features"
    _pinned(
        features_dir, org, "splent_feature_b", {"__init__.py": _blueprint_init("b")}
    )
    _pinned(
        features_dir,
        org,
        "splent_feature_r",
        {"__init__.py": _blueprint_init("r"), "models.py": "X = 1\n"},
    )
    registry = RefinementRegistry()
    registry.register(
        RefinementEntry(
            refiner="splent_feature_r",
            base="splent_feature_b",
            category="model",
            target="B",
            replacement="RefMixin",
        )
    )
    sys.path.insert(0, str(features_dir / org / "splent_feature_r@v1.0.0" / "src"))
    importlib.invalidate_caches()
    import_name = f"{org}.splent_feature_r"
    importlib.import_module(f"{import_name}.models")

    with caplog.at_level("WARNING"):
        FeatureIntegrator(app, strict=False, registry=registry)._apply_model_extensions(
            import_name
        )
    assert any("RefMixin" in r.getMessage() for r in caplog.records)
    assert applied == []

    with pytest.raises(FeatureError, match="RefMixin"):
        FeatureIntegrator(app, strict=True, registry=registry)._apply_model_extensions(
            import_name
        )


def _refiner_with_mixin(features_dir, org, models_body, extra_files=None):
    _pinned(
        features_dir, org, "splent_feature_b", {"__init__.py": _blueprint_init("b")}
    )
    _pinned(
        features_dir,
        org,
        "splent_feature_r",
        {
            "__init__.py": _blueprint_init("r"),
            "models.py": models_body,
            **(extra_files or {}),
        },
    )
    registry = RefinementRegistry()
    registry.register(
        RefinementEntry(
            refiner="splent_feature_r",
            base="splent_feature_b",
            category="model",
            target="B",
            replacement="RefMixin",
            refiner_import=f"{org}.splent_feature_r",
        )
    )
    return registry


def test_mixin_that_applies_nothing_is_warned(
    tmp_path, app, isolated, monkeypatch, caplog
):
    """apply_model_mixin returns False when the target model is not mapped or
    nothing in the mixin could be applied. The refiner's columns are then
    missing, and the loader used to carry on without a word."""
    monkeypatch.setattr(model_extender, "apply_model_mixin", lambda *a, **kw: False)
    org = f"u3false_{uuid.uuid4().hex[:8]}"
    features_dir = tmp_path / "product" / "features"
    registry = _refiner_with_mixin(features_dir, org, MIXIN_MODELS.format(where="r"))

    with caplog.at_level("WARNING", logger="splent_framework.managers.feature_loader"):
        _load(features_dir, app, registry, f"{org}/splent_feature_b@v1.0.0")
        _load(features_dir, app, registry, f"{org}/splent_feature_r@v1.0.0")

    warnings = [
        r.getMessage()
        for r in caplog.records
        if r.levelname == "WARNING" and "RefMixin" in r.getMessage()
    ]
    assert len(warnings) == 1
    assert "B" in warnings[0] and "splent_feature_r" in warnings[0]


def test_mixin_columns_are_tagged_with_the_refiner_not_the_mixin_module(
    tmp_path, app, applied, isolated
):
    """A refiner may take its mixin from a shared module of another package.
    The columns still belong to the refiner that declared the extension, so
    the refiner is passed explicitly instead of being guessed from
    mixin_cls.__module__."""
    tag = uuid.uuid4().hex[:8]
    org = f"u3shared_{tag}"
    shared = f"u3sharedmixins_{tag}"
    shared_root = tmp_path / "shared_src"
    (shared_root / shared).mkdir(parents=True)
    (shared_root / shared / "__init__.py").write_text("")
    (shared_root / shared / "mixins.py").write_text("class RefMixin:\n    EXTRA = 1\n")
    sys.path.insert(0, str(shared_root))
    importlib.invalidate_caches()

    features_dir = tmp_path / "product" / "features"
    registry = _refiner_with_mixin(
        features_dir, org, f"from {shared}.mixins import RefMixin  # noqa: F401\n"
    )
    _load(features_dir, app, registry, f"{org}/splent_feature_b@v1.0.0")
    _load(features_dir, app, registry, f"{org}/splent_feature_r@v1.0.0")

    assert [name for name, _ in applied] == ["B"]
    assert applied[0][1].__module__ == f"{shared}.mixins"
    assert applied.refiners == ["splent_feature_r"]


# ---------------------------------------------------------------------------
# P16-05: route extensions
# ---------------------------------------------------------------------------


def _route_setup(tmp_path, org, *, with_module=True):
    features_dir = tmp_path / "product" / "features"
    base_import = f"{org}.splent_feature_shop"
    _pinned(
        features_dir,
        org,
        "splent_feature_shop",
        {
            "__init__.py": _blueprint_init("shop"),
            "routes.py": (
                f"from {base_import} import shop_bp\n"
                "@shop_bp.route('/shop')\n"
                "def index():\n    return 'shop'\n"
            ),
        },
    )
    files = {"__init__.py": _blueprint_init("shop_extra")}
    if with_module:
        files["routes_extra.py"] = (
            f"from {base_import} import shop_bp\n"
            "REGISTERED_AT_IMPORT = shop_bp._got_registered_once\n"
            "@shop_bp.route('/shop/extra')\n"
            "def extra():\n    return 'extra'\n"
        )
    refiner_dir = _pinned(features_dir, org, "splent_feature_shop_extra", files)
    # NamespaceManager puts every declared feature's src on sys.path up front.
    sys.path.insert(0, str(refiner_dir / "src"))
    importlib.invalidate_caches()
    registry = RefinementRegistry()
    registry.register(
        RefinementEntry(
            refiner="splent_feature_shop_extra",
            base="splent_feature_shop",
            category="route",
            target="shop",
            replacement="routes_extra",
            action="add",
        )
    )
    return features_dir, registry


def test_refiner_route_module_is_imported_before_base_blueprint_registration(
    tmp_path, app, isolated
):
    org = f"u3route_{uuid.uuid4().hex[:8]}"
    features_dir, registry = _route_setup(tmp_path, org)

    _load(features_dir, app, registry, f"{org}/splent_feature_shop@v1.0.0")

    route_module = sys.modules[f"{org}.splent_feature_shop_extra.routes_extra"]
    assert route_module.REGISTERED_AT_IMPORT is False

    # The refiner integrates later and does not take the base blueprint.
    _load(features_dir, app, registry, f"{org}/splent_feature_shop_extra@v1.0.0")
    trace = app.extensions["splent_blueprint_trace"]
    assert trace["shop"] == f"{org}.splent_feature_shop"
    assert trace["shop_extra"] == f"{org}.splent_feature_shop_extra"

    client = app.test_client()
    assert client.get("/shop").data == b"shop"
    assert client.get("/shop/extra").data == b"extra"


def test_missing_refiner_route_module_raises(tmp_path, app, isolated):
    org = f"u3route_{uuid.uuid4().hex[:8]}"
    features_dir, registry = _route_setup(tmp_path, org, with_module=False)

    with pytest.raises(FeatureError) as raised:
        _load(features_dir, app, registry, f"{org}/splent_feature_shop@v1.0.0")

    message = str(raised.value)
    assert f"{org}.splent_feature_shop_extra.routes_extra" in message
    assert "splent_feature_shop" in message


def test_route_extension_uses_refiner_import_when_recorded(tmp_path, app, isolated):
    """A refiner from another org than its base, as RefinementEntry records it."""
    tag = uuid.uuid4().hex[:8]
    base_org = f"u3rbase_{tag}"
    refiner_org = f"bob_{tag}"
    features_dir = tmp_path / "product" / "features"
    base_import = f"{base_org}.splent_feature_shop"
    _pinned(
        features_dir,
        base_org,
        "splent_feature_shop",
        {
            "__init__.py": _blueprint_init("shop"),
        },
    )
    refiner_dir = _pinned(
        features_dir,
        refiner_org,
        "splent_feature_shop_extra",
        {
            "__init__.py": "",
            "routes_extra.py": (
                f"from {base_import} import shop_bp\n"
                "@shop_bp.route('/shop/bob')\n"
                "def bob():\n    return 'bob'\n"
            ),
        },
    )
    sys.path.insert(0, str(refiner_dir / "src"))
    importlib.invalidate_caches()
    registry = RefinementRegistry()
    registry.register(
        types.SimpleNamespace(
            refiner="splent_feature_shop_extra",
            refiner_import=f"{refiner_org}.splent_feature_shop_extra",
            base="splent_feature_shop",
            category="route",
            target="shop",
            replacement="routes_extra",
            action="add",
        )
    )

    _load(features_dir, app, registry, f"{base_org}/splent_feature_shop@v1.0.0")

    assert app.test_client().get("/shop/bob").data == b"bob"
