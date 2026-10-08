"""
P14-01: refinement metadata in a production image.

A built image ships the product directory and pip-installed features, but
not the feature sources: every link under ``<product>/features/`` dangles and
no feature pyproject.toml is on disk. The RefinementRegistry used to come out
empty without a word, so template overrides, hook replacements and
registry-driven mixins silently vanished in production.

The FeatureManager now reads, for each feature:
  1. the feature's own pyproject.toml through its link (dev), with the
     workspace-root fallback only for unversioned entries;
  2. the product snapshot ``<product>/splent.contracts.json`` written by
     product:build.
Features found in neither are listed in one WARNING (FeatureError in strict).
"""

import json
import logging
import os
import sys
import uuid

import pytest
from flask import Flask

from splent_framework.managers.feature_manager import FeatureError, FeatureManager
from splent_framework.refinement.registry import clear_registry, get_registry

ORG = "u4snap-org"
ORG_SAFE = "u4snap_org"
LOGGER = "splent_framework.managers.feature_manager"


class ProdWorkspace:
    """A product laid out the way the production image holds it."""

    def __init__(self, root, monkeypatch, app="u4_prod_app"):
        self.root = root
        self.app_name = app
        self.product = root / app
        (self.product / "features").mkdir(parents=True)
        self.site = root / "site-packages"
        self.site.mkdir()
        self.suffix = uuid.uuid4().hex[:8]
        monkeypatch.setenv("WORKING_DIR", str(root))
        monkeypatch.setenv("SPLENT_APP", app)
        monkeypatch.delenv("SPLENT_ENV", raising=False)
        monkeypatch.syspath_prepend(str(self.site))

    def name(self, short):
        return f"splent_feature_{short}{self.suffix}"

    def blueprint(self, short):
        return f"{short}{self.suffix}"

    def entry(self, short, version="v1.0.0"):
        name = self.name(short)
        return f"{ORG}/{name}@{version}" if version else f"{ORG}/{name}"

    def install(self, short, *, templates=None, version="v1.0.0", link=True):
        """pip-install the package (no pyproject) and leave a dangling link."""
        name = self.name(short)
        pkg = self.site / ORG_SAFE / name
        pkg.mkdir(parents=True)
        (pkg / "__init__.py").write_text(
            "from flask import Blueprint\n\n"
            f'bp = Blueprint("{self.blueprint(short)}", __name__, '
            'template_folder="templates")\n\n\n'
            "def init_feature(app):\n    pass\n"
        )
        for path, body in (templates or {}).items():
            target = pkg / "templates" / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(body)
        if not link:
            return
        links = self.product / "features" / ORG_SAFE
        links.mkdir(parents=True, exist_ok=True)
        dirname = f"{name}@{version}" if version else name
        cache = self.root / ".splent_cache" / "features" / ORG_SAFE / dirname
        os.symlink(cache, links / dirname)  # cache never ships: dangling

    def write_product(self, features):
        listed = ", ".join(f'"{f}"' for f in features)
        (self.product / "pyproject.toml").write_text(
            f'[project]\nname = "{self.app_name}"\n\n[tool.splent]\nfeatures = [{listed}]\n'
        )

    def write_snapshot(self, features, fmt=1):
        (self.product / "splent.contracts.json").write_text(
            json.dumps({"format": fmt, "features": features})
        )


@pytest.fixture
def prod(tmp_path, monkeypatch):
    saved = list(sys.path)
    ws = ProdWorkspace(tmp_path, monkeypatch)
    yield ws
    sys.path[:] = saved
    for mod in [m for m in sys.modules if m.startswith(ORG_SAFE)]:
        del sys.modules[mod]
    clear_registry()


@pytest.fixture(autouse=True)
def no_cli_lifecycle(monkeypatch):
    # Never touch a manifest from these tests.
    monkeypatch.setitem(sys.modules, "splent_cli.utils.lifecycle", None)


def refinement_case(ws):
    """Base declares list.html extensible, refiner overrides it."""
    target = f"{ws.blueprint('base')}/list.html"
    ws.install("base", templates={target: "BASE"})
    ws.install("refiner", templates={target: "REFINED"})
    ws.write_product([ws.entry("base"), ws.entry("refiner")])
    snapshot = {
        ws.name("base"): {
            "entry": ws.entry("base"),
            "extensible": {"templates": [target]},
        },
        ws.name("refiner"): {
            "entry": ws.entry("refiner"),
            "refinement": {
                "refines": ws.name("base"),
                "overrides": {"templates": [{"target": target}]},
            },
        },
    }
    return target, snapshot


