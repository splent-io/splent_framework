"""
Model extension via mixin injection.

Applies mixin classes to existing SQLAlchemy models, adding new columns
and methods without modifying the base feature's source code.

Several refiners may extend one model, each with its own attributes. Every
model keeps a record of which refiner injected each attribute, and a mixin
is checked against that record and against the model before anything of it
is applied:

- re-applying the same mixin by the same refiner is a silent no-op (refiners
  call refine_model in init_feature as well as through their declaration);
- an attribute another refiner already added is a FeatureError
  (``attribute-twice``), whatever its kind;
- an attribute the base model defines is a FeatureError (``shadows-base``),
  unless it is a method, property, classmethod or staticmethod marked with
  ``@typing.override``, which then replaces the base's.

The wording comes from :mod:`splent_framework.refinement.conflicts`, the
rules the boot and the CLI also run before any mixin is applied.
"""

import functools
import inspect
import logging
import types
import weakref
from dataclasses import dataclass

from sqlalchemy.orm import ColumnProperty, MapperProperty, RelationshipProperty
from sqlalchemy.orm import declared_attr
from sqlalchemy.orm.properties import MappedColumn
from sqlalchemy.sql.sqltypes import NullType

from splent_framework.db import db
from splent_framework.refinement import conflicts
from splent_framework.refinement.conflicts import MixinAttribute
from splent_framework.refinement.registry import (
    calling_module,
    get_registry,
    module_owner,
)

logger = logging.getLogger(__name__)

# Key in Column.info naming the refiner feature that injected the column.
# The per-feature migration env reads it so a base feature never
# autogenerates the columns its refiners add (see migrations/feature_env.py).
REFINER_INFO_KEY = "splent_refiner"


@dataclass(frozen=True)
class _Injection:
    """Who put an attribute on a model, and from which mixin class."""

    refiner: str
    origin: str  # "<module>.<qualname>" of the class that defines it, "" if unknown
    label: str  # the class's short name, for messages


# model class -> {attribute name: _Injection}. Weak, so a model class that
# goes away (an isolated test SQLAlchemy) takes its record with it.
_INJECTED: "weakref.WeakKeyDictionary[type, dict[str, _Injection]]" = (
    weakref.WeakKeyDictionary()
)


def _refiner_from_module(module: str) -> str:
    """Return the feature package of a module (``<org>.<feature>.models``)."""
    return module_owner(module)


