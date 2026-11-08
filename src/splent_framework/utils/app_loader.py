import atexit
import os
import shutil
import sys
import importlib
import tempfile
from dotenv import dotenv_values
from flask import Flask
from splent_framework.utils.path_utils import PathUtils
from splent_framework.utils.workspace_env import (
    load_workspace_env,
    workspace_env_file,
)

load_workspace_env()

#: The variables that place the files a product keeps, which a test app
#: takes from its own store (:func:`test_store`): PROTECTED_UPLOADS_DIR for
#: what the app serves behind an access check, UPLOADS_DIR for the folders
#: uploads wait in.
STORE_VARIABLES = {
    "PROTECTED_UPLOADS_DIR": "protected_uploads",
    "UPLOADS_DIR": "uploads",
}

_store = None

# What the process started with, the workspace .env applied: a value a test
# sets afterwards (monkeypatch.setenv) is the test's own, and is kept.
_STARTING_ENV = {variable: os.environ.get(variable) for variable in STORE_VARIABLES}


def _workspace_env() -> dict:
    """The values the workspace .env put in os.environ when this module loaded."""
    path = workspace_env_file()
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


def test_store() -> str:
    """The temporary directory the test apps of this process keep their
    files in, made on first use and removed when the process ends."""
    global _store
    if _store is None:
        _store = tempfile.mkdtemp(prefix="splent-test-store-")
        atexit.register(shutil.rmtree, _store, True)
    return _store


def _isolate_store(app, store: str, chosen=()) -> None:
    """Point every place APP keeps files at STORE.

    The test app is the product's, and it used to keep the product's files:
    its instance folder (where protected uploads go when
    PROTECTED_UPLOADS_DIR is empty), the folders its .env names, and the
    uploads of its static folder. A test that deleted a dataset sent the
    development app's files of the same id, which the test database repeats,
    to the trash. Each variable of STORE_VARIABLES names a folder of the
    store, unless the test set it to a folder of its own before the app was
    built (CHOSEN, get_create_app_in_testing_mode). The app's config says
    that folder of the test's; otherwise it is left empty, as in
    development, so the environment decides when a file is written: the
    store's folder, or one a test sets for itself later. A config holding
    the store's folder, or the product's own, would beat that. The static
    folder becomes one in the store whose entries are links to the
    product's, but for uploads, which is empty.
    """
    app.instance_path = os.path.join(store, "instance")
    for variable in STORE_VARIABLES:
        if variable in chosen:
            app.config[variable] = os.environ[variable]
        elif variable in app.config:
            app.config[variable] = ""
    original = app.static_folder
    if not original or not os.path.isdir(original):
        return
    static = os.path.join(store, "static")
    if not os.path.isdir(static):
        os.makedirs(os.path.join(static, "uploads"))
        for entry in os.listdir(original):
            if entry != "uploads":
                os.symlink(os.path.join(original, entry), os.path.join(static, entry))
    app.static_folder = static


def get_create_app_in_testing_mode():
    """
    Import the active product's module and return create_app("testing").
    Used by splent_framework fixtures — no dependency on splent_cli required.

    The app keeps its files in a temporary store of the test process
    (:func:`test_store`), never where the product keeps them, whatever the
    product's .env or the container's environment says. A folder a test
    set in one of STORE_VARIABLES, to a value neither of those gave, is
    the test's and stays.
    """
    module_name = os.getenv("SPLENT_APP")
    if not module_name:
        raise RuntimeError("SPLENT_APP is not set.")

    dotenv_path = PathUtils.get_app_env_file()
    product_env = {}
    if os.path.exists(dotenv_path):
        _load_product_env(dotenv_path)
        product_env = dotenv_values(dotenv_path)
    store = test_store()
    chosen = set()
    for variable, folder in STORE_VARIABLES.items():
        current = os.environ.get(variable)
        if current and current not in (
            _STARTING_ENV[variable],
            product_env.get(variable),
        ):
            chosen.add(variable)
        else:
            os.environ[variable] = os.path.join(store, folder)

    src_path = os.path.join(PathUtils.get_app_base_dir(), "src")
    if src_path not in sys.path:
        sys.path.insert(0, src_path)

    try:
        mod = importlib.import_module(module_name)
    except ImportError as e:
        raise RuntimeError(f"Failed to import module '{module_name}': {e}") from e

    if not hasattr(mod, "create_app"):
        raise RuntimeError(f"Module '{module_name}' does not define create_app().")

    app = mod.create_app("testing")
    if isinstance(app, Flask):
        _isolate_store(app, store, chosen)
    return app
