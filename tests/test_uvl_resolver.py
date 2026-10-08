"""
Tests for uvl_resolver — finding a product's UVL model on disk: working
copy, cache keyed on the product's pin, and legacy [tool.splent.uvl].file,
in that order.
"""

import pytest

from splent_framework.utils.uvl_resolver import (
    cache_dir,
    doi_slug,
    find_spl_uvl,
    resolve_product_uvl,
)

DOI = "10.5281/zenodo.21610307"
OTHER_DOI = "10.5281/zenodo.99999999"

# profile => auth: auth must load (and migrate) first even though it is
# listed second in pyproject.toml.
UVL = """\
features
\tcms
\t\toptional
\t\t\tauth {org 'splent-io', package 'splent_feature_auth'}
\t\toptional
\t\t\tprofile {org 'splent-io', package 'splent_feature_profile'}
constraints
\tprofile => auth
"""


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def write_product(ws, spl=None, model=None, legacy_file=None, name="test_app"):
    product = ws / name
    product.mkdir(parents=True, exist_ok=True)
    text = '[project]\nname = "test_app"\nversion = "1.0.0"\n'
    text += "[project.optional-dependencies]\n"
    text += 'features = [\n    "splent-io/splent_feature_profile@v1.0.0",\n'
    text += '    "splent-io/splent_feature_auth@v1.0.0",\n]\n'
    text += "[tool.splent]\n"
    if spl:
        text += f'spl = "{spl}"\n'
    if model is not None:
        text += "[tool.splent.spl_model]\n"
        for key, value in model.items():
            text += f'{key} = "{value}"\n'
    if legacy_file:
        text += f'[tool.splent.uvl]\nfile = "{legacy_file}"\n'
    (product / "pyproject.toml").write_text(text)
    return product


def write_uvl(directory, filename="cms_spl.uvl", content=UVL):
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / filename
    path.write_text(content)
    return str(path)


def write_metadata(directory, doi):
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "metadata.toml").write_text(
        f'[spl]\nname = "cms_spl"\n\n[spl.uvl]\ndoi = "{doi}"\n'
    )


# ---------------------------------------------------------------------------
# Naming, identical to splent_cli.services.spl_store
# ---------------------------------------------------------------------------


class TestNaming:
    def test_doi_slug(self):
        assert doi_slug(DOI) == "10.5281_zenodo.21610307"
        assert doi_slug("  /10.1/a b:c/ ") == "10.1_a_b_c"

    def test_cache_dir_prefers_version_then_doi_then_name(self, tmp_path):
        root = tmp_path / ".splent_cache" / "spls"
        assert cache_dir(str(tmp_path), "cms_spl", "v2", DOI) == str(
            root / "cms_spl@v2"
        )
        assert cache_dir(str(tmp_path), "cms_spl", None, DOI) == str(
            root / "cms_spl@10.5281_zenodo.21610307"
        )
        assert cache_dir(str(tmp_path), "cms_spl") == str(root / "cms_spl")


# ---------------------------------------------------------------------------
# Each source on its own
# ---------------------------------------------------------------------------


class TestSources:
    def test_working_copy_with_spl_suffix_stripped(self, tmp_path):
        expected = write_uvl(tmp_path / "splent_spl_cms")
        assert find_spl_uvl(str(tmp_path), "cms_spl") == expected

    def test_working_copy_literal_name(self, tmp_path):
        expected = write_uvl(tmp_path / "splent_spl_cms_spl")
        assert find_spl_uvl(str(tmp_path), "cms_spl") == expected

    def test_working_copy_with_differently_named_uvl(self, tmp_path):
        expected = write_uvl(tmp_path / "splent_spl_cms", "published_name.uvl")
        assert find_spl_uvl(str(tmp_path), "cms_spl") == expected

    def test_cache_keyed_on_version(self, tmp_path):
        expected = write_uvl(tmp_path / ".splent_cache" / "spls" / "cms_spl@v2")
        assert find_spl_uvl(str(tmp_path), "cms_spl", version="v2") == expected

    def test_cache_keyed_on_doi_slug(self, tmp_path):
        leaf = f"cms_spl@{doi_slug(DOI)}"
        expected = write_uvl(tmp_path / ".splent_cache" / "spls" / leaf)
        assert find_spl_uvl(str(tmp_path), "cms_spl", doi=DOI) == expected

    def test_any_cache_entry_when_no_version_pinned(self, tmp_path):
        expected = write_uvl(tmp_path / ".splent_cache" / "spls" / "cms_spl@v1")
        assert find_spl_uvl(str(tmp_path), "cms_spl") == expected

    def test_a_leftover_splent_catalog_directory_is_ignored(self, tmp_path):
        write_uvl(tmp_path / "splent_catalog" / "cms_spl")
        assert find_spl_uvl(str(tmp_path), "cms_spl") is None

    def test_nothing_on_disk(self, tmp_path):
        assert find_spl_uvl(str(tmp_path), "cms_spl", version="v2", doi=DOI) is None


