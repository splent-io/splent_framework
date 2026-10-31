"""Where each feature keeps its files (splent_framework.storage)."""

import os
import threading

import pytest
from flask import Flask

from splent_framework.storage import (
    clear_storage_moves,
    feature_name,
    feature_storage,
    init_app,
    migrate_storage,
    register_storage_move,
    storage_root,
)


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.delenv("SPLENT_STORAGE_DIR", raising=False)
    app = Flask(__name__, instance_path=str(tmp_path / "instance"))
    app.config["SPLENT_STORAGE_DIR"] = str(tmp_path / "storage")
    init_app(app)
    clear_storage_moves()
    yield app
    clear_storage_moves()


def test_a_feature_is_named_from_its_module():
    assert feature_name("splent_io.splent_feature_media.services") == "media"
    assert feature_name("media") == "media"
    with pytest.raises(ValueError):
        feature_name("../etc")


def test_each_feature_has_its_folders_and_nothing_leaves_them(app, tmp_path):
    with app.app_context():
        files = feature_storage("splent_io.splent_feature_media.routes")
        assert files.private_dir == str(tmp_path / "storage" / "media" / "private")
        assert files.path("a", "b.png", public=True).endswith("media/public/a/b.png")
        assert not os.path.exists(files.root)  # nothing until a writer asks
        files.ensure("photos")
        assert os.path.isdir(files.path("photos"))
        with pytest.raises(ValueError):
            files.path("..", "..", "secret")


def test_without_a_setting_it_is_the_instance_folders(tmp_path, monkeypatch):
    monkeypatch.delenv("SPLENT_STORAGE_DIR", raising=False)
    app = Flask(__name__, instance_path=str(tmp_path / "instance"))
    with app.app_context():
        assert storage_root() == str(tmp_path / "instance" / "storage")


def test_public_files_are_served_and_private_ones_are_not(app):
    with app.app_context():
        files = feature_storage("media")
        with open(os.path.join(files.ensure(public=True), "logo.png"), "wb") as f:
            f.write(b"png")
        with open(os.path.join(files.ensure(), "cv.pdf"), "wb") as f:
            f.write(b"pdf")
    client = app.test_client()
    with app.test_request_context():
        assert feature_storage("media").url("logo.png") == "/files/media/logo.png"
    with app.app_context():  # a command or a task: no request to ask
        assert feature_storage("media").url("a", "b.zip") == "/files/media/a/b.zip"

    served = client.get("/files/media/logo.png")
    assert served.status_code == 200 and served.data == b"png"
    assert served.headers["X-Content-Type-Options"] == "nosniff"
    assert client.get("/files/media/../private/cv.pdf").status_code == 404
    assert client.get("/files/media/cv.pdf").status_code == 404


def test_a_scratch_folder_goes_whatever_happens(app):
    with app.app_context():
        files = feature_storage("hubfile")
        with pytest.raises(RuntimeError):
            with files.temp("zip-") as folder:
                open(os.path.join(folder, "part"), "w").close()
                raise RuntimeError("the upload broke")
        assert not os.path.exists(folder)
        os.makedirs(os.path.join(files.folder("tmp"), "old"))
        assert files.sweep_temporaries(older_than=-1) == 1


def test_a_lock_is_held_by_one_at_a_time(app):
    with app.app_context():
        files = feature_storage("backup")
        with files.lock("run"):
            seen = []

            def other():
                with app.app_context():
                    try:
                        with feature_storage("backup").lock("run", blocking=False):
                            seen.append("got it")
                    except BlockingIOError:
                        seen.append("busy")

            thread = threading.Thread(target=other)
            thread.start()
            thread.join()
        assert seen == ["busy"]


def test_the_files_of_before_move_once_and_nothing_is_overwritten(app, tmp_path):
    shared = tmp_path / "protected_uploads"
    (shared / "careers").mkdir(parents=True)
    (shared / "careers" / "cv1.pdf").write_text("one")
    (shared / "loose.jpg").write_text("media's")
    register_storage_move("careers", str(shared / "careers"))
    register_storage_move(
        "media", lambda app: str(shared), only=lambda name: name != "careers"
    )
    with app.app_context():
        target = feature_storage("careers").private_dir
        os.makedirs(target)
        (tmp_path / "storage" / "careers" / "private" / "cv1.pdf").write_text("kept")

    first = migrate_storage(app)
    second = migrate_storage(app)

    assert [(r["feature"], r["moved"], r["kept"]) for r in first] == [
        ("careers", 0, ["cv1.pdf"]),
        ("media", 1, []),
    ]
    assert (
        tmp_path / "storage" / "media" / "private" / "loose.jpg"
    ).read_text() == "media's"
    assert (
        tmp_path / "storage" / "careers" / "private" / "cv1.pdf"
    ).read_text() == "kept"
    assert [r["moved"] for r in second] == [0, 0]


def test_the_commands_say_where_and_migrate(app, tmp_path):
    runner = app.test_cli_runner()
    assert str(tmp_path / "storage") in runner.invoke(args=["storage", "where"]).output
    assert "Storage in step." in runner.invoke(args=["storage", "migrate"]).output
