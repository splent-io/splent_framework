"""A product checked out in a folder that is not its name.

SPLENT_APP is the product (its package); SPLENT_APP_DIR the folder it lives
in, as the repository POPEYE holding the product popeye_app. Every path
the framework builds goes to the folder, every import to the package.
"""

import os

import pytest

from splent_framework.utils.path_utils import PathUtils, product_folder
from splent_framework.utils.pyproject_reader import PyprojectReader


@pytest.fixture
def popeye(tmp_path, monkeypatch):
    product = tmp_path / "POPEYE"
    (product / "src" / "popeye_app").mkdir(parents=True)
    (product / "docker").mkdir()
    (product / "pyproject.toml").write_text(
        '[project]\nname = "popeye_app"\nversion = "1.0.0"\n\n'
        '[tool.splent]\nfeatures = ["acme/OFELIA@v1.0.0"]\n'
    )
    monkeypatch.setenv("WORKING_DIR", str(tmp_path))
    monkeypatch.setenv("SPLENT_APP", "popeye_app")
    monkeypatch.setenv("SPLENT_APP_DIR", "POPEYE")
    return product


def test_the_folder_comes_from_splent_app_dir(popeye):
    assert product_folder() == "POPEYE"
    assert PathUtils.get_app_base_dir() == str(popeye)


def test_the_package_comes_from_splent_app(popeye):
    assert PathUtils.get_app_dir() == os.path.join(str(popeye), "src", "popeye_app")


def test_the_env_file_is_in_the_folder(popeye, monkeypatch):
    monkeypatch.delenv("SPLENT_ENV", raising=False)
    assert PathUtils.get_app_env_file().startswith(str(popeye / "docker"))


def test_the_active_pyproject_is_read_from_the_folder(popeye):
    assert PyprojectReader.for_active_app().name == "popeye_app"


def test_without_splent_app_dir_the_folder_is_the_name(popeye, monkeypatch):
    monkeypatch.delenv("SPLENT_APP_DIR")
    assert product_folder() == "popeye_app"


def test_a_blank_splent_app_dir_counts_as_unset(popeye, monkeypatch):
    monkeypatch.setenv("SPLENT_APP_DIR", "  ")
    assert product_folder() == "popeye_app"


def test_the_feature_manager_reads_the_features_of_the_folder(popeye):
    from splent_framework.managers.feature_manager import FeatureManager

    manager = FeatureManager.__new__(FeatureManager)
    assert manager.get_features() == ["acme/OFELIA@v1.0.0"]


def test_a_folder_that_holds_another_product_does_not_count(popeye, monkeypatch):
    """SPLENT_APP set for one process (a test, an override) beats the folder
    the workspace .env selected for another product."""
    monkeypatch.setenv("SPLENT_APP", "brutus_app")
    monkeypatch.setenv("SPLENT_APP_DIR", "POPEYE")

    assert product_folder() == "brutus_app"
