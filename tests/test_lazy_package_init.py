"""Importing a framework module does not load the app factory and its stack."""

import subprocess
import sys


def _run(code):
    return subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    ).stdout.strip()


def test_a_framework_module_imports_without_flask():
    loaded = _run(
        "import sys, splent_framework.utils.path_utils;"
        "print('flask' in sys.modules, 'splent_framework.app_factory' in sys.modules)"
    )
    assert loaded == "False False"


def test_the_app_factory_is_still_importable_from_the_package():
    assert (
        _run(
            "from splent_framework import create_splent_app; print(create_splent_app.__name__)"
        )
        == "create_splent_app"
    )
