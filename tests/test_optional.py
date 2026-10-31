"""A module of a feature the product may not have (splent_framework.optional)."""

import sys

import pytest

from splent_framework.optional import optional_attr, optional_module


def test_a_feature_that_is_not_installed_is_none():
    assert optional_module("splent_io.splent_feature_nowhere.registry") is None
    assert optional_module("nowhere_at_all") is None


def test_a_module_that_is_there_is_answered():
    assert optional_module("json") is sys.modules["json"]
    assert optional_attr("json", "dumps") is sys.modules["json"].dumps
    assert optional_attr("json", "not_there", default=7) == 7
    assert optional_attr("splent_io.splent_feature_nowhere.x", "y") is None


def test_a_feature_that_is_there_and_broken_says_so(tmp_path, monkeypatch):
    package = tmp_path / "half_installed"
    package.mkdir()
    (package / "__init__.py").write_text("import a_package_nobody_installed\n")
    monkeypatch.syspath_prepend(str(tmp_path))

    with pytest.raises(ModuleNotFoundError) as error:
        optional_module("half_installed")
    assert error.value.name == "a_package_nobody_installed"