# ---------------------------------------------------------------------------
# Precedence
# ---------------------------------------------------------------------------


class TestPrecedence:
    def test_working_copy_beats_cache(self, tmp_path):
        expected = write_uvl(tmp_path / "splent_spl_cms")
        write_uvl(tmp_path / ".splent_cache" / "spls" / "cms_spl@v2")
        assert find_spl_uvl(str(tmp_path), "cms_spl", version="v2") == expected

    def test_stripped_working_copy_beats_literal(self, tmp_path):
        expected = write_uvl(tmp_path / "splent_spl_cms")
        write_uvl(tmp_path / "splent_spl_cms_spl")
        assert find_spl_uvl(str(tmp_path), "cms_spl") == expected

    def test_empty_working_copy_falls_through_to_cache(self, tmp_path):
        (tmp_path / "splent_spl_cms").mkdir()
        expected = write_uvl(tmp_path / ".splent_cache" / "spls" / "cms_spl@v2")
        assert find_spl_uvl(str(tmp_path), "cms_spl", version="v2") == expected

    def test_pinned_version_beats_other_cached_versions(self, tmp_path):
        spls = tmp_path / ".splent_cache" / "spls"
        write_uvl(spls / "cms_spl@v1")
        expected = write_uvl(spls / "cms_spl@v2")
        write_uvl(spls / f"cms_spl@{doi_slug(DOI)}")
        assert find_spl_uvl(str(tmp_path), "cms_spl", version="v2", doi=DOI) == (
            expected
        )

    def test_pinned_doi_beats_other_cached_entries(self, tmp_path):
        spls = tmp_path / ".splent_cache" / "spls"
        write_uvl(spls / "cms_spl@v1")
        expected = write_uvl(spls / f"cms_spl@{doi_slug(DOI)}")
        assert find_spl_uvl(str(tmp_path), "cms_spl", doi=DOI) == expected

    def test_cache_entry_recording_another_doi_is_skipped(self, tmp_path):
        spls = tmp_path / ".splent_cache" / "spls"
        write_uvl(spls / "cms_spl@v1")
        write_metadata(spls / "cms_spl@v1", OTHER_DOI)
        expected = write_uvl(spls / "cms_spl@v3")
        write_metadata(spls / "cms_spl@v3", DOI)
        assert find_spl_uvl(str(tmp_path), "cms_spl", doi=DOI) == expected

    def test_other_version_not_used_when_version_pinned(self, tmp_path):
        # Mirrors the CLI: a pinned version is never served by another one.
        write_uvl(tmp_path / ".splent_cache" / "spls" / "cms_spl@v1")
        assert find_spl_uvl(str(tmp_path), "cms_spl", version="v2") is None


# ---------------------------------------------------------------------------
# resolve_product_uvl: reading the pin from the product
# ---------------------------------------------------------------------------


class TestResolveProductUvl:
    def test_uses_pin_from_pyproject(self, tmp_path):
        spls = tmp_path / ".splent_cache" / "spls"
        write_uvl(spls / "cms_spl@v1")
        expected = write_uvl(spls / f"cms_spl@{doi_slug(DOI)}")
        product = write_product(
            tmp_path, spl="cms_spl", model={"doi": DOI, "version": ""}
        )
        assert resolve_product_uvl(str(product), str(tmp_path)) == expected

    def test_uses_pinned_version(self, tmp_path):
        spls = tmp_path / ".splent_cache" / "spls"
        write_uvl(spls / f"cms_spl@{doi_slug(DOI)}")
        expected = write_uvl(spls / "cms_spl@v2")
        product = write_product(
            tmp_path, spl="cms_spl", model={"doi": DOI, "version": "v2"}
        )
        assert resolve_product_uvl(str(product), str(tmp_path)) == expected

    def test_workspace_defaults_to_working_dir(self, tmp_path, monkeypatch):
        monkeypatch.setenv("WORKING_DIR", str(tmp_path))
        expected = write_uvl(tmp_path / "splent_spl_cms")
        product = write_product(tmp_path, spl="cms_spl")
        assert resolve_product_uvl(str(product)) == expected

    def test_legacy_uvl_file_when_spl_not_found(self, tmp_path):
        product = write_product(tmp_path, spl="cms_spl", legacy_file="app.uvl")
        assert resolve_product_uvl(str(product), str(tmp_path)) == str(
            product / "uvl" / "app.uvl"
        )

    def test_legacy_uvl_file_without_spl(self, tmp_path):
        product = write_product(tmp_path, legacy_file="app.uvl")
        write_uvl(product / "uvl", "app.uvl")
        assert resolve_product_uvl(str(product), str(tmp_path)) == str(
            product / "uvl" / "app.uvl"
        )

    def test_none_when_nothing_declared(self, tmp_path):
        product = write_product(tmp_path, spl="cms_spl")
        assert resolve_product_uvl(str(product), str(tmp_path)) is None

    def test_none_without_pyproject(self, tmp_path):
        assert resolve_product_uvl(str(tmp_path / "missing"), str(tmp_path)) is None


