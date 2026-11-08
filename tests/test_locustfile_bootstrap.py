"""splent_framework.bootstraps.locustfile_bootstrap discovery and loading.

The bootstrap loads the locustfiles when it is imported (Locust finds the user
classes in its globals), so every test sets the environment first and imports
the module fresh, with a stub ``locust`` package.
"""

import importlib
import os
import sys
import types

import pytest

from splent_framework.utils import workspace_env

MODULE = "splent_framework.bootstraps.locustfile_bootstrap"
HOST_MODULE = "splent_framework.environment.host"

LOCUSTFILE = """
from locust import HttpUser


class {name}(HttpUser):
    host = "http://localhost:5000"
"""

LOCUSTFILE_WITH_HOST_HELPER = """
from locust import HttpUser
from splent_framework.environment.host import get_host_for_locust_testing


class NotesUser(HttpUser):
    host = get_host_for_locust_testing()
"""


@pytest.fixture
def env(monkeypatch):
    """A stub locust, no workspace .env, and a clean discovery environment."""
    locust = types.ModuleType("locust")

    class HttpUser:
        pass

    locust.HttpUser = HttpUser
    monkeypatch.setitem(sys.modules, "locust", locust)
    monkeypatch.setattr(workspace_env, "load_workspace_env", lambda: "")
    monkeypatch.delitem(sys.modules, MODULE, raising=False)
    monkeypatch.delitem(sys.modules, HOST_MODULE, raising=False)
    for name in (
        "WORKING_DIR",
        "SPLENT_APP",
        "SPLENT_LOCUSTFILES",
        "LOCUST_TARGET_URL",
    ):
        monkeypatch.delenv(name, raising=False)
    yield monkeypatch
    for name in [m for m in sys.modules if m.startswith("splent_locustfile_")]:
        sys.modules.pop(name, None)


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _load():
    return importlib.import_module(MODULE)


def _loaded_names(module):
    return sorted(name for name, _ in module.found_user_classes)


# ---------------------------------------------------------------------------
# SPLENT_LOCUSTFILES
# ---------------------------------------------------------------------------


def test_override_with_an_absolute_pattern(env, tmp_path):
    lf = _write(
        tmp_path / "x" / "tests" / "load" / "locustfile.py",
        LOCUSTFILE.format(name="XUser"),
    )
    env.setenv("SPLENT_LOCUSTFILES", str(lf))

    module = _load()

    assert _loaded_names(module) == ["XUser_splent_locustfile_x"]
    assert module.XUser_splent_locustfile_x.__name__ == "XUser"


def test_override_patterns_are_relative_to_working_dir(env, tmp_path):
    _write(
        tmp_path / "app1" / "load_tests" / "a" / "locustfile.py",
        LOCUSTFILE.format(name="AUser"),
    )
    _write(
        tmp_path / "app1" / "extra" / "b" / "locustfile.py",
        LOCUSTFILE.format(name="BUser"),
    )
    env.setenv("WORKING_DIR", str(tmp_path))
    env.setenv(
        "SPLENT_LOCUSTFILES",
        " app1/load_tests/*/locustfile.py , app1/extra/*/locustfile.py ,",
    )

    module = _load()

    assert _loaded_names(module) == [
        "AUser_splent_locustfile_a",
        "BUser_splent_locustfile_b",
    ]


def test_override_disables_the_default_discovery(env, tmp_path):
    _write(
        tmp_path / "features" / "ns" / "other" / "tests" / "load" / "locustfile.py",
        LOCUSTFILE.format(name="OtherUser"),
    )
    wanted = _write(
        tmp_path / "wanted" / "tests" / "locustfile.py",
        LOCUSTFILE.format(name="WantedUser"),
    )
    env.setenv("WORKING_DIR", str(tmp_path))
    env.setenv("SPLENT_LOCUSTFILES", str(wanted))

    module = _load()

    assert _loaded_names(module) == ["WantedUser_splent_locustfile_wanted"]


def test_working_dir_workspace_loads_a_scaffolded_locustfile(env, tmp_path):
    """The host helper must not break the import under WORKING_DIR=/workspace."""
    lf = _write(
        tmp_path / "splent_feature_notes" / "tests" / "load" / "locustfile.py",
        LOCUSTFILE_WITH_HOST_HELPER,
    )
    env.setenv("WORKING_DIR", "/workspace")
    env.setenv("SPLENT_LOCUSTFILES", str(lf))

    module = _load()

    assert _loaded_names(module) == ["NotesUser_splent_locustfile_splent_feature_notes"]
    user = module.NotesUser_splent_locustfile_splent_feature_notes
    assert user.host == "http://localhost:5000"


def test_a_broken_locustfile_is_skipped(env, tmp_path):
    good = _write(
        tmp_path / "good" / "tests" / "locustfile.py",
        LOCUSTFILE.format(name="GoodUser"),
    )
    bad = _write(
        tmp_path / "bad" / "tests" / "locustfile.py", "raise RuntimeError('x')\n"
    )
    env.setenv("SPLENT_LOCUSTFILES", f"{good},{bad}")

    module = _load()

    assert _loaded_names(module) == ["GoodUser_splent_locustfile_good"]


def test_no_user_class_raises_with_where_it_looked(env, tmp_path):
    env.setenv("WORKING_DIR", str(tmp_path))
    env.setenv("SPLENT_LOCUSTFILES", "nothing/*/locustfile.py")

    with pytest.raises(ValueError, match="No User class found") as exc:
        _load()
    assert "nothing/*/locustfile.py" in str(exc.value)
    assert "SPLENT_LOCUSTFILES" in str(exc.value)


