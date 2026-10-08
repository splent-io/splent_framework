"""
BaseSeeder.seed() contract (P16-13): an integrity violation rolls back,
raises SeederError and keeps the IntegrityError as ``__cause__`` (the CLI's
db:seed duplicate hint reads it), and the session stays usable.
"""

import pytest
from flask import Flask
from sqlalchemy import String, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, mapped_column

from splent_framework.db import db as _db
from splent_framework.seeders.BaseSeeder import BaseSeeder, SeederError


class U9Tag(_db.Model):
    __tablename__ = "u9_tags"
    id: Mapped[int] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(String(50), unique=True)


class U9Color(_db.Model):
    __tablename__ = "u9_colors"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(50))


class TagSeeder(BaseSeeder):
    def run(self):
        return self.seed([U9Tag(slug="a"), U9Tag(slug="b")])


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


def _slugs():
    return sorted(_db.session.scalars(select(U9Tag.slug)).all())


def test_seed_inserts_and_assigns_ids(app):
    tags = TagSeeder().run()
    assert all(t.id is not None for t in tags)
    assert _slugs() == ["a", "b"]


def test_seed_empty_list_returns_empty(app):
    assert TagSeeder().seed([]) == []


def test_seed_integrity_error_rolls_back_and_wraps(app):
    seeder = TagSeeder()
    seeder.run()

    with pytest.raises(SeederError) as excinfo:
        seeder.seed([U9Tag(slug="c"), U9Tag(slug="a")])

    assert isinstance(excinfo.value.__cause__, IntegrityError)
    assert "u9_tags" in str(excinfo.value)

    # The failed batch is rolled back as a whole and the session works.
    assert _slugs() == ["a", "b"]
    seeder.seed([U9Tag(slug="d")])
    assert _slugs() == ["a", "b", "d"]


def test_seed_duplicate_primary_key_wraps_integrity_error(app):
    seeder = TagSeeder()
    seeder.seed([U9Tag(id=1, slug="x")])
    _db.session.expunge_all()

    with pytest.raises(SeederError) as excinfo:
        seeder.seed([U9Tag(id=1, slug="y")])

    assert isinstance(excinfo.value.__cause__, IntegrityError)
    assert _slugs() == ["x"]


def test_seed_mixed_model_types_raise_value_error(app):
    with pytest.raises(ValueError, match="same model type"):
        TagSeeder().seed([U9Tag(slug="a"), U9Color(name="red")])
    assert _slugs() == []