def warnings_of(caplog):
    return [
        r.getMessage()
        for r in caplog.records
        if r.name == LOGGER and r.levelno == logging.WARNING
    ]


class TestSnapshot:
    def test_registry_populated_from_snapshot_in_prod_layout(self, prod, caplog):
        target, snapshot = refinement_case(prod)
        prod.write_snapshot(snapshot)
        app = Flask(__name__)
        caplog.set_level(logging.INFO, logger=LOGGER)

        FeatureManager(app, strict=False).register_features()

        entries = get_registry().all_entries()
        assert [(e.category, e.target, e.refiner, e.base) for e in entries] == [
            ("template", target, prod.name("refiner"), prod.name("base"))
        ]
        assert entries[0].refiner_import == f"{ORG_SAFE}.{prod.name('refiner')}"
        assert app.jinja_env.get_template(target).render() == "REFINED"
        assert warnings_of(caplog) == []

    def test_snapshot_is_validated_like_pyproject(self, prod):
        target, snapshot = refinement_case(prod)
        snapshot[prod.name("base")]["extensible"] = {}
        prod.write_snapshot(snapshot)
        with pytest.raises(FeatureError) as exc_info:
            FeatureManager(Flask(__name__), strict=False).register_features()
        msg = str(exc_info.value)
        assert msg.startswith("Refinement validation failed:")
        assert "does not declare it as extensible" in msg

    def test_snapshot_shape_error_names_the_feature(self, prod):
        _, snapshot = refinement_case(prod)
        snapshot[prod.name("refiner")]["refinement"]["overrides"] = {
            "templates": [{"replacement": "x"}]
        }
        prod.write_snapshot(snapshot)
        with pytest.raises(FeatureError) as exc_info:
            FeatureManager(Flask(__name__), strict=False).register_features()
        assert (
            f"{prod.name('refiner')}: refinement.overrides.templates[0] "
            'is missing "target"' in str(exc_info.value)
        )

    def test_feature_listed_without_declarations_counts_as_found(self, prod, caplog):
        prod.install("plain")
        prod.write_product([prod.entry("plain")])
        prod.write_snapshot({prod.name("plain"): {"entry": prod.entry("plain")}})
        caplog.set_level(logging.WARNING, logger=LOGGER)
        FeatureManager(Flask(__name__), strict=False).register_features()
        assert warnings_of(caplog) == []
        assert get_registry().all_entries() == []


class TestMissingMetadata:
    def test_one_summary_warning_lists_the_features(self, prod, caplog):
        target, _ = refinement_case(prod)
        app = Flask(__name__)
        caplog.set_level(logging.WARNING, logger=LOGGER)

        FeatureManager(app, strict=False).register_features()

        warnings = warnings_of(caplog)
        assert len(warnings) == 1
        assert prod.name("base") in warnings[0]
        assert prod.name("refiner") in warnings[0]
        assert "splent.contracts.json" in warnings[0]
        assert "product:build" in warnings[0]
        # The app still boots, without the override.
        assert app.jinja_env.get_template(target).render() == "BASE"

    def test_strict_raises(self, prod):
        refinement_case(prod)
        manager = FeatureManager(Flask(__name__), strict=True)
        with pytest.raises(FeatureError) as exc_info:
            manager._setup_refinement_registry(
                str(prod.product), [prod.entry("base"), prod.entry("refiner")]
            )
        msg = str(exc_info.value)
        assert prod.name("base") in msg and prod.name("refiner") in msg
        assert "splent.contracts.json" in msg

    def test_only_features_missing_from_snapshot_are_listed(self, prod, caplog):
        target, snapshot = refinement_case(prod)
        prod.install("extra")
        prod.write_product(
            [prod.entry("base"), prod.entry("refiner"), prod.entry("extra")]
        )
        prod.write_snapshot(snapshot)
        caplog.set_level(logging.WARNING, logger=LOGGER)
        FeatureManager(Flask(__name__), strict=False).register_features()
        warnings = warnings_of(caplog)
        assert len(warnings) == 1
        assert prod.name("extra") in warnings[0]
        assert prod.name("refiner") not in warnings[0]


