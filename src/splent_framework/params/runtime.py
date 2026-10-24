# splent_framework/params/runtime.py
#
# The values of the parameters features declare, resolved once at boot and
# read back with param().
#
# FeatureManager reads every feature's [tool.splent.config_schema] (from its
# pyproject.toml, or from splent.contracts.json in a built image) and the
# product's [tool.splent.config] before the first feature loads, and keeps
# them in a ParamRegistry. Right after a feature's inject_config runs, each
# key it declares is resolved here, weakest first:
#
#   default      the schema, else the feature's [tool.splent.config]
#   product      the product's [tool.splent.config], else its config.py
#   environment  a variable of the same name, the deployment's .env
#   panel        what an administrator stored, for bind = "runtime" only,
#                read by param() on every call
#
# The value goes into app.config under its own key, typed, so code and
# templates that read config.X keep working, and into the trace with the
# layer that decided it. Whatever the feature's inject_config wrote for the
# key is replaced: before, a feature's own parsing could quietly keep its
# default over a value the product chose, or over one it misread.
#
# A value the parameter does not accept stops the boot with the key, the
# layer and what was expected. Only a runtime parameter's environment value
# is logged and passed over instead, since the panel can still correct it.
#
# The environment of a development product holds every feature's default
# and every value the product decides, because product:env --merge writes
# them there. So an environment value equal to the product's is the
# product's, one equal to the default while the product decides nothing is
# the default, and one equal to the default while the product decides
# otherwise is a stale merge, which the product's value beats. Any other is
# the deployment's decision and wins; for a derivation parameter it is
# accepted and marked as drift in the trace.

import logging
import os

from splent_framework.configuration import layers
from splent_framework.params.schema import (
    MISSING,
    PLACEHOLDER,
    FeatureParams,
    Param,
    ParamError,
    short_name,
)

logger = logging.getLogger(__name__)

#: Where the app keeps its ParamRegistry.
PARAMS_KEY = "splent_params"

#: The source the trace gives a value from the product's pyproject.
PRODUCT_PYPROJECT = "product pyproject ([tool.splent.config])"

# The registry of the app built last, for register_settings, which is called
# without an app. Cleared per app like the nav and settings registries.
_current = None


class ParamRegistry:
    """The declared parameters of a product's features and the values the
    product decides in its [tool.splent.config]."""

    def __init__(self, product_config: dict | None = None) -> None:
        self.features: dict[str, FeatureParams] = {}
        self.product = dict(product_config or {})

    def add(self, declared: FeatureParams) -> None:
        if declared.params:
            self.features[declared.feature] = declared

    def declared(self, feature: str) -> FeatureParams | None:
        """The parameters of ``feature``, by package name or short name."""
        name = feature.rsplit(".", 1)[-1]
        found = self.features.get(name) or self.features.get(f"splent_feature_{name}")
        if found is None:
            for declared in self.features.values():
                if short_name(declared.feature) == name:
                    return declared
        return found

    def lookup(self, feature: str, key: str) -> Param:
        declared = self.declared(feature)
        param = declared.get(key) if declared else None
        if param is None:
            raise LookupError(
                f"{feature} declares no parameter {key} in its "
                "[tool.splent.config_schema]"
            )
        return param

    def owner(self, key: str) -> Param | None:
        """The parameter ``key`` of whichever feature declares it."""
        for declared in self.features.values():
            if key in declared.params:
                return declared.params[key]
        return None

    def secrets(self) -> set[str]:
        """The keys a schema marks ``type = "secret"``."""
        return {
            key
            for declared in self.features.values()
            for key, param in declared.params.items()
            if param.secret
        }


def install(app, registry: ParamRegistry) -> None:
    """Make ``registry`` the app's, and the one register_settings sees."""
    global _current
    app.extensions[PARAMS_KEY] = registry
    _current = registry


def clear() -> None:
    global _current
    _current = None


def current_registry() -> ParamRegistry | None:
    return _current


# -- boot ------------------------------------------------------------------