def _applying_refiner(model_name: str, mixin_cls: type) -> str:
    """Who applies ``mixin_cls`` when the caller does not say.

    The feature whose code calls (refine_model in its init_feature), then
    the one refiner that declares this mixin for this model, and last the
    feature the mixin's module belongs to. A mixin re-exported from a shared
    module so still belongs to the refiner that uses it.
    """
    registry = get_registry()
    feature = registry.feature_of_module(calling_module())
    if feature:
        return feature
    declaring = {
        entry.refiner
        for entry in registry.all_entries()
        if entry.category == "model"
        and entry.target == model_name
        and entry.replacement == mixin_cls.__name__
    }
    if len(declaring) == 1:
        return declaring.pop()
    return _refiner_from_module(mixin_cls.__module__)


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

    The model is looked up inside the base feature's package when the
    refiner declared this extension in its pyproject.toml, and by class name
    across every mapped model otherwise. Two mapped models with that name
    make the call a FeatureError. Once a product has booted, a feature of it
    that applies a mixin it did not declare gets a warning.

    Parameters
    ----------
    model_name : str
        Name of the model class (e.g. "User").
    mixin_cls : type
        Mixin class with columns, relationships and/or methods.
    refiner : str, optional
        Feature that owns the injected columns. Defaults to the feature whose
        code makes the call, then to the one refiner that declares this mixin
        for this model, then to the feature package of
        ``mixin_cls.__module__`` (``splent_io.<refiner>.models``).

    Returns
    -------
    bool
        True if at least one attribute was applied (or was already applied
        by this refiner), False if the model was not found or nothing in the
        mixin could be applied.

    Raises
    ------
    FeatureError
        When the model name is ambiguous, or when the mixin collides with
        another refiner's attributes or with the base model. Nothing of the
        mixin is applied then.
    """
    if refiner is None:
        refiner = _applying_refiner(model_name, mixin_cls)

    model_cls, base = _target_model(model_name, refiner, mixin_cls)
    if model_cls is None:
        logger.warning(
            "Model '%s' not found in registry, cannot apply mixin.", model_name
        )
        return False

    record = _INJECTED.setdefault(model_cls, {})
    found: list[conflicts.Conflict] = []
    pending: list[tuple[str, object, type, MixinAttribute]] = []
    applied = 0

    for attr_name, raw, owner_cls in _mixin_items(mixin_cls, model_name):
        attribute = describe_attribute(raw)
        if attribute is None:
            _skip(model_name, attr_name, _unsupported_reason(raw))
            continue
        names = tuple(dict.fromkeys((attr_name, _column_name(raw, attr_name))))
        clash, previous = _previous_injection(model_cls, record, names)
        if previous is not None:
            if previous.refiner != refiner:
                found.append(
                    conflicts.attribute_twice(
                        model_name,
                        attr_name,
                        base,
                        previous.refiner,
                        refiner,
                        column=clash,
                    )
                )
            elif previous.origin and previous.origin != _origin(owner_cls):
                found.append(
                    conflicts.defined_twice(
                        refiner,
                        model_name,
                        attr_name,
                        previous.label,
                        owner_cls.__name__,
                    )
                )
            else:
                applied += 1  # the same refiner applying it again is a no-op
            continue
        taken = next((n for n in names if _base_defines(model_cls, n)), None)
        if taken is not None:
            mapped = any(_base_maps(model_cls, n) for n in names)
            if mapped or not attribute.may_shadow:
                found.append(
                    conflicts.shadows_base(
                        refiner,
                        base,
                        model_name,
                        attr_name,
                        attribute,
                        base_is_mapped=mapped,
                        base_attr=taken,
                    )
                )
                continue
        pending.append((attr_name, raw, owner_cls, attribute))

    if found:
        from splent_framework.managers.feature_loader import FeatureError

        raise FeatureError(
            conflicts.format_conflicts(
                found,
                header=f"Cannot apply {mixin_cls.__name__} to the model {model_name}.",
            )
        )

    for attr_name, raw, owner_cls, attribute in pending:
        if _inject(model_cls, model_name, attr_name, raw, refiner):
            record[attr_name] = _Injection(
                refiner, _origin(owner_cls), owner_cls.__name__
            )
            applied += 1

    if pending and applied:
        logger.info(
            "Model %s extended with %d attribute(s) from %s",
            model_name,
            len(pending),
            mixin_cls.__name__,
        )

    return applied > 0


# ---------------------------------------------------------------------------
# Facts about mixins and models (also read by refinement/facts.py)
# ---------------------------------------------------------------------------


def mixin_attributes(mixin_cls: type) -> dict[str, MixinAttribute]:
    """What ``mixin_cls`` would add to a model, by attribute name.

    Walks the mixin's classes the way apply_model_mixin does (the most
    derived definition wins) and leaves out what is never injected (private
    names, constants, nested classes and annotation-only attributes).
    """
    facts = {}
    for attr_name, raw, _ in _mixin_items(mixin_cls, None):
        attribute = describe_attribute(raw)
        if attribute is not None:
            facts[attr_name] = attribute
    return facts


def model_attributes(model_cls: type) -> set[str]:
    """The public attributes a model defines, left aside what refiners added.

    Includes what the model inherits from ``db.Model`` (``query``,
    ``metadata``), since a mixin replacing those would break the model too.
    Read from the class dictionaries, so no descriptor runs and no mapper is
    configured.
    """
    names = {name for name in dir(model_cls) if not name.startswith("_")}
    return names - _injected_names(model_cls)


def describe_attribute(raw) -> MixinAttribute | None:
    """The kind of a raw mixin attribute, or None when it is not injected."""
    if isinstance(raw, declared_attr):
        # Evaluated on the model when applied: a column or a relationship.
        return MixinAttribute(conflicts.OTHER)
    if isinstance(raw, MappedColumn):
        if isinstance(raw.column.type, NullType):
            return None
        return MixinAttribute(conflicts.COLUMN)
    if isinstance(raw, db.Column):
        return MixinAttribute(conflicts.COLUMN)
    if isinstance(raw, RelationshipProperty):
        return MixinAttribute(conflicts.RELATIONSHIP)
    if isinstance(raw, ColumnProperty):
        return MixinAttribute(conflicts.COLUMN)
    if isinstance(raw, MapperProperty):
        return MixinAttribute(conflicts.OTHER)
    if isinstance(raw, type):
        return None
    if isinstance(raw, classmethod):
        return MixinAttribute(conflicts.CLASSMETHOD, _marked(raw, raw.__func__))
    if isinstance(raw, staticmethod):
        return MixinAttribute(conflicts.STATICMETHOD, _marked(raw, raw.__func__))
    if isinstance(raw, property):
        return MixinAttribute(conflicts.PROPERTY, _marked(raw, raw.fget))
    if isinstance(raw, functools.cached_property):
        return MixinAttribute(conflicts.PROPERTY, _marked(raw, raw.func))
    hybrid = _hybrid_kind(raw)
    if hybrid is not None:
        return hybrid
    if isinstance(raw, (types.FunctionType, functools.partialmethod)) or callable(raw):
        return MixinAttribute(conflicts.METHOD, _marked(raw))
    if hasattr(raw, "__get__"):
        return MixinAttribute(conflicts.OTHER)
    return None


# ---------------------------------------------------------------------------
# Internals
# ---------------------------------------------------------------------------


def _target_model(model_name: str, refiner: str, mixin_cls: type):
    """The model to extend and the feature it belongs to.

    A declared extension (the registry holds it, with its base's import
    name) is looked up inside the base package. Anything else is looked up
    by class name across every mapped model, and is warned about when it
    comes from a feature of a booted product.
    """
    registry = get_registry()
    entry = registry.declared(refiner, "model", model_name)
    base_import = getattr(entry, "base_import", "") if entry else ""

    if entry is None and registry.is_product_feature(refiner):
        logger.warning(
            "%s applies %s to the model %s without declaring it. Declare it in "
            "the pyproject.toml of %s ([tool.splent.refinement] refines, and "
            "the model in [tool.splent.refinement.extends] models) so the boot "
            "checks it against the other refiners before anything is applied.",
            refiner,
            mixin_cls.__name__,
            model_name,
            refiner,
        )

    if base_import:
        model_cls = _find_model(model_name, package=base_import, refiner=refiner)
        return model_cls, entry.base
    model_cls = _find_model(model_name, refiner=refiner)
    if model_cls is None:
        return None, ""
    return model_cls, module_owner(model_cls.__module__)


def _mixin_items(mixin_cls: type, model_name: str | None):
    """(name, raw value, defining class) for each public mixin attribute.

    vars() over the MRO (most derived first) instead of dir()+getattr(),
    because getattr() would bind classmethods to the mixin and hide
    properties.
    Annotation-only names are warned about when ``model_name`` is given.
    """
    seen: set[str] = set()
    for klass in mixin_cls.__mro__:
        if klass is object:
            continue
        for attr_name, raw in vars(klass).items():
            if attr_name in seen:
                continue
            seen.add(attr_name)
            if attr_name.startswith("_"):
                continue
            yield attr_name, raw, klass

        try:
            annotations = inspect.get_annotations(klass)
        except Exception:  # unresolvable annotations: nothing to report
            annotations = {}
        for attr_name in annotations:
            if attr_name in seen or attr_name.startswith("_"):
                continue
            seen.add(attr_name)
            if model_name is not None:
                _skip(
                    model_name,
                    attr_name,
                    "it is only an annotation; give it a value such as "
                    "mapped_column(<type>)",
                )


def _unsupported_reason(raw) -> str:
    if isinstance(raw, MappedColumn):
        return (
            "mapped_column() needs an explicit type in a mixin, "
            "e.g. mapped_column(db.String(50))"
        )
    return (
        f"{type(raw).__name__} attributes are not injected "
        "(columns, relationships and methods are)"
    )


def _skip(model_name: str, attr_name: str, reason: str) -> None:
    logger.warning(
        "Mixin attribute %s.%s not applied: %s.", model_name, attr_name, reason
    )


def _origin(klass: type) -> str:
    return f"{klass.__module__}.{klass.__qualname__}"


def _marked(*objects) -> bool:
    return any(getattr(obj, "__override__", False) is True for obj in objects)


def _hybrid_kind(raw) -> MixinAttribute | None:
    """SQLAlchemy hybrids are descriptors, not callables, so name their kind."""
    from sqlalchemy.ext.hybrid import hybrid_method, hybrid_property

    if isinstance(raw, hybrid_property):
        return MixinAttribute(conflicts.PROPERTY, _marked(raw, raw.fget))
    if isinstance(raw, hybrid_method):
        return MixinAttribute(conflicts.METHOD, _marked(raw, raw.func))
    return None


def _column_name(raw, attr_name: str) -> str:
    """The table column a raw Column would create (its own name or the key)."""
    if isinstance(raw, MappedColumn):
        raw = raw.column
    if isinstance(raw, db.Column):
        return raw.name or attr_name
    return attr_name


def _base_defines(model_cls: type, name: str) -> bool:
    """True when the model defines ``name`` itself (not a refiner).

    Reads the class dictionaries, because hasattr() would run descriptors such as
    Flask-SQLAlchemy's ``query``, which needs an application context.
    """
    if name in _injected_names(model_cls):
        return False
    if any(name in vars(klass) for klass in model_cls.__mro__):
        return True
    table = getattr(model_cls, "__table__", None)
    return table is not None and name in table.c


def _base_maps(model_cls: type, name: str) -> bool:
    """True when ``name`` is a column or relationship of the model."""
    table = getattr(model_cls, "__table__", None)
    if table is not None and name in table.c:
        return True
    mapper = getattr(model_cls, "__mapper__", None)
    return mapper is not None and mapper.has_property(name)


def _injected_names(model_cls: type) -> set[str]:
    names = set(_INJECTED.get(model_cls, {}))
    table = getattr(model_cls, "__table__", None)
    if table is not None:
        names |= {
            col.key for col in table.columns if (col.info or {}).get(REFINER_INFO_KEY)
        }
    return names


def _previous_injection(
    model_cls, record, names
) -> tuple[str | None, _Injection | None]:
    """Which of ``names`` a refiner already added to the model, and who."""
    for name in names:
        if name in record:
            return name, record[name]
    table = getattr(model_cls, "__table__", None)
    for name in names:
        col = table.c.get(name) if table is not None else None
        tag = (col.info or {}).get(REFINER_INFO_KEY) if col is not None else None
        if tag:
            return name, _Injection(tag, "", "")
        mapper = getattr(model_cls, "__mapper__", None)
        if mapper is not None and mapper.has_property(name):
            tag = mapper.get_property(name).info.get(REFINER_INFO_KEY)
            if tag:
                return name, _Injection(tag, "", "")
    return None, None


def _inject(model_cls, model_name: str, attr_name: str, raw, refiner: str) -> bool:
    """Inject one raw mixin attribute into ``model_cls``. True if applied."""
    if isinstance(raw, declared_attr):
        raw = raw.fget(model_cls)

    if isinstance(raw, MappedColumn):
        raw = raw.column

    # Column injection
    if isinstance(raw, db.Column):
        return _inject_column(model_cls, model_name, attr_name, raw, refiner)

    # Relationship (or another mapper property)
    if isinstance(raw, MapperProperty):
        raw.info[REFINER_INFO_KEY] = refiner
        setattr(model_cls, attr_name, raw)
        logger.info("Extended %s with relationship: %s", model_name, attr_name)
        return True

    # Methods, properties, classmethods, staticmethods and other descriptors
    # or callables, copied raw so they bind to the model.
    setattr(model_cls, attr_name, raw)
    logger.info("Extended %s with method: %s", model_name, attr_name)
    return True


def _inject_column(model_cls, model_name: str, attr_name: str, attr, refiner) -> bool:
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


def _find_model(
    name: str, package: str | None = None, *, refiner: str = ""
) -> type | None:
    """Find a SQLAlchemy model class by name in the mapper registry.

    With ``package``, only models whose module lives in that package count.
    Without it every mapped model counts, and two with the name raise
    FeatureError, because the mixin would land on whichever came first.
    """
    matches = []
    for mapper in db.Model.registry.mappers:
        cls = mapper.class_
        if cls.__name__ != name:
            continue
        module = cls.__module__ or ""
        if package and module != package and not module.startswith(package + "."):
            continue
        matches.append(cls)
    if len(matches) > 1:
        from splent_framework.managers.feature_loader import FeatureError

        where = ", ".join(sorted(f"{c.__module__}.{c.__name__}" for c in matches))
        who = refiner or "the caller"
        if package:
            raise FeatureError(
                f"{len(matches)} mapped models of {package} are named {name} "
                f"({where}), so the mixin of {who} cannot tell which one to "
                f"extend. Keep a single model class named {name} in {package}."
            )
        raise FeatureError(
            f"{len(matches)} mapped models are named {name} ({where}), so "
            f"{who} cannot tell which one to extend. Declare the refinement in "
            f"the pyproject.toml of {who} ([tool.splent.refinement] refines, "
            "and the model in [tool.splent.refinement.extends] models), so the "
            "model is looked up in the feature it refines."
        )
    return matches[0] if matches else None
