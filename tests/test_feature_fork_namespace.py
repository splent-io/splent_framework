"""A feature forked to another organization keeps the package of the original.

``my-team/splent_feature_x`` is stored under ``my_team`` and its code is still
``src/splent_io/splent_feature_x``. The namespace is read from the code.
"""

import importlib
import os
import sys
import uuid

import pytest

from splent_framework.managers.feature_loader import (
    FeatureEntryParser,
    FeatureError,
    FeatureLoader,
)
from splent_framework.managers.migration_manager import MigrationManager
from splent_framework.managers.namespace_manager import NamespaceManager
from splent_framework.utils.feature_package import (
    installed_namespace,
    source_namespace,
)

ENTRY = "gitlab.com/my-team/splent_feature_x@v1.0.0"
NAME = "splent_feature_x"


class StubIntegrator:
    strict = True

    def __init__(self):
        self.calls = []

    def integrate(self, module, import_name):
        self.calls.append((module.WHERE, import_name))


@pytest.fixture
def original(monkeypatch):
    """The namespace of the original, unique so nothing is already imported."""
    namespace = f"orig_{uuid.uuid4().hex[:10]}"
    saved = list(sys.path)
    yield namespace
    sys.path[:] = saved
    for mod in list(sys.modules):
        if mod.split(".")[0] == namespace:
            del sys.modules[mod]
    importlib.invalidate_caches()


def package(root, namespace, where="fork"):
    folder = root / namespace / NAME
    (folder / "migrations").mkdir(parents=True)
    (folder / "__init__.py").write_text(f"WHERE = {where!r}\n")
    importlib.invalidate_caches()
    return folder


@pytest.fixture
def product(tmp_path, monkeypatch):
    folder = tmp_path / "shop"
    (folder / "features").mkdir(parents=True)
    (folder / "pyproject.toml").write_text(
        f'[project]\nname = "shop"\n[tool.splent]\nfeatures = ["{ENTRY}"]\n'
    )
    monkeypatch.setenv("WORKING_DIR", str(tmp_path))
    monkeypatch.setenv("SPLENT_APP", "shop")
    monkeypatch.delenv("SPLENT_ENV", raising=False)
    return folder


def linked(product):
    return product / "features" / "my_team" / f"{NAME}@v1.0.0"


def test_the_loader_imports_the_fork_by_its_own_package(product, original):
    package(linked(product) / "src", original)
    integrator = StubIntegrator()
    FeatureLoader(str(product / "features"), integrator).load(
        FeatureEntryParser().parse(ENTRY)
    )
    assert integrator.calls == [("fork", f"{original}.{NAME}")]


def test_a_fork_installed_in_an_image_is_found_without_its_folder(
    product, original, tmp_path
):
    site = tmp_path / "site-packages"
    package(site, original)
    sys.path.insert(0, str(site))
    integrator = StubIntegrator()
    FeatureLoader(str(product / "features"), integrator).load(
        FeatureEntryParser().parse(ENTRY)
    )
    assert integrator.calls == [("fork", f"{original}.{NAME}")]


def test_the_namespace_imported_at_boot_is_the_code_s(product, original, caplog):
    package(linked(product) / "src", original)
    NamespaceManager.init_app()
    assert original in sys.modules
    assert "my_team" not in caplog.text


def test_the_migrations_of_a_fork_are_found(product, original, tmp_path):
    folder = package(linked(product) / "src", original)
    assert MigrationManager.get_feature_migration_dir(NAME) == str(
        folder / "migrations"
    )


def test_the_migrations_of_an_installed_fork_are_found(product, original, tmp_path):
    site = tmp_path / "site-packages"
    folder = package(site, original)
    sys.path.insert(0, str(site))
    assert MigrationManager.get_feature_migration_dir(NAME) == str(
        folder / "migrations"
    )


def test_an_organization_s_own_package_wins(tmp_path):
    package(tmp_path / "src", "acme")
    package(tmp_path / "src", "splent_io")
    assert source_namespace(str(tmp_path), NAME, "acme") == "acme"


def test_two_foreign_packages_are_not_guessed_between(tmp_path):
    package(tmp_path / "src", "acme")
    package(tmp_path / "src", "splent_io")
    assert source_namespace(str(tmp_path), NAME, "my_team") is None


def test_nothing_installed_leaves_the_reference_alone(monkeypatch):
    monkeypatch.setattr(sys, "path", ["", os.sep + "nowhere"])
    assert installed_namespace(NAME, "my_team") is None
    ref = FeatureEntryParser().parse(ENTRY)
    assert ref.located(None) == ref
    assert ref.import_name() == f"my_team.{NAME}"


def test_a_missing_package_still_names_the_folder_expected(tmp_path, product):
    (linked(product) / "src").mkdir(parents=True)
    with pytest.raises(FeatureError, match="my_team"):
        FeatureLoader(str(product / "features"), StubIntegrator()).load(
            FeatureEntryParser().parse(ENTRY)
        )
