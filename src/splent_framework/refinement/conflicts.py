"""
Conflict rules between refiners.

One set of rules, two callers. The framework runs them at boot on facts taken
from the imported features (see ``refinement/facts.py``), before any mixin is
applied. The CLI runs them before boot on the same facts, read statically
(declarations from pyproject.toml, mixin and model attributes from an AST
reading of the sources, template files from a walk of ``templates/``). So this
module itself imports only the standard library, and its data classes hold
only strings, sets, mappings and booleans, which a caller fills without
importing any feature. Importing it through the ``splent_framework`` package
still runs the package's ``__init__``, which loads Flask and SQLAlchemy; a
caller that has the framework installed, as the CLI does, pays that once.

Usage::

    from splent_framework.refinement.conflicts import (
        BaseFacts, RefinerFacts, find_conflicts, format_conflicts,
    )

    conflicts = find_conflicts(
        [RefinerFacts("splent_feature_auth_2fa", "splent_feature_auth",
                      overrides={"templates": {"auth/login_form.html"}},
                      model_attributes={"User": {"otp_secret": "column"}},
                      templates={"auth/login_form.html"})],
        {"splent_feature_auth": BaseFacts("splent_feature_auth",
                                          model_attributes={"User": {"id", "email"}},
                                          templates={"auth/login_form.html"})},
    )
    if conflicts:
        print(format_conflicts(conflicts))

The rules, by ``Conflict.code``, are these.

``chain``
    A refiner whose base is itself a refiner. Chains are not supported.
``duplicate-override``
    Two refiners override the same target. Templates and services live in one
    namespace for the whole product (a template path, a service name), so any
    two refiners claiming the same one collide. Hooks collide only between
    refiners of the same base, because a replacement removes only the
    callbacks of the replacing feature's own base.
``attribute-twice``
    Two refiners of one base add an attribute with the same name to the same
    model, whatever its kind.
``shadows-base``
    A refiner adds an attribute its base model already defines. Only a method,
    property, classmethod or staticmethod marked with ``@typing.override``
    may do so. For a property, put the decorator right above the ``def``
    (below ``@property``), because a property object cannot carry the mark.
``undeclared-template``
    A refiner ships a template whose path its base ships too, without
    declaring it in ``[tool.splent.refinement.overrides] templates``.
``missing-template``
    A refiner declares a template override it does not ship.

``duplicate-route`` is reported by the feature loader when the routes a
refiner adds through ``extends.routes`` repeat a URL of the base blueprint or
of another refiner. Its message is built here so the wording stays in one
place, but ``find_conflicts`` does not produce it.
"""

from __future__ import annotations

import os
import posixpath
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

# ---------------------------------------------------------------------------
# Stable vocabulary
# ---------------------------------------------------------------------------

CHAIN = "chain"
DUPLICATE_OVERRIDE = "duplicate-override"
ATTRIBUTE_TWICE = "attribute-twice"
SHADOWS_BASE = "shadows-base"
UNDECLARED_TEMPLATE = "undeclared-template"
MISSING_TEMPLATE = "missing-template"
DUPLICATE_ROUTE = "duplicate-route"

CODES = (
    CHAIN,
    DUPLICATE_OVERRIDE,
    ATTRIBUTE_TWICE,
    SHADOWS_BASE,
    UNDECLARED_TEMPLATE,
    MISSING_TEMPLATE,
    DUPLICATE_ROUTE,
)

# Override categories, named as in [tool.splent.refinement.overrides].
TEMPLATES = "templates"
SERVICES = "services"
HOOKS = "hooks"
OVERRIDE_CATEGORIES = (TEMPLATES, SERVICES, HOOKS)

# Attribute kinds a mixin can add to a model.
COLUMN = "column"
RELATIONSHIP = "relationship"
METHOD = "method"
PROPERTY = "property"
CLASSMETHOD = "classmethod"
STATICMETHOD = "staticmethod"
OTHER = "other"
ATTRIBUTE_KINDS = (
    COLUMN,
    RELATIONSHIP,
    METHOD,
    PROPERTY,
    CLASSMETHOD,
    STATICMETHOD,
    OTHER,
)

# Kinds that may replace an attribute of the base, when marked @override.
OVERRIDABLE_KINDS = frozenset({METHOD, PROPERTY, CLASSMETHOD, STATICMETHOD})

FEATURE_PREFIX = "splent_feature_"

