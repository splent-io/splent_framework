"""
Model extension via mixin injection.

Applies mixin classes to existing SQLAlchemy models, adding new columns
and methods without modifying the base feature's source code.
"""

import inspect
import logging

from sqlalchemy.orm import MapperProperty
from sqlalchemy.orm import declared_attr
from sqlalchemy.orm.properties import MappedColumn
from sqlalchemy.sql.sqltypes import NullType

from splent_framework.db import db

logger = logging.getLogger(__name__)

# Key in Column.info naming the refiner feature that injected the column.
# The per-feature migration env reads it so a base feature never
# autogenerates the columns its refiners add (see migrations/feature_env.py).
REFINER_INFO_KEY = "splent_refiner"


def _refiner_from_module(module: str) -> str:
    """Return the feature package of a module (``<org>.<feature>.models``)."""
    parts = (module or "").split(".")
    return parts[1] if len(parts) > 1 else parts[0]


def apply_model_mixin(
    model_name: str, mixin_cls: type, *, refiner: str | None = None
) -> bool:
    """Apply a mixin class to an existing SQLAlchemy model.

    Adds the attributes of mixin_cls (and of its bases) to the model class
    found in SQLAlchemy's mapper registry. Injected kinds:

    - ``db.Column`` and ``mapped_column(...)`` with an explicit type: added
      to the table and the mapper, tagged with ``info["splent_refiner"]``.
    - ``relationship(...)``: added to the mapper, tagged the same way.
    - ``@declared_attr`` returning any of the above: evaluated on the model.
    - methods, ``@property``, ``@classmethod``, ``@staticmethod`` and other
      descriptors or callables: copied, so they bind to the model.

    Any other public attribute (a plain constant, a nested class, a bare
    ``Mapped[...]`` annotation without a value) is skipped with a warning.

    Parameters
    ----------
    model_name : str
        Name of the model class (e.g. "User").
    mixin_cls : type
        Mixin class with columns, relationships and/or methods.
    refiner : str, optional
        Feature that owns the injected columns. Defaults to the feature
        package of ``mixin_cls.__module__`` (``splent_io.<refiner>.models``).

    Returns
    -------
    bool
        True if at least one attribute was applied, False if the model was
        not found or nothing in the mixin could be applied.
    """
    # Find the model class in SQLAlchemy's registry
    model_cls = _find_model(model_name)
    if model_cls is None:
        logger.warning(
            "Model '%s' not found in registry, cannot apply mixin.", model_name
        )
        return False

    if refiner is None:
        refiner = _refiner_from_module(mixin_cls.__module__)

    applied = 0
    seen: set[str] = set()

    # vars() over the MRO (most derived first) instead of dir()+getattr():
    # getattr() would bind classmethods to the mixin and hide properties.
    for klass in mixin_cls.__mro__:
        if klass is object:
            continue
        for attr_name, raw in vars(klass).items():
            if attr_name in seen:
                continue
            seen.add(attr_name)
            if attr_name.startswith("_"):
                continue
            if _inject(model_cls, model_name, attr_name, raw, refiner):
                applied += 1

        try:
            annotations = inspect.get_annotations(klass)
        except Exception:  # unresolvable annotations: nothing to report
            annotations = {}
        for attr_name in annotations:
            if attr_name in seen or attr_name.startswith("_"):
                continue
            seen.add(attr_name)
            _skip(
                model_name,
                attr_name,
                "it is only an annotation; give it a value such as "
                "mapped_column(<type>)",
            )

    if applied:
        logger.info(
            "Model %s extended with %d attribute(s) from %s",
            model_name,
            applied,
            mixin_cls.__name__,
        )

    return applied > 0


def _skip(model_name: str, attr_name: str, reason: str) -> None:
    logger.warning(
        "Mixin attribute %s.%s not applied: %s.", model_name, attr_name, reason
    )


def _inject(model_cls, model_name: str, attr_name: str, raw, refiner: str) -> bool:
    """Inject one raw mixin attribute into ``model_cls``. True if applied."""
    if isinstance(raw, declared_attr):
        raw = raw.fget(model_cls)

    if isinstance(raw, MappedColumn):
        if isinstance(raw.column.type, NullType):
            _skip(
                model_name,
                attr_name,
                "mapped_column() needs an explicit type in a mixin, "
                "e.g. mapped_column(db.String(50))",
            )
            return False
        raw = raw.column

    # Column injection
    if isinstance(raw, db.Column):
        return _inject_column(model_cls, model_name, attr_name, raw, refiner)

    if model_cls.__mapper__.has_property(attr_name):
        existing = model_cls.__mapper__.get_property(attr_name)
        if existing.info.get(REFINER_INFO_KEY) == refiner:
            # Same refiner applied again (e.g. init_feature and the loader).
            return True
        _skip(model_name, attr_name, "the model already maps that attribute")
        return False

    # Relationship (or another mapper property)
    if isinstance(raw, MapperProperty):
        raw.info[REFINER_INFO_KEY] = refiner
        setattr(model_cls, attr_name, raw)
        logger.info("Extended %s with relationship: %s", model_name, attr_name)
        return True

    # Methods, properties, classmethods, staticmethods and other descriptors
    # or callables, copied raw so they bind to the model.
    if not isinstance(raw, type) and (callable(raw) or hasattr(raw, "__get__")):
        setattr(model_cls, attr_name, raw)
        logger.info("Extended %s with method: %s", model_name, attr_name)
        return True

    _skip(
        model_name,
        attr_name,
        f"{type(raw).__name__} attributes are not injected "
        "(columns, relationships and methods are)",
    )
    return False


def _inject_column(model_cls, model_name: str, attr_name: str, attr, refiner) -> bool:
    existing = model_cls.__table__.c.get(attr.name or attr_name)
    if existing is not None or hasattr(model_cls, attr_name):
        if existing is not None and existing.info.get(REFINER_INFO_KEY) == refiner:
            # Same refiner applied again (e.g. the app factory ran twice).
            return True
        _skip(model_name, attr_name, "the model already has that column")
        return False
    col = attr._copy() if hasattr(attr, "_copy") else attr.copy()
    col.name = col.name or attr_name
    col.info[REFINER_INFO_KEY] = refiner
    # Assigning a Column to a mapped declarative class is what adds
    # it to the table AND to the mapper (DeclarativeMeta routes the
    # assignment through SQLAlchemy's _add_attribute). Appending it
    # to the table by hand as well attached the column twice, and a
    # column declared with index=True then registered its index
    # twice, which broke create_all with a duplicate key name.
    setattr(model_cls, attr_name, col)
    if col.table is None:
        # Not a declarative class: attach to the table explicitly.
        model_cls.__table__.append_column(col)
    logger.info("Extended %s with column: %s", model_name, attr_name)
    return True


def _find_model(name: str) -> type | None:
    """Find a SQLAlchemy model class by name in the mapper registry."""
    for mapper in db.Model.registry.mappers:
        cls = mapper.class_
        if cls.__name__ == name:
            return cls
    return None
