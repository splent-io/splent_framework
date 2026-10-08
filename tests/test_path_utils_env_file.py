"""PathUtils.get_app_env_file follows SPLENT_ENV the way the rest of the
framework reads it.

ConfigManager and the feature lists accept the long spellings
("production", " Prod ") through normalize_splent_env. This lookup only
matched the exact "prod", so SPLENT_ENV=production selected
ProductionConfig and features_prod, then loaded the development .env (the
one baked into the image, pointing at the dev database) over the deploy
environment.
"""

import os

import pytest

from splent_framework.utils.path_utils import PathUtils


@pytest.fixture
def product(tmp_path, monkeypatch):
    monkeypatch.setenv("WORKING_DIR", str(tmp_path))
    monkeypatch.setenv("SPLENT_APP", "env_app")
    return os.path.join(str(tmp_path), "env_app", "docker")


@pytest.mark.parametrize("value", ["prod", "production", "PRODUCTION", " prod "])
def test_production_spellings_use_the_deploy_env_file(product, monkeypatch, value):
    monkeypatch.setenv("SPLENT_ENV", value)
    assert PathUtils.get_app_env_file() == os.path.join(product, ".env.deploy")


@pytest.mark.parametrize("value", [None, "", "dev", "development", "test"])
def test_other_environments_use_the_development_env_file(product, monkeypatch, value):
    if value is None:
        monkeypatch.delenv("SPLENT_ENV", raising=False)
    else:
        monkeypatch.setenv("SPLENT_ENV", value)
    assert PathUtils.get_app_env_file() == os.path.join(product, ".env")
