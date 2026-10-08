"""
BaseRepository.get_by_column / delete_by_column must reject a name that is
not a mapped column (P16-01).

``getattr(Model, "KIND") == "note"`` on a class constant is a plain Python
bool; ``where(True)`` matches every row, so delete_by_column used to empty
the whole table. The repository now raises ValueError instead.
"""

import pytest
from flask import Flask
from sqlalchemy import ForeignKey, String
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm import Mapped, mapped_column, relationship

from splent_framework.db import db as _db
from splent_framework.repositories.BaseRepository import BaseRepository


class U9Folder(_db.Model):
    __tablename__ = "u9_folders"
    id: Mapped[int] = mapped_column(primary_key=True)
    label: Mapped[str] = mapped_column(String(50))


class U9Note(_db.Model):
    __tablename__ = "u9_notes"
    KIND = "note"

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(100))
    folder_id: Mapped[int | None] = mapped_column(ForeignKey("u9_folders.id"))
    folder: Mapped[U9Folder | None] = relationship()

    @hybrid_property
    def upper_title(self):
        return self.title.upper()

    @upper_title.expression
    def upper_title(cls):
        return _db.func.upper(cls.title)

    def describe(self):
        return self.title


@pytest.fixture
def app():
    application = Flask(__name__)
    application.config["TESTING"] = True
    application.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///:memory:"
    application.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
    application.config["SECRET_KEY"] = "test"
    _db.init_app(application)
    with application.app_context():
        _db.create_all()
        yield application
        _db.session.remove()
        _db.drop_all()


@pytest.fixture
def repo(app):
    r = BaseRepository(U9Note)
    for title in ("a", "b", "c"):
        r.create(title=title)
    return r


@pytest.mark.parametrize(
    "name, value",
    [("KIND", "note"), ("__tablename__", "u9_notes"), ("describe", None)],
)
def test_delete_by_column_rejects_non_column_attribute(repo, name, value):
    if value is None:
        value = U9Note.describe
    with pytest.raises(ValueError, match=name):
        repo.delete_by_column(name, value)
    assert repo.count() == 3


@pytest.mark.parametrize(
    "name, value", [("KIND", "note"), ("__tablename__", "u9_notes")]
)
def test_get_by_column_rejects_non_column_attribute(repo, name, value):
    with pytest.raises(ValueError, match=name):
        repo.get_by_column(name, value)


def test_unknown_attribute_raises_value_error(repo):
    with pytest.raises(ValueError, match="nope"):
        repo.get_by_column("nope", 1)
    with pytest.raises(ValueError, match="nope"):
        repo.delete_by_column("nope", 1)
    assert repo.count() == 3


def test_real_column_still_works(repo):
    assert [n.title for n in repo.get_by_column("title", "b")] == ["b"]
    assert repo.delete_by_column("title", "b") is True
    assert repo.count() == 2
    assert repo.delete_by_column("title", "zzz") is False


def test_relationship_and_hybrid_still_work(repo):
    folder = U9Folder(label="inbox")
    _db.session.add(folder)
    _db.session.commit()
    note = repo.get_by_column("title", "a")[0]
    note.folder = folder
    _db.session.commit()

    assert [n.title for n in repo.get_by_column("folder", folder)] == ["a"]
    assert [n.title for n in repo.get_by_column("upper_title", "C")] == ["c"]