_WORD = {TEMPLATES: "template", SERVICES: "service", HOOKS: "hook"}

DEFAULT_HEADER = "The refiners of this product collide, so it cannot start."


# ---------------------------------------------------------------------------
# Facts
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class MixinAttribute:
    """One attribute a mixin adds to a model.

    ``kind`` is one of :data:`ATTRIBUTE_KINDS`. ``marked_override`` is True
    when the attribute carries the standard ``@typing.override`` mark
    (``__override__ = True`` on the function, or on the function a property,
    classmethod or staticmethod wraps).
    """

    kind: str = OTHER
    marked_override: bool = False

    def __post_init__(self) -> None:
        if self.kind not in ATTRIBUTE_KINDS:
            raise ValueError(
                f"Unknown attribute kind {self.kind!r}. Use one of "
                f"{', '.join(ATTRIBUTE_KINDS)}."
            )

    @property
    def may_shadow(self) -> bool:
        """True when this attribute may replace one the base defines."""
        return self.marked_override and self.kind in OVERRIDABLE_KINDS


@dataclass
class RefinerFacts:
    """What one refiner declares and brings.

    name
        The refiner's package name, e.g. ``splent_feature_auth_2fa``.
    base
        The package name of the feature it refines.
    overrides
        Declared override targets by category, as ``{"templates": {...},
        "services": {...}, "hooks": {...}}``. Any iterable of strings works.
    model_extensions
        Declared model extensions, ``{model name: mixin class name}``.
    model_attributes
        What each mixin adds, ``{model name: {attribute: kind}}``. A kind is
        a :class:`MixinAttribute` or a plain kind string (unmarked).
    templates
        Template files the refiner ships, as paths relative to its
        ``templates/`` folder (``events/list.html``). None when unknown, which
        skips the template rules for this refiner.
    """

    name: str
    base: str
    overrides: Mapping[str, Iterable[str]] = field(default_factory=dict)
    model_extensions: Mapping[str, str] = field(default_factory=dict)
    model_attributes: Mapping[str, Mapping[str, MixinAttribute | str]] = field(
        default_factory=dict
    )
    templates: Iterable[str] | None = None

    def __post_init__(self) -> None:
        unknown = sorted(set(self.overrides) - set(OVERRIDE_CATEGORIES))
        if unknown:
            raise ValueError(
                f"Unknown override categories {', '.join(unknown)} for "
                f"{self.name}. Use templates, services, hooks."
            )

    def override_targets(self, category: str) -> frozenset[str]:
        """The declared targets of one category, normalised."""
        targets = self.overrides.get(category) or ()
        if category == TEMPLATES:
            return frozenset(_template_path(t) for t in targets)
        return frozenset(targets)

    def attributes_of(self, model: str) -> dict[str, MixinAttribute]:
        """What the mixin for ``model`` adds, every kind as a MixinAttribute."""
        return {
            name: _attribute(value)
            for name, value in (self.model_attributes.get(model) or {}).items()
        }

    def shipped_templates(self) -> frozenset[str] | None:
        if self.templates is None:
            return None
        return frozenset(_template_path(t) for t in self.templates)


@dataclass
class BaseFacts:
    """What a refined feature defines.

    name
        The base's package name.
    is_refiner
        True when the base itself refines another feature (a chain).
    model_attributes
        Attributes each of its models defines, ``{model name: {attribute}}``.
        A model left out is not checked for shadowing.
    templates
        Template files it ships, relative to its ``templates/`` folder. None
        when unknown.
    refines
        What the base refines when it is a refiner, to name the original base
        in the chain message. Optional.
    """

    name: str
    is_refiner: bool = False
    model_attributes: Mapping[str, Iterable[str]] = field(default_factory=dict)
    templates: Iterable[str] | None = None
    refines: str = ""

    def shipped_templates(self) -> frozenset[str] | None:
        if self.templates is None:
            return None
        return frozenset(_template_path(t) for t in self.templates)


@dataclass(frozen=True)
class Conflict:
    """One collision between refiners, or between a refiner and its base."""

    code: str
    features: tuple[str, ...]
    target: str
    message: str


# ---------------------------------------------------------------------------
# Rules
# ---------------------------------------------------------------------------


