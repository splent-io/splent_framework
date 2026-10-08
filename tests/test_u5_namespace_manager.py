"""
Tests for NamespaceManager.init_app against a real workspace laid out in
tmp_path: a product whose pyproject declares features, the product's
features/ links, a cache holding several versions of a feature, and working
copies at the workspace root, one declared and one not.

Only the declared features of the active product may reach sys.path, the same
set a production image can import, and boot must not write into the cache.
"""

import importlib
import logging
import os
import sys

import pytest

from splent_framework.managers import namespace_manager as nm_module
from splent_framework.managers.namespace_manager import NamespaceManager

ORG = "u5ns-org"
ORG_SAFE = "u5ns_org"
PINNED = "u5ns_feat_pinned"
EDITABLE = "u5ns_feat_editable"
DEV_ONLY = "u5ns_feat_devonly"
UNDECLARED = "splent_feature_u5ns_undeclared"
APP = "u5ns_app"


def _package(src_root, name, body=""):
    pkg = os.path.join(src_root, ORG_SAFE, name)
    os.makedirs(pkg, exist_ok=True)
    with open(os.path.join(pkg, "__init__.py"), "w") as f:
        f.write(body)


def _link(features_dir, link_name, target):
    os.makedirs(os.path.join(features_dir, ORG_SAFE), exist_ok=True)
    os.symlink(target, os.path.join(features_dir, ORG_SAFE, link_name))


def _write_pyproject(product, features, features_dev=(), features_prod=()):
    def arr(items):
        return "[" + ", ".join(f'"{x}"' for x in items) + "]"

    with open(os.path.join(product, "pyproject.toml"), "w") as f:
        f.write(
            f'[project]\nname = "{APP}"\nversion = "0.0.1"\n\n'
            f"[tool.splent]\nfeatures = {arr(features)}\n"
            f"features_dev = {arr(features_dev)}\n"
            f"features_prod = {arr(features_prod)}\n"
        )


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    """Lay out the workspace and point WORKING_DIR/SPLENT_APP at it."""
    ws = tmp_path / "ws"
    cache = ws / ".splent_cache" / "features" / ORG_SAFE
    product = ws / APP
    features_dir = product / "features"
    os.makedirs(product)

    # Pinned feature: two cached versions, only v1.0.0 is declared.
    for version in ("v0.9.0", "v1.0.0"):
        _package(str(cache / f"{PINNED}@{version}" / "src"), PINNED)
    _link(str(features_dir), f"{PINNED}@v1.0.0", str(cache / f"{PINNED}@v1.0.0"))

    # Editable feature, declared; imports the pinned one at module level.
    _package(
        str(ws / EDITABLE / "src"),
        EDITABLE,
        f"from {ORG_SAFE}.{PINNED} import __name__ as PINNED_NAME\n",
    )
    _link(str(features_dir), EDITABLE, str(ws / EDITABLE))

    # Dev-only feature, declared in features_dev.
    _package(str(ws / DEV_ONLY / "src"), DEV_ONLY)
    _link(str(features_dir), DEV_ONLY, str(ws / DEV_ONLY))

    # A working copy at the workspace root that the product does not declare.
    _package(str(ws / UNDECLARED / "src"), UNDECLARED)

    _write_pyproject(
        str(product),
        [f"{ORG}/{PINNED}@v1.0.0", f"{ORG}/{EDITABLE}"],
        features_dev=[f"{ORG}/{DEV_ONLY}"],
    )

    monkeypatch.setenv("WORKING_DIR", str(ws))
    monkeypatch.setenv("SPLENT_APP", APP)
    monkeypatch.setenv("SPLENT_ENV", "dev")

    saved_path = list(sys.path)
    yield {
        "ws": ws,
        "cache": cache,
        "product": product,
        "features_dir": features_dir,
    }
    sys.path[:] = saved_path
    for mod in list(sys.modules):
        if mod == ORG_SAFE or mod.startswith(ORG_SAFE + "."):
            sys.modules.pop(mod, None)
    importlib.invalidate_caches()


@pytest.fixture
def imported_orgs(monkeypatch):
    """Record the orgs init_app asks to import instead of importing them."""
    calls: list[list[str]] = []
    monkeypatch.setattr(
        NamespaceManager,
        "_import_namespaces",
        staticmethod(lambda orgs: calls.append(list(orgs))),
    )
    return calls


def _src_link(workspace, link_name):
    return os.path.join(str(workspace["features_dir"]), ORG_SAFE, link_name, "src")


# ---------------------------------------------------------------------------
# Declared features only (P14-25)
# ---------------------------------------------------------------------------


def test_declared_pinned_feature_src_root_is_on_syspath(workspace):
    NamespaceManager.init_app()
    assert _src_link(workspace, f"{PINNED}@v1.0.0") in sys.path


def test_declared_editable_feature_src_root_is_on_syspath(workspace):
    NamespaceManager.init_app()
    assert _src_link(workspace, EDITABLE) in sys.path


