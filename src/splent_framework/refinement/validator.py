"""
RefinementValidator — validates that refinement overrides target extensible points.
"""

from __future__ import annotations

from splent_framework.refinement import conflicts as rules
from splent_framework.refinement.parser import (
    ExtensibleContract,
    RefinementConfig,
)


def validate_refinements(
    refinements: dict[str, RefinementConfig],
    extensibles: dict[str, ExtensibleContract],
    known_features: set[str],
    *,
    conflicts: bool = True,
) -> list[str]:
    """Validate all refinement declarations against extensible contracts.

    Parameters
    ----------
    refinements : dict[str, RefinementConfig]
        Mapping of refiner feature name -> its refinement config.
    extensibles : dict[str, ExtensibleContract]
        Mapping of base feature name -> its extensible contract.
    known_features : set[str]
        Set of all feature names in the product.
    conflicts : bool
        Also report the conflicts the declarations alone show (a chain of
        refiners, two refiners overriding one target), worded as
        :func:`splent_framework.refinement.conflicts.find_conflicts` words
        them. The boot passes False and runs every conflict rule itself, on
        facts taken from the features.

    Returns
    -------
    list[str]
        List of error messages. Empty = all valid.
    """
    errors: list[str] = []
    # Targets that passed the contract checks, for the conflict rules.
    accepted: dict[str, dict[str, set[str]]] = {}

    for refiner, config in refinements.items():
        base = config.refines

        # 1. Base feature must exist
        if base not in known_features:
            errors.append(
                f"{refiner}: refines '{base}' but it is not declared in the product."
            )
            continue

        ext = extensibles.get(base, ExtensibleContract())
        targets = accepted.setdefault(
            refiner, {category: set() for category in rules.OVERRIDE_CATEGORIES}
        )

        # 2-4. Service, template and hook overrides
        for category, declared, offered in (
            (rules.SERVICES, config.overrides_services, ext.services),
            (rules.TEMPLATES, config.overrides_templates, ext.templates),
            (rules.HOOKS, config.overrides_hooks, ext.hooks),
        ):
            word = category[:-1]
            for override in declared:
                if override.target not in offered:
                    errors.append(
                        f"{refiner}: overrides {word} '{override.target}' from "
                        f"{base}, but {base} does not declare it as extensible."
                    )
                else:
                    targets[category].add(override.target)

        # 5. Model extensions
        #
        # Unlike overrides (a service/template/hook has one winner), model
        # extensions are ADDITIVE: several features may each add their own
        # columns to the same base model (editions adds Event.edition_id,
        # edition_staff adds Event.created_by). Two refiners adding the same
        # attribute, or one replacing an attribute of the base, collide; the
        # boot finds that from the mixin classes themselves (conflict rules
        # attribute-twice and shadows-base). Here only extending a model the
        # base did not declare extensible is an error.
        for model in config.extends_models:
            if model.target not in ext.models:
                errors.append(
                    f"{refiner}: extends model '{model.target}' from {base}, "
                    f"but {base} does not declare it as extensible."
                )

        # 6. Route additions
        for route in config.adds_routes:
            if not ext.routes:
                errors.append(
                    f"{refiner}: adds routes to blueprint '{route.blueprint}' from {base}, "
                    f"but {base} does not declare routes as extensible."
                )

    if conflicts:
        facts = [
            rules.RefinerFacts(name, refinements[name].refines, overrides=targets)
            for name, targets in accepted.items()
        ]
        errors.extend(c.message for c in rules.find_conflicts(facts, {}))

    return errors
