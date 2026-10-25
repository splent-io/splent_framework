"""
Tests for splent_framework.configuration.configuration.get_app_version

Covers:
- A .version file in WORKING_DIR wins
- Without it, the version of the installed product package (SPLENT_APP)
- For an editable install, the version its checkout's pyproject.toml declares
- Without either, "unknown"
"""

import json

from splent_framework.configuration import configuration
from splent_framework.configuration.configuration import get_app_version


class _Dist:
    """An installed distribution as importlib.metadata gives it."""

    def __init__(self, version, direct_url=None):
        self.version = version
        self._direct_url = direct_url

    def read_text(self, filename):
        if filename == "direct_url.json" and self._direct_url is not None:
            return json.dumps(self._direct_url)
        return None


def _installed(monkeypatch, *dists, name="my_product"):
    monkeypatch.setattr(
        configuration.metadata,
        "distributions",
        lambda **kw: list(dists) if kw.get("name") == name else [],
    )


def _editable(path):
    return {"url": f"file://{path}", "dir_info": {"editable": True}}


def _checkout(tmp_path, version, name="my_product"):
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    (checkout / "pyproject.toml").write_text(
        f'[project]\nname = "{name}"\nversion = "{version}"\n'
    )
    return checkout


class TestGetAppVersion:
    def test_version_file_wins(self, tmp_path, monkeypatch):
        (tmp_path / ".version").write_text("v2.4.0\n")
        monkeypatch.setenv("WORKING_DIR", str(tmp_path))
        monkeypatch.setenv("SPLENT_APP", "splent_framework")
        assert get_app_version() == "v2.4.0"

    def test_falls_back_to_the_installed_product_package(self, tmp_path, monkeypatch):
        monkeypatch.setenv("WORKING_DIR", str(tmp_path))
        monkeypatch.setenv("SPLENT_APP", "my_product")
        _installed(monkeypatch, _Dist("1.3.0"))
        assert get_app_version() == "1.3.0"

    def test_an_editable_install_is_its_checkout(self, tmp_path, monkeypatch):
        """pip keeps the version of the day the product was installed, and
        every release since moved the checkout on."""
        monkeypatch.setenv("WORKING_DIR", str(tmp_path))
        monkeypatch.setenv("SPLENT_APP", "my_product")
        checkout = _checkout(tmp_path, "1.5.0")
        _installed(monkeypatch, _Dist("1.3.0", _editable(checkout)))
        assert get_app_version() == "1.5.0"

    def test_the_record_pip_keeps_behind_an_egg_info(self, tmp_path, monkeypatch):
        """setuptools' egg-info in the checkout's src/ comes first on the
        path and says nothing of where the product was installed from."""
        monkeypatch.setenv("WORKING_DIR", str(tmp_path))
        monkeypatch.setenv("SPLENT_APP", "my_product")
        checkout = _checkout(tmp_path, "1.5.0")
        _installed(monkeypatch, _Dist("1.3.0"), _Dist("1.3.0", _editable(checkout)))
        assert get_app_version() == "1.5.0"

    def test_a_checkout_of_another_project_is_not_read(self, tmp_path, monkeypatch):
        monkeypatch.setenv("WORKING_DIR", str(tmp_path))
        monkeypatch.setenv("SPLENT_APP", "my_product")
        checkout = _checkout(tmp_path, "9.9.9", name="something_else")
        _installed(monkeypatch, _Dist("1.3.0", _editable(checkout)))
        assert get_app_version() == "1.3.0"

    def test_unknown_when_the_product_is_not_installed(self, tmp_path, monkeypatch):
        monkeypatch.setenv("WORKING_DIR", str(tmp_path))
        monkeypatch.setenv("SPLENT_APP", "not_an_installed_product")
        _installed(monkeypatch)
        assert get_app_version() == "unknown"

    def test_unknown_without_a_product(self, tmp_path, monkeypatch):
        monkeypatch.setenv("WORKING_DIR", str(tmp_path))
        monkeypatch.delenv("SPLENT_APP", raising=False)
        assert get_app_version() == "unknown"