def resolve_feature(app, import_name: str, earlier: dict | None = None) -> None:
    """Resolve the parameters ``import_name`` declares into app.config.

    Called right after the feature's inject_config. ``earlier`` is the
    config trace as it was before that, so a value another feature set
    first (a provider handing over a setting it used to own) is told apart
    from what this feature's inject_config wrote. Raises ParamError listing
    every value refused.
    """
    registry = app.extensions.get(PARAMS_KEY)
    if registry is None:
        return
    declared = registry.features.get(import_name.rsplit(".", 1)[-1])
    if declared is None:
        return
    trace = app.extensions.setdefault("splent_config_trace", {})
    earlier = earlier or {}
    problems = []
    for param in declared.params.values():
        try:
            _resolve(app, registry, param, import_name, trace, earlier.get(param.key))
        except ParamError as e:
            problems.append(f"{param.key}: {e}")
    if problems:
        raise ParamError(
            f"{short_name(import_name)} cannot start with these values:\n"
            + "\n".join(f"  - {p}" for p in problems)
        )


def _resolve(app, registry, param, import_name, trace, prior) -> None:
    key = param.key
    default = None if param.default is MISSING else param.default

    product, product_source = _product_value(app, registry, param)
    feature, feature_source = _earlier_feature_value(param, import_name, prior)
    env = _environment_value(param)

    if env is not MISSING and not _carried(env, product, default):
        value, layer, source = env, layers.ENVIRONMENT, "operator environment"
    elif product is not MISSING:
        value, layer, source = product, layers.PRODUCT, product_source
    elif feature is not MISSING:
        value, layer, source = feature, layers.FEATURE, feature_source
    else:
        value, layer, source = default, layers.FEATURE, f"{import_name} (default)"

    if param.required and value in (None, ""):
        message = (
            "required, and neither the product's [tool.splent.config] nor the "
            "environment sets it"
        )
        if param.bind != "runtime":
            raise ParamError(message)
        logger.warning("%s of %s is %s.", key, param.short, message)

    previous = app.config.get(key, MISSING)
    app.config[key] = value
    entry = {
        "value": value,
        "source": source,
        "layer": layer,
        "action": "set",
        "param": param.type,
        "bind": param.bind,
    }
    if param.secret:
        entry["secret"] = True
    if previous is not MISSING and previous != value:
        entry["prev_value"] = previous
        entry["prev_source"] = (prior or {}).get("source", import_name)
    if layer == layers.ENVIRONMENT and param.bind == "derivation":
        if product is not MISSING:
            entry = layers.drift(entry, product_source, product)
        else:
            entry = layers.drift(entry, f"{import_name} (default)", default)
    trace[key] = entry


def _product_value(app, registry, param):
    """What the product decides for ``param``, and where, or MISSING."""
    if param.key in registry.product:
        raw, source = registry.product[param.key], PRODUCT_PYPROJECT
    else:
        chosen = app.extensions.get(layers.PRODUCT_VALUES) or {}
        if param.key not in chosen:
            return MISSING, ""
        raw = chosen[param.key]
        source = f"product ({os.getenv('SPLENT_APP', 'config.py')})"
    if param.secret and source == PRODUCT_PYPROJECT and raw not in ("", PLACEHOLDER):
        raise ParamError(
            "a secret in the product's pyproject.toml, which is committed: "
            "set it in the deployment's .env instead"
        )
    if raw == PLACEHOLDER:
        return MISSING, ""
    try:
        return param.convert(raw), source
    except ParamError as e:
        raise ParamError(f"{source}: {e}") from None


def _earlier_feature_value(param, import_name, prior):
    """The value another feature set for ``param`` before this one loaded."""
    if not prior or prior.get("source") in (None, import_name):
        return MISSING, ""
    source = str(prior["source"])
    if layers.layer_of(prior) in (layers.FRAMEWORK, layers.PRODUCT):
        return MISSING, ""
    if source == "operator environment" or " " in source:
        return MISSING, ""
    try:
        return param.convert(prior.get("value")), source
    except ParamError as e:
        # Code of another feature, which may predate the schema: its value
        # is passed over rather than stopping a product that ran before.
        logger.warning(
            "%s set %s to a value %s does not accept, which is ignored: %s",
            source,
            param.key,
            param.short,
            e,
        )
        return MISSING, ""


def _environment_value(param):
    raw = os.environ.get(param.key)
    if raw is None or not raw.strip() or raw.strip() == PLACEHOLDER:
        return MISSING
    try:
        return param.convert(raw)
    except ParamError as e:
        if param.bind == "runtime":
            logger.error(
                "%s of %s is ignored in the environment: %s", param.key, param.short, e
            )
            return MISSING
        raise ParamError(f"the environment: {e}") from None


def _carried(env, product, default) -> bool:
    """Whether an environment value only carries what product:env merged:
    the product's value, or the default."""
    if product is not MISSING:
        return env == product or env == default
    return env == default