# ---------------------------------------------------------------------------
# Default discovery (no SPLENT_LOCUSTFILES)
# ---------------------------------------------------------------------------


def _composed_product(root, product="my_app"):
    """A product under the workspace with features linked in, as derive leaves it."""
    features = root / product / "features" / "splent_io"
    pinned = _write(
        root
        / "cache"
        / "splent_feature_auth"
        / "src"
        / "splent_io"
        / "splent_feature_auth"
        / "tests"
        / "load"
        / "locustfile.py",
        LOCUSTFILE.format(name="AuthUser"),
    )
    editable = _write(
        root / "splent_feature_notes" / "tests" / "load" / "locustfile.py",
        LOCUSTFILE.format(name="NotesUser"),
    )
    features.mkdir(parents=True)
    os.symlink(
        root / "cache" / "splent_feature_auth", features / "splent_feature_auth@v1.0.0"
    )
    os.symlink(root / "splent_feature_notes", features / "splent_feature_notes")
    return pinned, editable


def test_default_discovery_finds_a_composed_products_features(env, tmp_path):
    """WORKING_DIR is the workspace; the product's features live under SPLENT_APP."""
    pinned, editable = _composed_product(tmp_path)
    env.setenv("WORKING_DIR", str(tmp_path))
    env.setenv("SPLENT_APP", "my_app")

    module = _load()

    assert module.discover_locustfiles() == sorted(
        [os.path.realpath(pinned), os.path.realpath(editable)]
    )
    assert _loaded_names(module) == [
        "AuthUser_splent_locustfile_splent_feature_auth",
        "NotesUser_splent_locustfile_splent_feature_notes",
    ]


def test_default_discovery_ignores_other_products(env, tmp_path):
    _composed_product(tmp_path, product="my_app")
    _write(
        tmp_path
        / "other_app"
        / "features"
        / "ns"
        / "f"
        / "tests"
        / "load"
        / "locustfile.py",
        LOCUSTFILE.format(name="OtherUser"),
    )
    env.setenv("WORKING_DIR", str(tmp_path))
    env.setenv("SPLENT_APP", "my_app")

    module = _load()

    assert "OtherUser" not in " ".join(_loaded_names(module))


def test_default_discovery_without_splent_app_uses_working_dir(env, tmp_path):
    lf = _write(
        tmp_path / "app" / "features" / "notes" / "tests" / "locustfile.py",
        LOCUSTFILE.format(name="NotesUser"),
    )
    env.setenv("WORKING_DIR", str(tmp_path))

    module = _load()

    assert module.discover_locustfiles() == [os.path.realpath(lf)]


def test_default_discovery_falls_back_when_the_product_dir_is_missing(env, tmp_path):
    """A product image whose WORKING_DIR is the product itself still works."""
    lf = _write(
        tmp_path / "features" / "ns" / "notes" / "tests" / "load" / "locustfile.py",
        LOCUSTFILE.format(name="NotesUser"),
    )
    env.setenv("WORKING_DIR", str(tmp_path))
    env.setenv("SPLENT_APP", "not_here")

    module = _load()

    assert module.discover_locustfiles() == [os.path.realpath(lf)]


def test_default_discovery_skips_pruned_dirs(env, tmp_path):
    root = tmp_path / "my_app" / "features" / "ns" / "notes"
    lf = _write(
        root / "tests" / "load" / "locustfile.py", LOCUSTFILE.format(name="NotesUser")
    )
    _write(root / ".venv" / "lib" / "locustfile.py", LOCUSTFILE.format(name="VenvUser"))
    _write(
        root / "node_modules" / "x" / "locustfile.py",
        LOCUSTFILE.format(name="NodeUser"),
    )
    env.setenv("WORKING_DIR", str(tmp_path))
    env.setenv("SPLENT_APP", "my_app")

    module = _load()

    assert module.discover_locustfiles() == [os.path.realpath(lf)]


def test_no_user_class_message_names_the_product_root(env, tmp_path):
    (tmp_path / "my_app" / "features").mkdir(parents=True)
    env.setenv("WORKING_DIR", str(tmp_path))
    env.setenv("SPLENT_APP", "my_app")

    with pytest.raises(ValueError, match="No User class found") as exc:
        _load()
    assert os.path.join(str(tmp_path), "my_app") in str(exc.value)


# ---------------------------------------------------------------------------
# Module naming
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "path, expected",
    [
        ("/w/app/features/notes/tests/locustfile.py", "splent_locustfile_notes"),
        (
            "/w/f/splent_feature_auth/tests/load/locustfile.py",
            "splent_locustfile_splent_feature_auth",
        ),
        (
            "/w/f/src/ns/splent_feature_auth/tests/load/locustfile.py",
            "splent_locustfile_splent_feature_auth",
        ),
        ("/w/f/notes/test/locustfile.py", "splent_locustfile_notes"),
        ("locustfile.py", "splent_locustfile_feature"),
    ],
)
def test_module_name_for(env, tmp_path, path, expected):
    lf = _write(tmp_path / "x" / "tests" / "locustfile.py", LOCUSTFILE.format(name="X"))
    env.setenv("SPLENT_LOCUSTFILES", str(lf))
    module = _load()
    assert module._module_name_for(path) == expected
