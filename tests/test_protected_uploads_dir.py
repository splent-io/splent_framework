"""
Tests for splent_framework.utils.path_utils.protected_uploads_dir

Covers:
- The app's PROTECTED_UPLOADS_DIR wins
- Then the environment variable, also without an app
- Then the app's instance/protected_uploads
- Without either an app or the variable, a clear error
"""

import os

import pytest
from flask import Flask

from splent_framework.utils.path_utils import protected_uploads_dir


@pytest.fixture
def app(tmp_path):
    return Flask("protected_uploads_test", instance_path=str(tmp_path / "instance"))


class TestProtectedUploadsDir:
    def test_the_app_config_wins(self, app, monkeypatch):
        monkeypatch.setenv("PROTECTED_UPLOADS_DIR", "/from/env")
        app.config["PROTECTED_UPLOADS_DIR"] = "/from/config"
        with app.app_context():
            assert protected_uploads_dir() == "/from/config"

    def test_the_environment_variable_without_config(self, app, monkeypatch):
        monkeypatch.setenv("PROTECTED_UPLOADS_DIR", "/from/env")
        app.config["PROTECTED_UPLOADS_DIR"] = ""
        with app.app_context():
            assert protected_uploads_dir() == "/from/env"

    def test_the_environment_variable_without_an_app(self, monkeypatch):
        monkeypatch.setenv("PROTECTED_UPLOADS_DIR", "/from/env")
        assert protected_uploads_dir() == "/from/env"

    def test_the_instance_folder_otherwise(self, app, monkeypatch):
        monkeypatch.delenv("PROTECTED_UPLOADS_DIR", raising=False)
        with app.app_context():
            assert protected_uploads_dir() == os.path.join(
                app.instance_path, "protected_uploads"
            )

    def test_it_does_not_create_the_folder(self, app, monkeypatch):
        monkeypatch.delenv("PROTECTED_UPLOADS_DIR", raising=False)
        with app.app_context():
            assert not os.path.exists(protected_uploads_dir())

    def test_an_error_without_app_or_variable(self, monkeypatch):
        monkeypatch.delenv("PROTECTED_UPLOADS_DIR", raising=False)
        with pytest.raises(RuntimeError, match="PROTECTED_UPLOADS_DIR"):
            protected_uploads_dir()