# ---------------------------------------------------------------------------
# P14-07: a product that names its SPL but has no model on disk (a built
# image ships neither the SPL working copy nor .splent_cache) loads features
# in pyproject order. That has to be visible at WARNING, not debug.
# ---------------------------------------------------------------------------


class TestMissingModelWarning:
    LOGGER = "splent_framework.utils.uvl_resolver"

    def _warnings(self, caplog):
        return [
            r.getMessage()
            for r in caplog.records
            if r.name == self.LOGGER and r.levelname == "WARNING"
        ]

    def test_warns_when_spl_set_and_no_model_found(self, tmp_path, caplog):
        product = write_product(tmp_path, spl="cms_spl")
        caplog.set_level("DEBUG", logger=self.LOGGER)
        assert resolve_product_uvl(str(product), str(tmp_path)) is None
        warnings = self._warnings(caplog)
        assert len(warnings) == 1
        assert "cms_spl" in warnings[0]
        assert "pyproject.toml order" in warnings[0]

    def test_warns_when_legacy_file_is_missing_too(self, tmp_path, caplog):
        product = write_product(tmp_path, spl="cms_spl", legacy_file="app.uvl")
        caplog.set_level("DEBUG", logger=self.LOGGER)
        resolve_product_uvl(str(product), str(tmp_path))
        assert len(self._warnings(caplog)) == 1

    def test_no_warning_when_legacy_file_ships_with_the_product(self, tmp_path, caplog):
        product = write_product(tmp_path, spl="cms_spl", legacy_file="cms_spl.uvl")
        expected = write_uvl(product / "uvl")
        caplog.set_level("DEBUG", logger=self.LOGGER)
        assert resolve_product_uvl(str(product), str(tmp_path)) == expected
        assert self._warnings(caplog) == []

    def test_no_warning_when_model_found(self, tmp_path, caplog):
        write_uvl(tmp_path / "splent_spl_cms")
        product = write_product(tmp_path, spl="cms_spl")
        caplog.set_level("DEBUG", logger=self.LOGGER)
        resolve_product_uvl(str(product), str(tmp_path))
        assert self._warnings(caplog) == []

    def test_no_warning_without_spl(self, tmp_path, caplog):
        product = write_product(tmp_path)
        caplog.set_level("DEBUG", logger=self.LOGGER)
        resolve_product_uvl(str(product), str(tmp_path))
        assert self._warnings(caplog) == []


# ---------------------------------------------------------------------------
# Call sites: feature load order and migration order follow the UVL
# ---------------------------------------------------------------------------


@pytest.fixture
def cached_model_workspace(tmp_path, monkeypatch):
    """Product pinning cms_spl by DOI, model only in .splent_cache/spls."""
    monkeypatch.setenv("WORKING_DIR", str(tmp_path))
    monkeypatch.setenv("SPLENT_APP", "test_app")
    monkeypatch.delenv("SPLENT_ENV", raising=False)
    product = write_product(tmp_path, spl="cms_spl", model={"doi": DOI})
    uvl = write_uvl(tmp_path / ".splent_cache" / "spls" / f"cms_spl@{doi_slug(DOI)}")
    return tmp_path, product, uvl


class TestCallSites:
    def test_feature_manager_resolves_cached_model(self, cached_model_workspace):
        from splent_framework.managers.feature_manager import FeatureManager

        _, product, uvl = cached_model_workspace
        manager = FeatureManager(app=None)
        assert manager._resolve_uvl_path(str(product)) == uvl

    def test_migration_order_follows_cached_model(
        self, cached_model_workspace, monkeypatch
    ):
        from splent_framework.managers.migration_manager import MigrationManager

        tmp_path, _, _ = cached_model_workspace
        monkeypatch.setattr(
            MigrationManager,
            "get_feature_migration_dir",
            staticmethod(lambda name: str(tmp_path)),
        )
        dirs = MigrationManager.get_all_feature_migration_dirs()
        assert list(dirs) == ["splent_feature_auth", "splent_feature_profile"]