def test_undeclared_workspace_feature_is_not_on_syspath(workspace):
    NamespaceManager.init_app()
    assert str(workspace["ws"] / UNDECLARED / "src") not in sys.path
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module(f"{ORG_SAFE}.{UNDECLARED}")


def test_non_pinned_cached_version_is_not_on_syspath(workspace):
    NamespaceManager.init_app()
    cached_srcs = {
        str(workspace["cache"] / f"{PINNED}@{v}" / "src") for v in ("v0.9.0", "v1.0.0")
    }
    # Neither the other version nor the cache paths themselves: the declared
    # version arrives through the product's link, as the loader resolves it.
    assert not cached_srcs & set(sys.path)


def test_declared_features_are_importable_before_any_loader_runs(workspace):
    # The editable feature imports the pinned one at module level; both must
    # be importable from the start, whatever order the loader takes.
    NamespaceManager.init_app()
    mod = importlib.import_module(f"{ORG_SAFE}.{EDITABLE}")
    assert mod.PINNED_NAME == f"{ORG_SAFE}.{PINNED}"


def test_env_specific_features_follow_splent_env(workspace, monkeypatch):
    NamespaceManager.init_app()
    assert _src_link(workspace, DEV_ONLY) in sys.path

    sys.path.remove(_src_link(workspace, DEV_ONLY))
    monkeypatch.setenv("SPLENT_ENV", "prod")
    NamespaceManager.init_app()
    assert _src_link(workspace, DEV_ONLY) not in sys.path


def test_boot_writes_nothing_into_the_cache(workspace):
    root = workspace["ws"] / ".splent_cache"
    before = sorted(str(p) for p in root.rglob("*"))
    NamespaceManager.init_app()
    after = sorted(str(p) for p in root.rglob("*"))
    assert after == before
    assert not (workspace["cache"] / "__init__.py").exists()


def test_unresolvable_entry_is_skipped(workspace):
    # A declared feature with no link, as in a production image where it is
    # pip-installed: skipped silently, the rest still resolved.
    _write_pyproject(
        str(workspace["product"]),
        [f"{ORG}/u5ns_feat_pip_only@v2.0.0", f"{ORG}/{PINNED}@v1.0.0"],
    )
    NamespaceManager.init_app()
    assert _src_link(workspace, f"{PINNED}@v1.0.0") in sys.path


def test_inserting_twice_does_not_duplicate(workspace):
    NamespaceManager.init_app()
    NamespaceManager.init_app()
    assert sys.path.count(_src_link(workspace, EDITABLE)) == 1


def test_declared_orgs_are_the_namespaces_imported(workspace, imported_orgs):
    NamespaceManager.init_app()
    assert imported_orgs == [[ORG_SAFE]]


# ---------------------------------------------------------------------------
# Nothing to read: CLI container, no product (P14-25, P14-30)
# ---------------------------------------------------------------------------


def test_without_splent_app_syspath_is_untouched(workspace, monkeypatch, imported_orgs):
    monkeypatch.delenv("SPLENT_APP")
    before = list(sys.path)
    NamespaceManager.init_app()
    assert sys.path == before
    assert imported_orgs == [["splent_io"]]


def test_missing_product_pyproject_leaves_syspath_untouched(workspace, imported_orgs):
    os.remove(workspace["product"] / "pyproject.toml")
    before = list(sys.path)
    NamespaceManager.init_app()
    assert sys.path == before
    assert imported_orgs == [["splent_io"]]


def test_invalid_product_pyproject_does_not_raise(workspace, imported_orgs):
    (workspace["product"] / "pyproject.toml").write_text("[tool.splent\n")
    before = list(sys.path)
    NamespaceManager.init_app()
    assert sys.path == before
    assert imported_orgs == [["splent_io"]]


# ---------------------------------------------------------------------------
# _import_namespaces: warn, never raise (P14-30)
# ---------------------------------------------------------------------------


def test_unimportable_namespace_is_warned_not_raised(monkeypatch, caplog):
    imported = []

    def fake_import(name):
        imported.append(name)
        if name == "missing_org":
            raise ModuleNotFoundError(f"No module named {name!r}")
        return object()

    monkeypatch.setattr(nm_module.importlib, "import_module", fake_import)
    with caplog.at_level(logging.WARNING, logger=nm_module.__name__):
        NamespaceManager._import_namespaces(["missing_org", "present_org"])

    # The failure does not stop the next org from being imported.
    assert imported == ["missing_org", "present_org"]
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1
    assert "missing_org" in warnings[0].getMessage()


def test_import_error_inside_namespace_is_warned_not_raised(monkeypatch, caplog):
    def fake_import(name):
        raise ImportError("broken")

    monkeypatch.setattr(nm_module.importlib, "import_module", fake_import)
    with caplog.at_level(logging.WARNING, logger=nm_module.__name__):
        NamespaceManager._import_namespaces(["splent_io"])
    assert any("splent_io" in r.getMessage() for r in caplog.records)
