"""FeatureLoader.load: local link, pip-installed fallback, and which copy ran.

Every production image depends on the fallback: the feature links dangle
there, the validator fails, and the loader imports the package pip put in
site-packages. In development the same fallback hid a broken pinned link: the
loader imported whatever copy of the feature came first on sys.path (often
the editable working copy at the workspace root) and said nothing, and when
nothing was importable it failed with "No module named ..." and no hint of
the broken link.
"""

import importlib
import logging
import os
import sys
import uuid

import pytest

from splent_framework.managers.feature_loader import (
    FeatureEntryParser,
    FeatureError,
    FeatureLoader,
    FeatureStructureValidator,
)

LOGGER = "splent_framework.managers.feature_loader"


class StubIntegrator:
    def __init__(self, strict=False):
        self.strict = strict
        self.calls = []

    def integrate(self, module, import_name):
        self.calls.append((module, import_name))


@pytest.fixture
def org(monkeypatch):
    org = f"u3l_{uuid.uuid4().hex[:10]}"
    saved_path = list(sys.path)
    yield org
    sys.path[:] = saved_path
    for mod in list(sys.modules):
        if mod == org or mod.startswith(org + "."):
            del sys.modules[mod]
    importlib.invalidate_caches()


def _write_package(src_root, org, name, marker, extra=None):
    pkg = src_root / org / name
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text(f"WHERE = {marker!r}\n")
    for filename, body in (extra or {}).items():
        (pkg / filename).write_text(body)
    importlib.invalidate_caches()
    return pkg


def _features_dir(tmp_path, org):
    path = tmp_path / "product" / "features" / org
    path.mkdir(parents=True)
    return path.parent


def _ref(org, entry="splent_feature_x@v1.0.0"):
    return FeatureEntryParser().parse(f"{org}/{entry}")


def _warnings(caplog):
    return [
        r.getMessage()
        for r in caplog.records
        if r.name == LOGGER and r.levelno >= logging.WARNING
    ]


# ---------------------------------------------------------------------------
# P14-18: the two load paths and the validator
# ---------------------------------------------------------------------------


def test_load_without_local_dir_imports_installed_package(
    tmp_path, org, monkeypatch, caplog
):
    site = tmp_path / "venv" / "lib" / "python3.12" / "site-packages"
    _write_package(site, org, "splent_feature_x", "installed")
    monkeypatch.syspath_prepend(str(site))
    features_dir = _features_dir(tmp_path, org)
    integrator = StubIntegrator()
    path_before = list(sys.path)

    with caplog.at_level(logging.DEBUG, logger=LOGGER):
        FeatureLoader(str(features_dir), integrator).load(_ref(org))

    module = sys.modules[f"{org}.splent_feature_x"]
    assert module.WHERE == "installed"
    assert integrator.calls == [(module, f"{org}.splent_feature_x")]
    assert sys.path == path_before
    assert _warnings(caplog) == []


def test_load_with_local_dir_adds_src_to_syspath(tmp_path, org):
    features_dir = _features_dir(tmp_path, org)
    feature_dir = features_dir / org / "splent_feature_x@v1.0.0"
    _write_package(
        feature_dir / "src",
        org,
        "splent_feature_x",
        "pinned",
        extra={"routes.py": "ROUTES = True\n"},
    )
    integrator = StubIntegrator(strict=True)

    FeatureLoader(str(features_dir), integrator).load(_ref(org))

    src_root = os.path.abspath(feature_dir / "src")
    assert sys.path[0] == src_root
    module = sys.modules[f"{org}.splent_feature_x"]
    assert module.WHERE == "pinned"
    assert module.__file__.startswith(src_root + os.sep)
    assert f"{org}.splent_feature_x.routes" in sys.modules
    assert integrator.calls == [(module, f"{org}.splent_feature_x")]


def test_validator_reports_missing_src_then_namespace_then_package(tmp_path, org):
    validator = FeatureStructureValidator()
    ref = _ref(org)
    feature_dir = tmp_path / "splent_feature_x@v1.0.0"
    feature_dir.mkdir()

    with pytest.raises(FeatureError, match="Missing src/ in feature"):
        validator.validate(str(feature_dir), ref)

    (feature_dir / "src").mkdir()
    with pytest.raises(FeatureError, match="Missing namespace folder"):
        validator.validate(str(feature_dir), ref)

    (feature_dir / "src" / org).mkdir()
    with pytest.raises(FeatureError, match="Feature package not found"):
        validator.validate(str(feature_dir), ref)

    (feature_dir / "src" / org / "splent_feature_x").mkdir()
    src_root, org_ns_dir, pkg_dir = validator.validate(str(feature_dir), ref)
    assert src_root == os.path.join(str(feature_dir), "src")
    assert org_ns_dir == os.path.join(src_root, org)
    assert pkg_dir == os.path.join(org_ns_dir, "splent_feature_x")


