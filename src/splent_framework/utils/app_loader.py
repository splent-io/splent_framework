import os
import sys
import importlib
from dotenv import dotenv_values, find_dotenv, load_dotenv
from splent_framework.utils.path_utils import PathUtils

load_dotenv()


def _workspace_env() -> dict:
    """The values the workspace .env put in os.environ when this module loaded."""
    path = find_dotenv()
    return dotenv_values(path) if path else {}


def _load_product_env(dotenv_path: str) -> None:
    """Apply the product's .env without overriding what the shell exported.

    Precedence: shell environment > product .env > workspace .env. The
    workspace .env was already applied at import, so a variable whose value
    still matches it came from that file and the product's value replaces it.
    Any other value already in os.environ was exported, and is kept: a CI job
    that points MARIADB_TEST_DATABASE somewhere must have that database reset,
    not the one the product's .env names.
    """
    workspace = _workspace_env()
    for key, value in dotenv_values(dotenv_path).items():
        if value is None:
            continue
        current = os.environ.get(key)
        if current is None or current == workspace.get(key):
            os.environ[key] = value


def get_create_app_in_testing_mode():
    """
    Import the active product's module and return create_app("testing").
    Used by splent_framework fixtures — no dependency on splent_cli required.
    """
    module_name = os.getenv("SPLENT_APP")
    if not module_name:
        raise RuntimeError("SPLENT_APP is not set.")

    dotenv_path = PathUtils.get_app_env_file()
    if os.path.exists(dotenv_path):
        _load_product_env(dotenv_path)

    src_path = os.path.join(PathUtils.get_app_base_dir(), "src")
    if src_path not in sys.path:
        sys.path.insert(0, src_path)

    try:
        mod = importlib.import_module(module_name)
    except ImportError as e:
        raise RuntimeError(f"Failed to import module '{module_name}': {e}") from e

    if not hasattr(mod, "create_app"):
        raise RuntimeError(f"Module '{module_name}' does not define create_app().")

    return mod.create_app("testing")
