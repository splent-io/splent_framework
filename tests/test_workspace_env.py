"""Which .env counts as the workspace's."""

import os

from splent_framework.utils import workspace_env


def test_working_dir_names_the_workspace_env(tmp_path, monkeypatch):
    (tmp_path / ".env").write_text("SPLENT_APP=mine\n")
    monkeypatch.setenv("WORKING_DIR", str(tmp_path))

    assert workspace_env.workspace_env_file() == str(tmp_path / ".env")


def test_an_env_above_working_dir_is_not_read(tmp_path, monkeypatch):
    # /workspace/.env and a workspace made under it, as in the CLI's container.
    (tmp_path / ".env").write_text("SPLENT_APP=someone_elses\n")
    inner = tmp_path / "other_workspace"
    inner.mkdir()
    monkeypatch.setenv("WORKING_DIR", str(inner))
    monkeypatch.delenv("SPLENT_APP", raising=False)

    assert workspace_env.workspace_env_file() == ""
    assert workspace_env.load_workspace_env() == ""
    assert "SPLENT_APP" not in os.environ


def test_loading_keeps_what_is_already_set(tmp_path, monkeypatch):
    (tmp_path / ".env").write_text("SPLENT_APP=from_file\nSPLENT_WE_TEST=1\n")
    monkeypatch.setenv("WORKING_DIR", str(tmp_path))
    monkeypatch.setenv("SPLENT_APP", "")
    monkeypatch.delenv("SPLENT_WE_TEST", raising=False)

    assert workspace_env.load_workspace_env() == str(tmp_path / ".env")
    assert os.environ["SPLENT_APP"] == ""
    assert os.environ["SPLENT_WE_TEST"] == "1"
    monkeypatch.delenv("SPLENT_WE_TEST")


def test_without_working_dir_the_search_works_as_before(monkeypatch):
    monkeypatch.delenv("WORKING_DIR", raising=False)
    monkeypatch.setattr(workspace_env, "find_dotenv", lambda: "/found/.env")

    assert workspace_env.workspace_env_file() == "/found/.env"