def find_conflicts(
    refiners: list[RefinerFacts],
    bases: Mapping[str, BaseFacts],
    *,
    uvl_names: Mapping[str, str] | None = None,
) -> list[Conflict]:
    """Return every conflict among ``refiners`` and with their ``bases``.

    ``bases`` maps a base package name to its facts. A base left out is
    simply not checked for the rules that need its facts (shadowing,
    undeclared templates). ``uvl_names`` maps package names to their UVL
    feature names for the ``!(a & b)`` suggestion; by default the name
    without the ``splent_feature_`` prefix is used.

    The result lists the rules in order (chain, duplicate-override,
    attribute-twice, shadows-base, undeclared-template, missing-template)
    and, within a rule, follows the order of ``refiners`` (duplicate
    overrides go category by category: templates, services, hooks).
    """
    refiners = list(refiners)
    found: list[Conflict] = []
    found += _chains(refiners, bases)
    found += _duplicate_overrides(refiners, uvl_names)
    found += _attributes_twice(refiners, uvl_names)
    found += _shadows(refiners, bases)
    found += _undeclared_templates(refiners, bases)
    found += _missing_templates(refiners)
    return found


def _chains(refiners, bases) -> list[Conflict]:
    by_name = {r.name: r for r in refiners}
    found = []
    for r in refiners:
        base_facts = bases.get(r.base)
        upper = by_name.get(r.base)
        if upper is None and not (base_facts and base_facts.is_refiner):
            continue
        original = upper.base if upper is not None else base_facts.refines
        found.append(chain(r.name, r.base, original))
    return found


def _duplicate_overrides(refiners, uvl_names) -> list[Conflict]:
    found = []
    claimed: dict[tuple, RefinerFacts] = {}
    for category in OVERRIDE_CATEGORIES:
        for r in refiners:
            for target in sorted(r.override_targets(category)):
                # Template paths and service names are global; a hook
                # replacement is scoped to the replacing feature's base.
                key = (
                    (category, r.base, target)
                    if category == HOOKS
                    else (category, target)
                )
                first = claimed.setdefault(key, r)
                if first.name != r.name:
                    found.append(
                        duplicate_override(
                            category,
                            target,
                            first.name,
                            r.name,
                            first.base,
                            r.base,
                            uvl_names=uvl_names,
                        )
                    )
    return found


def _attributes_twice(refiners, uvl_names) -> list[Conflict]:
    found = []
    claimed: dict[tuple[str, str, str], str] = {}
    for r in refiners:
        for model in r.model_attributes:
            for attr in sorted(r.attributes_of(model)):
                first = claimed.setdefault((r.base, model, attr), r.name)
                if first != r.name:
                    found.append(
                        attribute_twice(
                            model, attr, r.base, first, r.name, uvl_names=uvl_names
                        )
                    )
    return found


def _shadows(refiners, bases) -> list[Conflict]:
    found = []
    for r in refiners:
        base_facts = bases.get(r.base)
        if base_facts is None:
            continue
        for model in r.model_attributes:
            defined = base_facts.model_attributes.get(model)
            if defined is None:
                continue
            defined = set(defined)
            for attr, attribute in sorted(r.attributes_of(model).items()):
                if attr in defined and not attribute.may_shadow:
                    found.append(shadows_base(r.name, r.base, model, attr, attribute))
    return found


def _undeclared_templates(refiners, bases) -> list[Conflict]:
    found = []
    for r in refiners:
        shipped = r.shipped_templates()
        base_facts = bases.get(r.base)
        if shipped is None or base_facts is None:
            continue
        base_shipped = base_facts.shipped_templates()
        if base_shipped is None:
            continue
        declared = r.override_targets(TEMPLATES)
        for path in sorted((shipped & base_shipped) - declared):
            found.append(undeclared_template(r.name, r.base, path))
    return found


def _missing_templates(refiners) -> list[Conflict]:
    found = []
    for r in refiners:
        shipped = r.shipped_templates()
        if shipped is None:
            continue
        for path in sorted(r.override_targets(TEMPLATES) - shipped):
            found.append(missing_template(r.name, r.base, path))
    return found


# ---------------------------------------------------------------------------
# Conflict builders (public so the runtime checks share the wording)
# ---------------------------------------------------------------------------