class TestSnapshotFormat:
    def test_unknown_format_warns_and_is_ignored(self, prod, caplog):
        _, snapshot = refinement_case(prod)
        prod.write_snapshot(snapshot, fmt=99)
        caplog.set_level(logging.WARNING, logger=LOGGER)
        FeatureManager(Flask(__name__), strict=False).register_features()
        warnings = warnings_of(caplog)
        assert any("format 99" in w for w in warnings)
        assert get_registry().all_entries() == []

    def test_unknown_format_strict_raises(self, prod):
        _, snapshot = refinement_case(prod)
        prod.write_snapshot(snapshot, fmt=99)
        manager = FeatureManager(Flask(__name__), strict=True)
        with pytest.raises(FeatureError, match="format 99"):
            manager._setup_refinement_registry(
                str(prod.product), [prod.entry("base"), prod.entry("refiner")]
            )

    def test_malformed_json_strict_raises(self, prod):
        refinement_case(prod)
        (prod.product / "splent.contracts.json").write_text("{not json")
        manager = FeatureManager(Flask(__name__), strict=True)
        with pytest.raises(FeatureError, match="splent.contracts.json"):
            manager._setup_refinement_registry(
                str(prod.product), [prod.entry("base"), prod.entry("refiner")]
            )

    def test_stale_snapshot_version_warns(self, prod, caplog):
        _, snapshot = refinement_case(prod)
        snapshot[prod.name("refiner")]["entry"] = prod.entry("refiner", "v0.9.0")
        prod.write_snapshot(snapshot)
        caplog.set_level(logging.WARNING, logger=LOGGER)
        FeatureManager(Flask(__name__), strict=False).register_features()
        assert any(
            "v0.9.0" in w and prod.entry("refiner") in w for w in warnings_of(caplog)
        )


class TestSourceOrder:
    def test_pinned_ref_does_not_borrow_working_copy_metadata(self, prod, caplog):
        """A pinned feature with no link must not read
        <workspace>/<name>/pyproject.toml: that is the editable working copy,
        possibly at another version than the one pinned."""
        prod.install("pinned", link=False)
        prod.write_product([prod.entry("pinned")])
        working_copy = prod.root / prod.name("pinned")
        working_copy.mkdir()
        (working_copy / "pyproject.toml").write_text(
            '[tool.splent.refinement]\nrefines = "splent_feature_elsewhere"\n'
        )
        caplog.set_level(logging.WARNING, logger=LOGGER)
        # Borrowing would fail validation (base not in the product).
        FeatureManager(Flask(__name__), strict=False).register_features()
        warnings = warnings_of(caplog)
        assert len(warnings) == 1
        assert prod.name("pinned") in warnings[0]

    def test_unversioned_ref_falls_back_to_workspace_root(self, prod):
        name = prod.name("editable")
        working_copy = prod.root / name
        pkg = working_copy / "src" / ORG_SAFE / name
        pkg.mkdir(parents=True)
        (working_copy / "pyproject.toml").write_text(
            "[tool.splent.contract.extensible]\n"
            "templates = []\n"
            "[tool.splent.refinement]\n"
            'refines = "splent_feature_elsewhere"\n'
        )
        manager = FeatureManager(Flask(__name__), strict=True)
        with pytest.raises(FeatureError, match="splent_feature_elsewhere"):
            manager._setup_refinement_registry(
                str(prod.product), [prod.entry("editable", version=None)]
            )

    def test_pyproject_through_link_wins_over_snapshot(self, prod):
        """Dev layout: the live pyproject is the truth, a stale snapshot is not read."""
        name = prod.name("dev")
        root = prod.root / "src_dev" / name
        root.mkdir(parents=True)
        (root / "pyproject.toml").write_text(f'[project]\nname = "{name}"\n')
        links = prod.product / "features" / ORG_SAFE
        links.mkdir(parents=True, exist_ok=True)
        os.symlink(root, links / f"{name}@v1.0.0")
        prod.write_snapshot(
            {
                name: {
                    "entry": prod.entry("dev"),
                    "refinement": {"refines": "splent_feature_elsewhere"},
                }
            }
        )
        manager = FeatureManager(Flask(__name__), strict=True)
        manager._setup_refinement_registry(str(prod.product), [prod.entry("dev")])
        assert get_registry().all_entries() == []
