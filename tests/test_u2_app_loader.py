"""get_create_app_in_testing_mode: what the operator exported wins.

The product's docker/.env beats the workspace .env, but it must never beat
the shell. A CI job that exports the test database it wants reset must get
that database, not the one the product's .env names.
"""

import sys

import pytest

from splent_framework.utils import app_loader

PRODUCT = "u2_fake_loader_product"


@pytest.fixture
def product(tmp_path, monkeypatch):
    docker = tmp_path / PRODUCT / "docker"
    docker.mkdir(parents=True)
    (docker / ".env").write_text(
        "MARIADB_TEST_DATABASE=from_product_env_db\n"
        "U2_ONLY_IN_PRODUCT=product\n"
        "U2_ALSO_IN_WORKSPACE=product\n"
    )
    pkg = tmp_path / PRODUCT / "src" / PRODUCT
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("def create_app(name):\n    return name\n")

    monkeypatch.setenv("WORKING_DIR", str(tmp_path))
    monkeypatch.setenv("SPLENT_APP", PRODUCT)
    monkeypatch.setenv("SPLENT_ENV", "dev")
    # Recorded by monkeypatch, so whatever the loader writes is undone.
    for key in (
        "MARIADB_TEST_DATABASE",
        "U2_ONLY_IN_PRODUCT",
        "U2_ALSO_IN_WORKSPACE",
        *app_loader.STORE_VARIABLES,
    ):
        monkeypatch.setenv(key, "placeholder")
        monkeypatch.delenv(key)
    monkeypatch.setattr(sys, "path", list(sys.path))
    yield tmp_path
    sys.modules.pop(PRODUCT, None)


def test_exported_environment_beats_the_product_env(product, monkeypatch):
    monkeypatch.setattr(app_loader, "_workspace_env", lambda: {})
    monkeypatch.setenv("MARIADB_TEST_DATABASE", "exported_ci_db")

    assert app_loader.get_create_app_in_testing_mode() == "testing"

    import os

    assert os.environ["MARIADB_TEST_DATABASE"] == "exported_ci_db"
    assert os.environ["WORKING_DIR"] == str(product)
    assert os.environ["U2_ONLY_IN_PRODUCT"] == "product"


def test_the_product_env_still_beats_the_workspace_env(product, monkeypatch):
    """A value that came from the workspace .env was not exported, so the
    product's own file overrides it, as it always has."""
    monkeypatch.setattr(
        app_loader,
        "_workspace_env",
        lambda: {"U2_ALSO_IN_WORKSPACE": "workspace"},
    )
    monkeypatch.setenv("U2_ALSO_IN_WORKSPACE", "workspace")

    app_loader.get_create_app_in_testing_mode()

    import os

    assert os.environ["U2_ALSO_IN_WORKSPACE"] == "product"
    assert os.environ["MARIADB_TEST_DATABASE"] == "from_product_env_db"
