"""
RefinementParser — reads extensible and refinement declarations from pyproject.toml.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class ExtensibleContract:
    """What a base feature declares as overridable/extendable."""

    services: list[str] = field(default_factory=list)
    templates: list[str] = field(default_factory=list)
    models: list[str] = field(default_factory=list)
    hooks: list[str] = field(default_factory=list)
    routes: bool = False  # if True, other features can add routes to this blueprint


@dataclass
class RefinementOverride:
    target: str
    replacement: str = ""


@dataclass
class RefinementModelExtension:
    target: str  # base model name, e.g. "User"
    mixin: str  # mixin class name, e.g. "User2FAMixin"


@dataclass
class RefinementRouteAddition:
    blueprint: str  # base blueprint name, e.g. "auth"
    module: str  # module with routes, e.g. "routes_2fa"


@dataclass
class RefinementConfig:
    """What a refining feature declares about its overrides."""

    refines: str  # base feature name, e.g. "splent_feature_auth"
    overrides_services: list[RefinementOverride] = field(default_factory=list)
    overrides_templates: list[RefinementOverride] = field(default_factory=list)
    overrides_hooks: list[RefinementOverride] = field(default_factory=list)
    extends_models: list[RefinementModelExtension] = field(default_factory=list)
    adds_routes: list[RefinementRouteAddition] = field(default_factory=list)


def parse_extensible(raw: dict) -> ExtensibleContract:
    """Parse [tool.splent.contract.extensible] from pyproject.toml data.

    Raises ValueError naming the key path when the declaration has the wrong
    shape, so the caller can report it against the feature.
    """
    if not raw:
        return ExtensibleContract()
    if not isinstance(raw, dict):
        raise ValueError(
            f"contract.extensible must be a table, got {type(raw).__name__}"
        )

    routes = raw.get("routes", False)
    if not isinstance(routes, bool):
        raise ValueError(
            "contract.extensible.routes must be true or false, "
            f"got {type(routes).__name__}"
        )

    return ExtensibleContract(
        services=_list(raw.get("services"), "contract.extensible.services"),
        templates=_list(raw.get("templates"), "contract.extensible.templates"),
        models=_list(raw.get("models"), "contract.extensible.models"),
        hooks=_list(raw.get("hooks"), "contract.extensible.hooks"),
        routes=routes,
    )


def parse_refinement(raw: dict) -> RefinementConfig | None:
    """Parse [tool.splent.refinement] from pyproject.toml data.

    Returns None if the feature does not declare any refinement. Raises
    ValueError naming the key path (for example
    ``refinement.extends.models[0] is missing "mixin"``) when the
    declaration has the wrong shape.
    """
    if not isinstance(raw, dict):
        raise ValueError(f"refinement must be a table, got {type(raw).__name__}")

    refines = raw.get("refines")
    overrides = _table(raw.get("overrides"), "refinement.overrides")
    extends = _table(raw.get("extends"), "refinement.extends")
    if not refines:
        if any(overrides.values()) or any(extends.values()):
            raise ValueError(
                'refinement declares overrides or extends but no "refines"'
            )
        return None
    if not isinstance(refines, str):
        raise ValueError(
            "refinement.refines must be a string naming the base feature, "
            f"got {type(refines).__name__}"
        )

    def overrides_of(key: str) -> list[RefinementOverride]:
        path = f"refinement.overrides.{key}"
        return [
            RefinementOverride(
                target=_required(o, "target", f"{path}[{i}]"),
                replacement=o.get("replacement", ""),
            )
            for i, o in enumerate(_list_of_dicts(overrides.get(key), path))
        ]

    models_path = "refinement.extends.models"
    routes_path = "refinement.extends.routes"
    return RefinementConfig(
        refines=refines,
        overrides_services=overrides_of("services"),
        overrides_templates=overrides_of("templates"),
        overrides_hooks=overrides_of("hooks"),
        extends_models=[
            RefinementModelExtension(
                target=_required(o, "target", f"{models_path}[{i}]"),
                mixin=_required(o, "mixin", f"{models_path}[{i}]"),
            )
            for i, o in enumerate(_list_of_dicts(extends.get("models"), models_path))
        ],
        adds_routes=[
            RefinementRouteAddition(
                blueprint=_required(o, "blueprint", f"{routes_path}[{i}]"),
                module=_required(o, "module", f"{routes_path}[{i}]"),
            )
            for i, o in enumerate(_list_of_dicts(extends.get("routes"), routes_path))
        ],
    )


def _table(val, path: str) -> dict:
    if val is None:
        return {}
    if not isinstance(val, dict):
        raise ValueError(f"{path} must be a table, got {type(val).__name__}")
    return val


def _required(item: dict, key: str, path: str) -> str:
    value = item.get(key)
    if value is None or value == "":
        raise ValueError(f'{path} is missing "{key}"')
    return value


def _list(val, path: str) -> list[str]:
    if val is None:
        return []
    if isinstance(val, list):
        return [str(x) for x in val]
    raise ValueError(f"{path} must be a list, got {type(val).__name__}")


def _list_of_dicts(val, path: str) -> list[dict]:
    if val is None:
        return []
    if not isinstance(val, list):
        raise ValueError(f"{path} must be a list of tables, got {type(val).__name__}")
    for i, item in enumerate(val):
        if not isinstance(item, dict):
            raise ValueError(f"{path}[{i}] must be a table, got {type(item).__name__}")
    return val
