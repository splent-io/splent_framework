"""Models of a feature the app does not load stay out of its mappers
(splent_framework.managers.mapper_guard).

dataset's tests, in a neutral app without uvl, imported uvl's FeatureModel,
whose relationship to Hubfile needs the column uvl's refinement adds:
configuring the mappers failed, and every later query of the run with it.
"""

import logging

import pytest
from sqlalchemy.orm import configure_mappers

from splent_framework.db import db
from splent_framework.managers import mapper_guard


@pytest.fixture(autouse=True)
def guard(monkeypatch):
    monkeypatch.setattr(mapper_guard, "_loaded", None)
    monkeypatch.setattr(mapper_guard, "_reported", set())
    yield


def _model(module, name, **columns):
    """A model as a feature's models.py defines it."""
    namespace = {"__module__": module, "__tablename__": name.lower(), **columns}
    namespace.setdefault("id", db.Column(db.Integer, primary_key=True))
    return type(name, (db.Model,), namespace)


def test_the_feature_of_a_module():
    assert (
        mapper_guard.feature_of("splent_io.splent_feature_uvl.models")
        == "splent_io.splent_feature_uvl"
    )
    assert mapper_guard.feature_of("splent_io.splent_feature_uvl") == (
        "splent_io.splent_feature_uvl"
    )
    assert mapper_guard.feature_of("tests.test_models") is None
    assert mapper_guard.feature_of("splent_framework.audit.models") is None


def test_a_model_of_a_feature_the_app_does_not_load_fails_alone(caplog):
    mapper_guard.set_loaded_features(["splent_io.splent_feature_auth"])
    kept = _model("tests.test_mapper_guard_kept", "KeptByTheGuard")
    ghost = _model(
        "splent_io.splent_feature_ghostguard.models",
        "GhostGuardModel",
        # What only a refinement of a feature the app does not load adds.
        phantoms=db.relationship("PhantomGuardModel"),
    )

    # The query that meets the failure gets SQLAlchemy's error, naming it.
    with pytest.raises(Exception, match="PhantomGuardModel"):
        configure_mappers()
    # Every later one works: no "One or more mappers failed to initialize".
    with caplog.at_level(logging.WARNING, logger=mapper_guard.__name__):
        configure_mappers()

    assert db.inspect(kept).mapper.configured
    assert "ghostguardmodel" not in db.metadata.tables
    with pytest.raises(Exception, match="not mapped|No inspection system"):
        db.inspect(ghost).mapper  # noqa: B018
    (warning,) = [r.getMessage() for r in caplog.records]
    assert "GhostGuardModel of splent_io.splent_feature_ghostguard" in warning
    assert "--with ghostguard" in warning


def test_a_model_of_a_feature_the_app_does_not_load_that_maps_stays():
    """dataset's tests use profile's UserProfile in an app without profile."""
    mapper_guard.set_loaded_features(["splent_io.splent_feature_auth"])
    borrowed = _model("splent_io.splent_feature_borrowed.models", "BorrowedGuardModel")

    configure_mappers()

    assert db.inspect(borrowed).mapper.configured
    assert "borrowedguardmodel" in db.metadata.tables


def test_the_models_of_the_features_it_loads_stay(caplog):
    mapper_guard.set_loaded_features(["splent_io.splent_feature_keptguard"])
    kept = _model("splent_io.splent_feature_keptguard.models", "KeptGuardModel")

    configure_mappers()

    assert db.inspect(kept).mapper.configured
    assert "keptguardmodel" in db.metadata.tables


def test_models_outside_a_feature_stay():
    mapper_guard.set_loaded_features(["splent_io.splent_feature_auth"])
    plain = _model("tests.test_mapper_guard_plain", "PlainGuardModel")

    configure_mappers()

    assert db.inspect(plain).mapper.configured


def test_before_any_app_nothing_is_left_out():
    mapper_guard.install()
    early = _model("splent_io.splent_feature_earlyguard.models", "EarlyGuardModel")

    configure_mappers()

    assert db.inspect(early).mapper.configured