def chain(refiner: str, base: str, original: str = "") -> Conflict:
    if original == refiner:
        message = (
            f"{refiner} refines {base}, which itself refines {refiner}. Two "
            "features cannot refine each other. Remove one of the two "
            "refinements."
        )
    elif original:
        message = (
            f"{refiner} refines {base}, which itself refines {original}. Chains "
            f"of refiners are not supported. Make {refiner} refine {original} "
            "directly."
        )
    else:
        message = (
            f"{refiner} refines {base}, which is itself a refiner. Chains of "
            f"refiners are not supported. Make {refiner} refine the original "
            "base feature directly."
        )
    return Conflict(CHAIN, (refiner, base), base, message)


def duplicate_override(
    category: str,
    target: str,
    first: str,
    second: str,
    first_base: str,
    second_base: str | None = None,
    *,
    uvl_names: Mapping[str, str] | None = None,
) -> Conflict:
    """Two refiners override one target. ``category`` is templates, services
    or hooks."""
    word = _WORD.get(category, category)
    second_base = second_base or first_base
    if second_base == first_base:
        where = f"the {word} {target} of {first_base}"
    else:
        where = f"the {word} {target} (of {first_base} and {second_base})"
    message = (
        f"{first} and {second} both override {where}. Only one refiner may "
        "override it. Keep the override in one of them, or declare them "
        f"incompatible in the UVL with {_exclusion(first, second, uvl_names)}."
    )
    return Conflict(DUPLICATE_OVERRIDE, (first, second), target, message)


def attribute_twice(
    model: str,
    attr: str,
    base: str,
    first: str,
    second: str,
    *,
    column: str | None = None,
    uvl_names: Mapping[str, str] | None = None,
) -> Conflict:
    """Two refiners add one attribute to a model.

    ``column`` is the table column the two collide on, when it is not
    ``attr`` (``second`` declares ``attr = db.Column("<column>", ...)``).
    Only the runtime check sees column names.
    """
    if column and column != attr:
        what, target = f"the column {column}", column
        aside = f" ({second} declares it as {attr})"
    else:
        what, target, aside = attr, attr, ""
    message = (
        f"{first} and {second} both add {what} to the model {model} of "
        f"{base}{aside}. Rename it in one of the mixins, or declare them "
        f"incompatible in the UVL with {_exclusion(first, second, uvl_names)}."
    )
    return Conflict(ATTRIBUTE_TWICE, (first, second), f"{model}.{target}", message)


def defined_twice(
    refiner: str, model: str, attr: str, first: str, second: str
) -> Conflict:
    """One refiner brings two different definitions of an attribute (found
    while applying mixins, never by find_conflicts)."""
    message = (
        f"{refiner} defines {attr} in {first} and in {second}, and both reach "
        f"the model {model}. Keep one of the two definitions."
    )
    return Conflict(ATTRIBUTE_TWICE, (refiner,), f"{model}.{attr}", message)


def shadows_base(
    refiner: str,
    base: str,
    model: str,
    attr: str,
    attribute: MixinAttribute | str,
    *,
    base_is_mapped: bool = False,
    base_attr: str | None = None,
) -> Conflict:
    """A refiner's attribute takes the name of one its base model defines.

    ``base_is_mapped`` says the base's attribute is a column or relationship,
    which not even a method marked @typing.override may replace.
    ``base_attr`` is the name of the base that collides, when it is not
    ``attr`` (a column declared as ``attr = db.Column("<base_attr>", ...)``).
    Only the runtime check knows either; the facts carry attribute names only.
    """
    attribute = _attribute(attribute)
    kind = attribute.kind
    noun = "attribute" if kind == OTHER else kind
    taken = base_attr or attr
    named = f" (column {taken})" if taken != attr else ""
    head = (
        f"{refiner} adds the {noun} {attr}{named} to the model {model}, but "
        f"{base} already defines {model}.{taken}."
    )
    if base_is_mapped and kind in OVERRIDABLE_KINDS:
        tail = (
            f" It is a column or relationship there, which a {kind} cannot "
            "replace, even marked with @typing.override. Rename it in the mixin."
        )
    elif kind in OVERRIDABLE_KINDS:
        tail = (
            " Rename it in the mixin, or mark it with @typing.override if it is "
            f"meant to replace the {kind} of the base."
        )
    else:
        tail = (
            f" A refiner cannot replace a{'n' if noun[0] in 'aeiou' else ''} "
            f"{noun} of its base. Rename it in the mixin."
        )
    return Conflict(SHADOWS_BASE, (refiner, base), f"{model}.{taken}", head + tail)


