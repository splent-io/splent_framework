"""A test app keeps its files in a store of the test process, never in the
product's.

The test app is the product's, and it kept the product's files: the
instance folder, where protected uploads go when PROTECTED_UPLOADS_DIR is
empty, the folders the product's .env names, and the uploads of its static
folder. hubfile's tests sent the development app's files to the trash (its
datasets have the ids the test database repeats) until hubfile and dataset
pointed the variables elsewhere themselves. get_create_app_in_testing_mode
does it for every feature's tests now.
"""

import os
import sys
import textwrap
from types import SimpleNamespace

import pytest

from splent_framework.utils import app_loader
from splent_framework.utils.path_utils import PathUtils, protected_uploads_dir

PRODUCT = "store_fake_product"

APP = """
import os

from flask import Flask


def create_app(name):
    here = os.path.dirname(__file__)
    app = Flask(__name__, instance_path=os.path.join(here, "instance"))
    {config}
    return app
"""


@pytest.fixture
def product(tmp_path, monkeypatch):
    """A product whose app keeps files where a real one does: its instance
    folder, its static folder with uploads in it, and what its .env names."""
    root = tmp_path / PRODUCT
    (root / "docker").mkdir(parents=True)
    (root / "docker" / ".env").write_text(
        f"PROTECTED_UPLOADS_DIR={tmp_path / 'real_store'}\nUPLOADS_DIR=uploads\n"
    )
    pkg = root / "src" / PRODUCT
    (pkg / "static" / "css").mkdir(parents=True)
    (pkg / "static" / "css" / "app.css").write_text("body {}")
    (pkg / "static" / "uploads").mkdir()
    (pkg / "static" / "uploads" / "dev-photo.png").write_bytes(b"dev")

    def write(config="pass"):
        (pkg / "__init__.py").write_text(textwrap.dedent(APP).format(config=config))

    write()
    monkeypatch.setenv("WORKING_DIR", str(tmp_path))
    monkeypatch.setenv("SPLENT_APP", PRODUCT)
    monkeypatch.setenv("SPLENT_ENV", "dev")
    # Recorded by monkeypatch, so whatever the loader writes is undone.
    for key in app_loader.STORE_VARIABLES:
        monkeypatch.setenv(key, "placeholder")
        monkeypatch.delenv(key)
    monkeypatch.setattr(app_loader, "_workspace_env", lambda: {})
    store = tmp_path / "store"
    store.mkdir()
    monkeypatch.setattr(app_loader, "_store", str(store))
    monkeypatch.setattr(sys, "path", list(sys.path))
    yield SimpleNamespace(root=tmp_path, store=store, pkg=pkg, write=write)
    sys.modules.pop(PRODUCT, None)


def test_the_store_variables_point_at_the_store_whatever_the_env_says(product):
    app = app_loader.get_create_app_in_testing_mode()

    store = str(product.store)
    assert os.environ["PROTECTED_UPLOADS_DIR"] == os.path.join(
        store, "protected_uploads"
    )
    assert os.environ["UPLOADS_DIR"] == os.path.join(store, "uploads")
    with app.app_context():
        assert protected_uploads_dir().startswith(store)
        assert PathUtils.get_uploads_dir().startswith(store)


def test_the_instance_folder_is_the_stores(product, monkeypatch):
    """Where protected uploads go when PROTECTED_UPLOADS_DIR is empty."""
    app = app_loader.get_create_app_in_testing_mode()

    assert app.instance_path == str(product.store / "instance")
    monkeypatch.delenv("PROTECTED_UPLOADS_DIR")
    with app.app_context():
        assert protected_uploads_dir() == str(
            product.store / "instance" / "protected_uploads"
        )


def test_a_folder_the_products_config_names_is_replaced(product):
    product.write('app.config["PROTECTED_UPLOADS_DIR"] = "/the/real/store"')

    app = app_loader.get_create_app_in_testing_mode()

    assert app.config["PROTECTED_UPLOADS_DIR"] == str(
        product.store / "protected_uploads"
    )


def test_a_test_can_still_point_a_variable_at_a_folder_of_its_own(
    product, monkeypatch, tmp_path
):
    app = app_loader.get_create_app_in_testing_mode()
    monkeypatch.setenv("PROTECTED_UPLOADS_DIR", str(tmp_path / "mine"))

    with app.app_context():
        assert protected_uploads_dir() == str(tmp_path / "mine")


def test_the_static_folder_keeps_its_files_but_not_its_uploads(product):
    app = app_loader.get_create_app_in_testing_mode()

    static = product.store / "static"
    assert app.static_folder == str(static)
    assert (static / "css" / "app.css").read_text() == "body {}"
    assert list((static / "uploads").iterdir()) == []
    assert (product.pkg / "static" / "uploads" / "dev-photo.png").exists()
    with app.test_request_context():
        response = app.send_static_file("css/app.css")
        response.direct_passthrough = False
        assert response.get_data() == b"body {}"


def test_something_other_than_an_app_is_returned_as_it_is(product):
    (product.pkg / "__init__.py").write_text("def create_app(name):\n    return name\n")

    assert app_loader.get_create_app_in_testing_mode() == "testing"


def test_the_store_is_one_per_process_and_goes_with_it(monkeypatch):
    monkeypatch.setattr(app_loader, "_store", None)
    registered = []
    monkeypatch.setattr(app_loader.atexit, "register", lambda *a: registered.append(a))

    first = app_loader.test_store()

    assert app_loader.test_store() == first
    assert os.path.isdir(first)
    assert registered == [(app_loader.shutil.rmtree, first, True)]
    os.rmdir(first)
