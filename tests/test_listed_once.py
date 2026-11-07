"""A feature's src/ is read once by the import system, not on every import."""

import importlib
import os
import pkgutil
import sys

import pytest

from splent_framework.managers.feature_loader import FeatureEntryParser
from splent_framework.managers.namespace_manager import NamespaceManager
from splent_framework.utils import listed_once


@pytest.fixture(autouse=True)
def import_state(monkeypatch):
    monkeypatch.setattr(listed_once, "_LISTED", set())
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.setattr(sys, "path_hooks", list(sys.path_hooks))
    monkeypatch.setattr(sys, "path_importer_cache", dict(sys.path_importer_cache))
    before = set(sys.modules)
    yield
    for name in set(sys.modules) - before:
        del sys.modules[name]


def _module(folder, name):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{name}.py").write_text(f"NAME = {name!r}\n")


def test_a_listed_directory_finds_what_it_holds(tmp_path):
    _module(tmp_path, "listed_a")
    listed_once.list_once(str(tmp_path))
    sys.path.insert(0, str(tmp_path))
    assert importlib.import_module("listed_a").NAME == "listed_a"


def test_a_name_it_did_not_hold_is_not_looked_for_until_caches_are_invalidated(
    tmp_path,
):
    _module(tmp_path, "listed_a")
    listed_once.list_once(str(tmp_path))
    sys.path.insert(0, str(tmp_path))
    importlib.import_module("listed_a")

    _module(tmp_path, "listed_b")
    assert sys.path_importer_cache[str(tmp_path)].find_spec("listed_b") is None

    importlib.invalidate_caches()
    assert importlib.import_module("listed_b").NAME == "listed_b"


def test_a_directory_not_listed_keeps_pythons_finder(tmp_path):
    _module(tmp_path, "plain_a")
    listed_once.list_once(str(tmp_path / "elsewhere"))
    sys.path.insert(0, str(tmp_path))
    importlib.import_module("plain_a")
    assert type(sys.path_importer_cache[str(tmp_path)]).__name__ == "FileFinder"


def test_its_modules_are_still_listed(tmp_path):
    _module(tmp_path, "listed_a")
    listed_once.list_once(str(tmp_path))
    assert [m.name for m in pkgutil.iter_modules([str(tmp_path)])] == ["listed_a"]


def test_a_declared_feature_and_its_org_folder_are_listed(tmp_path):
    src = tmp_path / "features" / "org_l" / "feat_l" / "src"
    package = src / "org_l" / "feat_l"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("NAME = 'feat_l'\n")
    ref = FeatureEntryParser().parse("org-l/feat_l")

    NamespaceManager._add_declared_features(str(tmp_path / "features"), [ref])

    assert importlib.import_module("org_l.feat_l").NAME == "feat_l"
    for folder in (src, src / "org_l"):
        finder = sys.path_importer_cache[str(folder)]
        assert isinstance(finder, listed_once._ListedOnce)
    assert os.path.realpath(sys.modules["org_l.feat_l"].__file__) == os.path.realpath(
        package / "__init__.py"
    )
