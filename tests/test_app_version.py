"""
Tests for splent_framework.configuration.configuration.get_app_version

Covers:
- A .version file in WORKING_DIR wins
- Without it, the version of the installed product package (SPLENT_APP)
- Without either, "unknown"
"""

from importlib import metadata

from splent_framework.configuration import configuration
from splent_framework.configuration.configuration import get_app_version


class TestGetAppVersion:
    def test_version_file_wins(self, tmp_path, monkeypatch):
        (tmp_path / ".version").write_text("v2.4.0\n")
        monkeypatch.setenv("WORKING_DIR", str(tmp_path))
        monkeypatch.setenv("SPLENT_APP", "splent_framework")
        assert get_app_version() == "v2.4.0"

    def test_falls_back_to_the_installed_product_package(self, tmp_path, monkeypatch):
        monkeypatch.setenv("WORKING_DIR", str(tmp_path))
        monkeypatch.setenv("SPLENT_APP", "my_product")
        monkeypatch.setattr(
            configuration.metadata,
            "version",
            lambda name: "1.3.0" if name == "my_product" else None,
        )
        assert get_app_version() == "1.3.0"

    def test_unknown_when_the_product_is_not_installed(self, tmp_path, monkeypatch):
        monkeypatch.setenv("WORKING_DIR", str(tmp_path))
        monkeypatch.setenv("SPLENT_APP", "not_an_installed_product")

        def missing(name):
            raise metadata.PackageNotFoundError(name)

        monkeypatch.setattr(configuration.metadata, "version", missing)
        assert get_app_version() == "unknown"

    def test_unknown_without_a_product(self, tmp_path, monkeypatch):
        monkeypatch.setenv("WORKING_DIR", str(tmp_path))
        monkeypatch.delenv("SPLENT_APP", raising=False)
        assert get_app_version() == "unknown"