# ---------------------------------------------------------------------------
# P14-04: a broken pinned link must not go unnoticed
# ---------------------------------------------------------------------------


def _dangling_pin(features_dir, org):
    link = features_dir / org / "splent_feature_x@v1.0.0"
    os.symlink(features_dir.parent / ".splent_cache" / "gone", link)
    return link


def _workspace_copy(tmp_path, org, monkeypatch):
    src = tmp_path / "workspace" / "splent_feature_x" / "src"
    _write_package(src, org, "splent_feature_x", "workspace-editable")
    monkeypatch.syspath_prepend(str(src))
    return src


def test_pinned_feature_with_dangling_link_warns_when_a_workspace_copy_loads(
    tmp_path, org, monkeypatch, caplog
):
    features_dir = _features_dir(tmp_path, org)
    link = _dangling_pin(features_dir, org)
    _workspace_copy(tmp_path, org, monkeypatch)

    with caplog.at_level(logging.WARNING, logger=LOGGER):
        FeatureLoader(str(features_dir), StubIntegrator()).load(_ref(org))

    warnings = _warnings(caplog)
    assert len(warnings) == 1
    assert str(link) in warnings[0]
    assert "workspace" in warnings[0]


def test_strict_refuses_a_copy_other_than_the_pinned_one(tmp_path, org, monkeypatch):
    features_dir = _features_dir(tmp_path, org)
    link = _dangling_pin(features_dir, org)
    _workspace_copy(tmp_path, org, monkeypatch)
    integrator = StubIntegrator(strict=True)

    with pytest.raises(FeatureError) as raised:
        FeatureLoader(str(features_dir), integrator).load(_ref(org))

    assert str(link) in str(raised.value)
    assert integrator.calls == []


def test_module_imported_earlier_from_another_copy_is_reported(
    tmp_path, org, monkeypatch, caplog
):
    """The link is fine, but something imported the feature before its turn."""
    features_dir = _features_dir(tmp_path, org)
    feature_dir = features_dir / org / "splent_feature_x@v1.0.0"
    _write_package(feature_dir / "src", org, "splent_feature_x", "pinned")
    _workspace_copy(tmp_path, org, monkeypatch)
    importlib.import_module(f"{org}.splent_feature_x")

    with caplog.at_level(logging.WARNING, logger=LOGGER):
        FeatureLoader(str(features_dir), StubIntegrator()).load(_ref(org))

    warnings = _warnings(caplog)
    assert len(warnings) == 1
    assert str(feature_dir / "src") in warnings[0]


def test_dangling_link_with_site_packages_copy_is_quiet(
    tmp_path, org, monkeypatch, caplog
):
    """The production image: every link dangles and pip installed the feature."""
    features_dir = _features_dir(tmp_path, org)
    _dangling_pin(features_dir, org)
    site = tmp_path / "usr" / "lib" / "python3.12" / "site-packages"
    _write_package(site, org, "splent_feature_x", "installed")
    monkeypatch.syspath_prepend(str(site))
    integrator = StubIntegrator(strict=True)

    with caplog.at_level(logging.DEBUG, logger=LOGGER):
        FeatureLoader(str(features_dir), integrator).load(_ref(org))

    assert sys.modules[f"{org}.splent_feature_x"].WHERE == "installed"
    assert _warnings(caplog) == []
    assert len(integrator.calls) == 1


def test_import_failure_after_broken_link_names_the_link(tmp_path, org):
    features_dir = _features_dir(tmp_path, org)
    link = _dangling_pin(features_dir, org)

    with pytest.raises(FeatureError) as raised:
        FeatureLoader(str(features_dir), StubIntegrator()).load(_ref(org))

    message = str(raised.value)
    assert message.startswith(f"Cannot import {org}.splent_feature_x")
    assert "Missing src/" in message
    assert str(link) in message
    assert isinstance(raised.value.__cause__, FeatureError)


def test_import_failure_without_any_link_names_the_expected_path(tmp_path, org):
    features_dir = _features_dir(tmp_path, org)

    with pytest.raises(FeatureError) as raised:
        FeatureLoader(str(features_dir), StubIntegrator()).load(_ref(org))

    message = str(raised.value)
    assert message.startswith(f"Cannot import {org}.splent_feature_x")
    assert "Feature link not found" in message
