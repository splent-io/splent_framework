"""
Tests for NamespaceManager private helpers, in isolation with tmp_path.

The behaviour of init_app on a full workspace (declared features only, no
writes into the cache, warn-not-raise) is covered in
test_u5_namespace_manager.py.
"""

import os
import sys

import pytest

from splent_framework.managers.feature_loader import FeatureEntryParser
from splent_framework.managers.namespace_manager import NamespaceManager


@pytest.fixture
def clean_syspath():
    saved = list(sys.path)
    yield
    sys.path[:] = saved


def _product(tmp_path, body):
    product = tmp_path / "app"
    product.mkdir()
    (product / "pyproject.toml").write_text(body)
    return product


# ---------------------------------------------------------------------------
# _declared_features
# ---------------------------------------------------------------------------


class TestDeclaredFeatures:
    def test_reads_base_and_env_features(self, tmp_path, monkeypatch):
        _product(
            tmp_path,
            '[tool.splent]\nfeatures = ["org-a/feat_a@v1.0.0"]\n'
            'features_dev = ["feat_b"]\nfeatures_prod = ["feat_c"]\n',
        )
        monkeypatch.setenv("SPLENT_APP", "app")
        monkeypatch.setenv("SPLENT_ENV", "dev")
        refs = NamespaceManager._declared_features(str(tmp_path))
        assert [(r.org_safe, r.name, r.version) for r in refs] == [
            ("org_a", "feat_a", "v1.0.0"),
            ("splent_io", "feat_b", None),
        ]

    def test_no_splent_app_returns_empty(self, tmp_path, monkeypatch):
        monkeypatch.delenv("SPLENT_APP", raising=False)
        assert NamespaceManager._declared_features(str(tmp_path)) == []

    def test_missing_pyproject_returns_empty(self, tmp_path, monkeypatch):
        monkeypatch.setenv("SPLENT_APP", "nowhere")
        assert NamespaceManager._declared_features(str(tmp_path)) == []

    def test_invalid_pyproject_returns_empty(self, tmp_path, monkeypatch):
        _product(tmp_path, "[tool.splent\n")
        monkeypatch.setenv("SPLENT_APP", "app")
        assert NamespaceManager._declared_features(str(tmp_path)) == []

    def test_invalid_entry_is_skipped(self, tmp_path, monkeypatch):
        _product(tmp_path, '[tool.splent]\nfeatures = ["org/@v1", "feat_a"]\n')
        monkeypatch.setenv("SPLENT_APP", "app")
        monkeypatch.delenv("SPLENT_ENV", raising=False)
        refs = NamespaceManager._declared_features(str(tmp_path))
        assert [r.name for r in refs] == ["feat_a"]


# ---------------------------------------------------------------------------
# _add_declared_features
# ---------------------------------------------------------------------------


class TestAddDeclaredFeatures:
    def test_adds_resolved_src_root(self, tmp_path, clean_syspath):
        src = tmp_path / "features" / "org_a" / "feat_a@v1.0.0" / "src"
        (src / "org_a" / "feat_a").mkdir(parents=True)
        ref = FeatureEntryParser().parse("org-a/feat_a@v1.0.0")
        NamespaceManager._add_declared_features(str(tmp_path / "features"), [ref])
        assert str(src) in sys.path

    def test_does_not_add_duplicate(self, tmp_path, clean_syspath):
        src = tmp_path / "features" / "org_a" / "feat_a" / "src"
        (src / "org_a" / "feat_a").mkdir(parents=True)
        ref = FeatureEntryParser().parse("org-a/feat_a")
        features_dir = str(tmp_path / "features")
        NamespaceManager._add_declared_features(features_dir, [ref])
        NamespaceManager._add_declared_features(features_dir, [ref])
        assert sys.path.count(str(src)) == 1

    def test_unresolvable_feature_leaves_syspath_unchanged(
        self, tmp_path, clean_syspath
    ):
        before = list(sys.path)
        ref = FeatureEntryParser().parse("org-a/feat_a@v1.0.0")
        NamespaceManager._add_declared_features(str(tmp_path / "features"), [ref])
        assert sys.path == before

    def test_feature_without_package_dir_is_skipped(self, tmp_path, clean_syspath):
        # A link whose src/ lacks the package: layout check fails, skipped.
        os.makedirs(tmp_path / "features" / "org_a" / "feat_a" / "src")
        before = list(sys.path)
        ref = FeatureEntryParser().parse("org-a/feat_a")
        NamespaceManager._add_declared_features(str(tmp_path / "features"), [ref])
        assert sys.path == before
