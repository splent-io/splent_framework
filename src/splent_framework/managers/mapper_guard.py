"""A model of a feature the app does not load cannot break every query.

SQLAlchemy configures every mapped class of the process at once, the first
time any of them is queried, and a class that cannot be configured fails
that step for all of them, for good: every later query of the process
raises "One or more mappers failed to initialize". A model is mapped as
soon as its module is imported, whether or not the app loads its feature.
So a test that imported a feature the app does not load (uvl's
FeatureModel, from dataset's tests in a neutral app without uvl) mapped a
class whose relationship names what only uvl's refinement adds to Hubfile:
"Could not determine join condition ... Triggering mapper: FeatureModel",
and the whole suite after it went red.

A class whose configuration failed, and whose module belongs to a feature
package (``<org>.splent_feature_<name>``) the app does not load, is taken
out of the mappers before the next configuration, with its table, and a
warning names the feature and how to load it. The query that met the
failure still raises SQLAlchemy's error, which names the class; every later
one works, and querying that class fails on its own, as unmapped. A model
of a feature the app does not load that configures fine stays mapped, as
before: dataset's tests use profile's UserProfile without profile. The
features of the app are the ones FeatureManager loaded last
(:func:`set_loaded_features`); like the other registries, the last app the
process built wins. Until an app has loaded its features nothing is left
out.
"""

from __future__ import annotations

import logging

from sqlalchemy import event
from sqlalchemy.orm import Mapper

logger = logging.getLogger(__name__)

#: Import names (``splent_io.splent_feature_auth``) of the features the last
#: app built loaded, None before any app has.
_loaded: frozenset[str] | None = None
_installed = False
# Classes already reported, so each is said once per process.
_reported: set[str] = set()


def feature_of(module: str) -> str | None:
    """The feature package a module belongs to (``splent_io.splent_feature_uvl``
    for ``splent_io.splent_feature_uvl.models``), None for any other module."""
    parts = (module or "").split(".")
    if len(parts) >= 2 and parts[1].startswith("splent_feature_"):
        return f"{parts[0]}.{parts[1]}"
    return None


def set_loaded_features(import_names) -> None:
    """Record the features the app just loaded, and start guarding."""
    global _loaded
    _loaded = frozenset(import_names)
    install()


def install() -> None:
    """Listen for the configuration of new mappers, once per process."""
    global _installed
    if _installed:
        return
    event.listen(Mapper, "before_configured", leave_out_foreign_models)
    _installed = True


def _dispose(registry, mapper) -> bool:
    """Unmap one class, as registry.dispose() unmaps each of its classes.

    SQLAlchemy has no public call for a single class, so this is the body
    of its loop (sqlalchemy.orm.mapperlib._dispose_registries, 2.0). Should
    that ever change, the class stays mapped and the error says why.
    """
    manager = mapper.class_manager
    try:
        registry._managers.pop(manager, None)
        registry._dispose_manager_and_mapper(manager)
    except Exception:  # noqa: BLE001 - SQLAlchemy's own error follows
        logger.exception("Could not leave %s out of the mappers", mapper.class_)
        return False
    return True


def leave_out_foreign_models() -> list[str]:
    """Take out of the mappers each class of a feature the app does not load
    whose configuration failed. Returns their names."""
    if _loaded is None:
        return []
    from splent_framework.db import db

    registry = db.Model.registry
    left_out = []
    for mapper in list(registry.mappers):
        if mapper.configured or not getattr(mapper, "_configure_failed", None):
            continue
        cls = mapper.class_
        feature = feature_of(cls.__module__)
        if feature is None or feature in _loaded:
            continue
        table = mapper.local_table
        if not _dispose(registry, mapper):
            continue
        if table is not None and not any(
            other.local_table is table for other in registry.mappers
        ):
            table.metadata.remove(table)
        left_out.append(cls.__name__)
        if cls.__qualname__ not in _reported:
            _reported.add(cls.__qualname__)
            short = feature.split(".", 1)[1].removeprefix("splent_feature_")
            logger.warning(
                "%s of %s cannot be mapped in this app, which does not load "
                "%s (%s), so it is left out of the mappers: querying it fails, "
                "every other model keeps working. Load %s in the app "
                "(feature:test --with %s, or [tool.splent.test] features in "
                "the feature's pyproject.toml), or do not import its models.",
                cls.__name__,
                feature,
                short,
                mapper._configure_failed,
                short,
                short,
            )
    return left_out
