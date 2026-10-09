"""
Facts for the boot conflict check, taken from the features themselves.

The FeatureManager calls :func:`collect_runtime_facts` once the refinement
registry holds the product's declarations and before any feature loads, so
before any mixin is applied. Declarations come from the registry; what each
mixin adds is read from the imported mixin class; what each base model
defines, from the imported model class; template files, from the
``templates/`` folder found through each package. The result feeds
:func:`splent_framework.refinement.conflicts.find_conflicts`.

Importing a mixin or a model this early runs the feature package's
``__init__`` ahead of its turn, so a refiner's ``__init__`` runs before its
base has loaded. Whatever it registers at import time stays registered (the
loader does not import it again), and a hook replacement it makes waits
until every feature has loaded, because the registry is loading meanwhile.
The package is imported from the product's own copy (the caller puts every
declared feature's src on sys.path first, as NamespaceManager does at app
creation). One that cannot be imported is warned about and left out of the
facts, so the boot check runs without them and only the checks made while
applying each mixin remain; the loader reports the error in its turn.
"""

from __future__ import annotations

import importlib
import logging

from splent_framework.refinement import model_extender
from splent_framework.refinement.conflicts import (
    HOOKS,
    SERVICES,
    TEMPLATES,
    BaseFacts,
    RefinerFacts,
)
from splent_framework.refinement.registry import module_owner
from splent_framework.refinement.templates import package_import, shipped_templates

logger = logging.getLogger(__name__)

_CATEGORY = {"template": TEMPLATES, "service": SERVICES, "hook": HOOKS}


def collect_runtime_facts(registry) -> tuple[list[RefinerFacts], dict[str, BaseFacts]]:
    """RefinerFacts for every refiner of the registry, BaseFacts for each base."""
    records = registry.refiner_records()
    refiner_names = {record.refiner for record in records}
    refiners: list[RefinerFacts] = []
    extended: dict[str, set[str]] = {}

    for record in records:
        overrides: dict[str, set[str]] = {
            TEMPLATES: set(),
            SERVICES: set(),
            HOOKS: set(),
        }
        extensions: dict[str, str] = {}
        for entry in registry.entries_of(record.refiner):
            if entry.category in _CATEGORY:
                overrides[_CATEGORY[entry.category]].add(entry.target)
            elif entry.category == "model":
                extensions[entry.target] = entry.replacement
        refiner_import = package_import(record.refiner, record.refiner_import)
        refiners.append(
            RefinerFacts(
                name=record.refiner,
                base=record.base,
                overrides=overrides,
                model_extensions=extensions,
                model_attributes=_mixin_facts(refiner_import, extensions),
                templates=shipped_templates(refiner_import),
            )
        )
        extended.setdefault(record.base, set()).update(extensions)

    features = registry.features
    bases: dict[str, BaseFacts] = {}
    for record in records:
        if record.base in bases:
            continue
        base_import = package_import(
            record.base, record.base_import or features.get(record.base, "")
        )
        bases[record.base] = BaseFacts(
            name=record.base,
            is_refiner=record.base in refiner_names,
            model_attributes=_model_facts(base_import, extended.get(record.base, ())),
            templates=shipped_templates(base_import),
            refines=registry.refines_of(record.base) or "",
        )
    return refiners, bases


def _mixin_facts(refiner_import: str, extensions: dict[str, str]) -> dict:
    """{model: {attribute: MixinAttribute}} for each declared mixin found."""
    if not extensions or not refiner_import:
        return {}
    module = _import(f"{refiner_import}.models")
    if module is None:
        return {}
    facts = {}
    for model, mixin_name in extensions.items():
        mixin_cls = getattr(module, mixin_name, None)
        if isinstance(mixin_cls, type):
            facts[model] = model_extender.mixin_attributes(mixin_cls)
    return facts


def _model_facts(base_import: str, models) -> dict:
    """{model: {attribute}} for each extended model found in the base."""
    if not models or not base_import:
        return {}
    _import(f"{base_import}.models")
    from splent_framework.managers.feature_loader import FeatureError

    facts = {}
    for model in sorted(models):
        try:
            model_cls = model_extender._find_model(model, package=base_import)
        except FeatureError:
            continue
        if model_cls is not None:
            facts[model] = model_extender.model_attributes(model_cls)
    return facts


def _import(name: str):
    try:
        return importlib.import_module(name)
    except Exception as e:  # reported by the loader when the feature loads
        logger.warning(
            "Cannot import %s (%s: %s), so the boot check of the refiners "
            "runs without the model facts of %s. Its mixins are still checked "
            "while they are applied, and the loader reports the error when %s "
            "loads.",
            name,
            type(e).__name__,
            e,
            module_owner(name),
            module_owner(name),
        )
        return None
