"""
Tests for ConfigManager.init_app — verifies it returns the manager instance.
"""

import pytest
from flask import Flask
from splent_framework.configuration.default_config import (
    DevelopmentConfig,
    ProductionConfig,
    TestingConfig,
)
from splent_framework.managers.config_manager import ConfigManager


@pytest.fixture
def app(monkeypatch):
    monkeypatch.setenv("SPLENT_APP", "nonexistent_app")
    app = Flask(__name__)
    return app


class TestConfigManagerInitApp:
    def test_init_app_returns_manager_instance(self, app):
        manager = ConfigManager.init_app(app, config_name="development")
        assert manager is not None
        assert isinstance(manager, ConfigManager)

    def test_init_app_loads_config(self, app):
        ConfigManager.init_app(app, config_name="development")
        # Flask always has a DEBUG key (False); the development profile
        # is what turns it on.
        assert app.config["DEBUG"] is True


class TestNoProfileSetsSessionType:
    """SESSION_TYPE comes from a session feature, never from the framework
    defaults: a profile that set it would pick the backend for the product."""

    def test_testing_config(self):
        assert not hasattr(TestingConfig(), "SESSION_TYPE")

    def test_development_config(self):
        assert not hasattr(DevelopmentConfig(), "SESSION_TYPE")

    def test_production_config(self, monkeypatch):
        monkeypatch.setenv("SECRET_KEY", "a-production-secret-for-the-test")
        assert not hasattr(ProductionConfig(), "SESSION_TYPE")