# -- reading -----------------------------------------------------------------


def param(feature: str, key: str):
    """The value of parameter ``key`` that ``feature`` declares.

    ``feature`` is the short name (``media``) or the package name. The value
    is the one the boot resolved into app.config, typed. A ``runtime``
    parameter returns what an administrator stored instead, when there is
    something stored and it is valid, whether the settings panel stored it
    or an editor of the feature's own did (:func:`stored_keys`). In
    templates: ``{{ param('media', 'MEDIA_PUBLIC_GALLERY') }}``.

    A key the feature does not declare raises LookupError: a misspelt
    parameter must fail where it is read, not read as None.
    """
    from flask import current_app

    registry = current_app.extensions.get(PARAMS_KEY)
    if registry is None:
        raise LookupError(
            f"{feature} declares no parameter {key}: no feature of this app "
            "declares any"
        )
    declared = registry.lookup(feature, key)
    value = current_app.config.get(key)
    if declared.bind == "runtime":
        stored = _panel_value(declared)
        if stored is not MISSING:
            return stored
    return value


def stored_keys(param: Param) -> list[str]:
    """The SettingsService keys a runtime parameter's value may be stored
    under, the one asked first first.

    Two ways of storing reach SettingsService. The settings panel stores a
    field of a schema registered with register_settings under the
    feature's key for the field, ``<feature>_<field>``
    (settings_schema.setting_key). A feature with an editor of its own
    stores through SettingsService directly, under the parameter's key in
    small letters: the theme's Appearance editor keeps SITE_NAME as
    ``site_name``. A field derived from the parameter (settings_fields) is
    the key without the feature's prefix, so for a key that starts with its
    feature's name the two are one: MEDIA_PUBLIC_GALLERY is
    ``media_public_gallery`` either way.
    """
    from splent_framework.settings import settings_schema

    keys = []
    schema = settings_schema.get_schema(param.short)
    for field in schema["fields"] if schema else []:
        if settings_schema.env_key(param.short, field) == param.key:
            keys.append(settings_schema.setting_key(param.short, field["key"]))
    keys.append(param.key.lower())
    return list(dict.fromkeys(keys))


def _panel_value(param: Param):
    """What an administrator stored for a runtime parameter, or MISSING.

    The first of :func:`stored_keys` that holds something decides; a value
    the parameter refuses is logged and passed over, and the boot's value
    stands.
    """
    from splent_framework.settings import settings_schema

    for stored_key in stored_keys(param):
        stored = settings_schema.stored_setting(stored_key)
        if stored in (None, ""):
            continue
        try:
            return param.convert(stored)
        except ParamError as e:
            logger.warning(
                "The settings panel holds %s for %s of %s, which is ignored: %s",
                "a value" if param.secret else repr(stored),
                param.key,
                param.short,
                e,
            )
            return MISSING
    return MISSING


# -- the settings panel ------------------------------------------------------

# How each type is edited in the settings panel. Lists and maps have no
# field there, and a secret is never bound at runtime.
_PANEL_TYPES = {
    "bool": "bool",
    "int": "int",
    "enum": "select",
    "float": "text",
    "str": "text",
    "text": "text",
    "url": "text",
    "size": "text",
    "template": "text",
    "endpoint": "text",
}


def settings_fields(feature: str) -> list[dict]:
    """The settings panel fields of ``feature``'s runtime parameters, in the
    form register_settings takes them.

    Each field shadows its key (``env``), so the panel starts from the value
    the boot resolved. The field key is the parameter's key in small
    letters without the feature's prefix: MEDIA_PUBLIC_GALLERY is media's
    ``public_gallery``, as the settings it registered by hand named it.
    """
    registry = _current
    declared = registry.declared(feature) if registry else None
    if declared is None:
        return []
    prefix = f"{short_name(declared.feature)}_".upper()
    fields = []
    for param in declared.params.values():
        kind = _PANEL_TYPES.get(param.type)
        if param.bind != "runtime" or kind is None:
            continue
        default = None if param.default is MISSING else param.default
        field = {
            "key": param.key.removeprefix(prefix).lower(),
            "env": param.key,
            "type": kind,
            "default": "" if default is None else default,
            "label": param.label
            or param.key.removeprefix(prefix).replace("_", " ").capitalize(),
            "help": param.help,
        }
        if param.type == "enum":
            field["options"] = [(choice, choice) for choice in param.choices]
        fields.append(field)
    return fields
