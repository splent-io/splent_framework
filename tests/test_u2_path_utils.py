"""PathUtils.get_uploads_dir refuses to guess when no product is selected."""

import pytest

# Imported up front: its import loads the workspace .env, which would put
# SPLENT_APP back in the environment the first time get_uploads_dir runs.
import splent_framework.configuration.configuration  # noqa: F401
from splent_framework.utils import path_utils
from splent_framework.utils.path_utils import PathUtils


@pytest.mark.parametrize("dev_mode", [True, False])
@pytest.mark.parametrize("app", [None, ""])
def test_without_app_name_refuses_to_resolve_uploads(monkeypatch, dev_mode, app):
    monkeypatch.setattr(path_utils, "is_splent_dev_mode", lambda: dev_mode)
    monkeypatch.setenv("WORKING_DIR", "/ws")
    if app is None:
        monkeypatch.delenv("SPLENT_APP", raising=False)
    else:
        monkeypatch.setenv("SPLENT_APP", app)
    with pytest.raises(FileNotFoundError, match="SPLENT_APP"):
        PathUtils.get_uploads_dir()


def test_dev_mode_resolves_inside_the_product(monkeypatch):
    monkeypatch.setattr(path_utils, "is_splent_dev_mode", lambda: True)
    monkeypatch.setenv("WORKING_DIR", "/ws")
    monkeypatch.setenv("SPLENT_APP", "my_app")
    result = PathUtils.get_uploads_dir()
    assert result.startswith("/ws/my_app/")