def undeclared_template(refiner: str, base: str, path: str) -> Conflict:
    message = (
        f"{refiner} ships the template {path}, which its base {base} also "
        "ships, without declaring it as an override. Declare it in "
        "[tool.splent.refinement.overrides] templates, or rename or remove "
        "the file."
    )
    return Conflict(UNDECLARED_TEMPLATE, (refiner, base), path, message)


def missing_template(refiner: str, base: str, path: str) -> Conflict:
    message = (
        f"{refiner} declares an override of the template {path} of {base}, but "
        f"does not ship templates/{path}. Add the file, or remove the "
        "declaration."
    )
    return Conflict(MISSING_TEMPLATE, (refiner, base), path, message)


def duplicate_route(
    blueprint: str,
    base: str,
    rule: str,
    methods: Iterable[str],
    first: str,
    second: str,
    *,
    uvl_names: Mapping[str, str] | None = None,
) -> Conflict:
    """``first`` is the base or a refiner; ``second`` is the refiner whose
    route module added the repeated rule."""
    shown = " ".join(sorted(methods)) or "any method"
    if first == base:
        message = (
            f"{second} adds the route {shown} {rule} to the blueprint "
            f"{blueprint}, but {base} already serves it. Flask would answer "
            f"with the route of {base} and never reach the new one. Give the "
            "route another URL."
        )
    else:
        message = (
            f"{first} and {second} both add the route {shown} {rule} to the "
            f"blueprint {blueprint} of {base}. Give one of them another URL, or "
            "declare them incompatible in the UVL with "
            f"{_exclusion(first, second, uvl_names)}."
        )
    return Conflict(DUPLICATE_ROUTE, (first, second), rule, message)


def format_conflicts(
    conflicts: Iterable[Conflict], header: str = DEFAULT_HEADER
) -> str:
    """One text block, the header first and then one line per conflict."""
    return header + "".join(f"\n  - {conflict.message}" for conflict in conflicts)


# ---------------------------------------------------------------------------
# Helpers for the callers that fill the facts
# ---------------------------------------------------------------------------


def refiner_facts_from_declaration(name: str, raw) -> RefinerFacts | None:
    """Facts from a ``[tool.splent.refinement]`` table (pyproject.toml or
    splent.contracts.json), or None when the feature refines nothing.

    Fills name, base, overrides and model_extensions. What the mixins add
    and which templates the feature ships come from its code, so the caller
    sets ``model_attributes`` and ``templates``. Raises ValueError, naming
    the key path, when the table has the wrong shape.
    """
    from splent_framework.refinement.parser import parse_refinement

    config = parse_refinement(raw or {})
    if config is None:
        return None
    return RefinerFacts(
        name=name,
        base=config.refines,
        overrides={
            TEMPLATES: {o.target for o in config.overrides_templates},
            SERVICES: {o.target for o in config.overrides_services},
            HOOKS: {o.target for o in config.overrides_hooks},
        },
        model_extensions={m.target: m.mixin for m in config.extends_models},
    )


def template_files(folder: str) -> frozenset[str]:
    """Every template file under ``folder``, relative and with ``/``.

    Hidden files and folders (``.DS_Store``) and editor backups (``~``) are
    left out, since they are not templates and two features both carrying
    one must not look like a collision. A missing folder ships nothing.
    """
    found = set()
    for root, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for name in files:
            if name.startswith(".") or name.endswith("~"):
                continue
            rel = os.path.relpath(os.path.join(root, name), folder)
            found.add(_template_path(rel))
    return frozenset(found)


def uvl_name(feature: str, uvl_names: Mapping[str, str] | None = None) -> str:
    """The UVL name of a feature package, as given or else without the prefix."""
    if uvl_names and feature in uvl_names:
        return uvl_names[feature]
    if feature.startswith(FEATURE_PREFIX):
        return feature[len(FEATURE_PREFIX) :]
    return feature


def _exclusion(first: str, second: str, uvl_names) -> str:
    return f"!({uvl_name(first, uvl_names)} & {uvl_name(second, uvl_names)})"


def _attribute(value) -> MixinAttribute:
    if isinstance(value, MixinAttribute):
        return value
    return MixinAttribute(str(value))


def _template_path(path: str) -> str:
    """``./events//list.html`` and ``events\\list.html`` are events/list.html."""
    normalised = posixpath.normpath(str(path).replace("\\", "/"))
    return normalised[2:] if normalised.startswith("./") else normalised
