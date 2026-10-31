"""
Protected file access (services/file_access.py): traversal guard and
deny-by-default on a failing resolver.
"""

import os
from types import SimpleNamespace

import pytest
from flask import Flask
from werkzeug.exceptions import NotFound

from splent_framework.services.file_access import (
    clear_file_access_resolvers,
    register_file_access_resolver,
    resolve_file_access,
    send_protected_file,
)


@pytest.fixture
def app():
    app = Flask(__name__)
    with app.test_request_context("/"):
        yield app


@pytest.fixture(autouse=True)
def _clean_resolvers():
    clear_file_access_resolvers()
    yield
    clear_file_access_resolvers()


@pytest.fixture
def storage(tmp_path):
    base = tmp_path / "protected"
    base.mkdir()
    (base / "doc.pdf").write_bytes(b"%PDF-1.4 inside")
    (tmp_path / "secret.txt").write_text("outside")
    # A sibling directory sharing the base prefix must not count as inside.
    (tmp_path / "protected_evil").mkdir()
    (tmp_path / "protected_evil" / "x.pdf").write_bytes(b"%PDF evil")
    return base


def test_file_inside_base_dir_is_served(app, storage):
    response = send_protected_file(
        str(storage / "doc.pdf"), str(storage), "application/pdf"
    )
    assert response.status_code == 200


def test_path_outside_base_dir_is_404(app, storage):
    with pytest.raises(NotFound):
        send_protected_file(
            os.path.join(str(storage), "..", "secret.txt"), str(storage)
        )


def test_sibling_dir_with_same_prefix_is_404(app, storage):
    evil = storage.parent / "protected_evil" / "x.pdf"
    with pytest.raises(NotFound):
        send_protected_file(str(evil), str(storage), "application/pdf")


def test_symlink_escaping_base_dir_is_404(app, storage):
    link = storage / "link.txt"
    link.symlink_to(storage.parent / "secret.txt")
    with pytest.raises(NotFound):
        send_protected_file(str(link), str(storage))


def test_base_dir_itself_is_404(app, storage):
    with pytest.raises(NotFound):
        send_protected_file(str(storage), str(storage))


def test_raising_resolver_denies(app):
    def broken(item, user):
        raise RuntimeError("db down")

    register_file_access_resolver("splent_feature_docs", broken)
    item = SimpleNamespace(
        access="restricted", owner_feature="splent_feature_docs", owner_ref="doc:1"
    )
    assert resolve_file_access(item, user=None) is False


def test_public_item_is_allowed(app):
    assert resolve_file_access(SimpleNamespace(access="public"), user=None) is True


def test_an_item_that_does_not_say_its_access_is_denied(app, caplog):
    """It used to count as public: a caller that passed the wrong object
    (a row of another model, a dict) served a file nobody had cleared."""
    register_file_access_resolver("splent_feature_docs", lambda item, user: True)
    item = SimpleNamespace(owner_feature="splent_feature_docs")

    assert resolve_file_access(item, user=None) is False
    assert "no access attribute" in caplog.text


def test_restricted_item_without_resolver_is_denied(app):
    item = SimpleNamespace(access="restricted", owner_feature="splent_feature_docs")
    assert resolve_file_access(item, user=None) is False


def test_granting_resolver_allows(app):
    register_file_access_resolver("splent_feature_docs", lambda item, user: 1)
    item = SimpleNamespace(access="restricted", owner_feature="splent_feature_docs")
    assert resolve_file_access(item, user=None) is True


def test_accel_branch_sets_redirect_header(app, storage):
    """With an accel prefix nginx sends the bytes: Flask returns only the
    X-Accel-Redirect target, built from the path relative to base_dir."""
    app.config["PROTECTED_FILES_ACCEL_PREFIX"] = "/_protected"
    (storage / "sub dir").mkdir()
    (storage / "sub dir" / "a b.pdf").write_bytes(b"%PDF nested")

    response = send_protected_file(
        str(storage / "doc.pdf"), str(storage), "application/pdf"
    )
    assert response.status_code == 200
    assert response.headers["X-Accel-Redirect"] == "/_protected/doc.pdf"
    assert response.get_data() == b""

    nested = send_protected_file(
        str(storage / "sub dir" / "a b.pdf"), str(storage), "application/pdf"
    )
    assert nested.headers["X-Accel-Redirect"] == "/_protected/sub%20dir/a%20b.pdf"
    assert nested.get_data() == b""


def test_accel_branch_still_rejects_paths_outside_base_dir(app, storage):
    app.config["PROTECTED_FILES_ACCEL_PREFIX"] = "/_protected"
    with pytest.raises(NotFound):
        send_protected_file(
            os.path.join(str(storage), "..", "secret.txt"), str(storage)
        )


def test_accel_maps_a_file_of_the_storage_from_its_root(app, tmp_path, monkeypatch):
    """Every feature's private folder is under one internal location, the
    storage's root, so the redirect names the feature's folder too."""
    from splent_framework.services.file_access import send_protected_file

    storage = tmp_path / "storage"
    private = storage / "careers" / "private"
    private.mkdir(parents=True)
    (private / "cv.pdf").write_bytes(b"%PDF")
    monkeypatch.setenv("SPLENT_STORAGE_DIR", str(storage))
    app.config["PROTECTED_FILES_ACCEL_PREFIX"] = "/_protected"
    with app.test_request_context():
        response = send_protected_file(
            str(private / "cv.pdf"), str(private), mimetype="application/pdf"
        )

    assert response.headers["X-Accel-Redirect"] == "/_protected/careers/private/cv.pdf"
