"""Which layer a configuration value comes from, and which layer wins.

A key can be set by four layers. Weakest first:

``framework``
    The framework's config classes (``default_config.py``).
``feature``
    A feature's ``inject_config``, with the default the feature chose.
``product``
    The product's ``config.py``: the keys its own classes set, not the ones
    they inherit from the framework.
``environment``
    A variable of the same name in the process environment, which is where
    a feature's and the product's ``[tool.splent.config]`` and the
    deployment's ``.env`` land, and the operator settings the factory
    applies last.

A stronger layer wins whatever the order the code runs in, and within one
layer the later writer wins. Features load after the product's config, so
before this a feature's default silently replaced a value the product had
chosen in its ``config.py``. Every key is traced in
``app.extensions["splent_config_trace"]`` with its ``layer``, and a value
a stronger layer kept carries the one it overruled.

The environment winning over the product is accepted but marked as drift
(01 §5.2 P3): the entry carries ``"drift": True`` and, in
``overruled_source`` and ``overruled_value``, what the product had chosen.
Before, the trace of such a key said only that the environment set it, and
the product's value was nowhere.

A feature value counts as the environment when a variable named like the
key is set and not blank, since that is what ``inject_config`` reads. In
development ``product:env --merge`` writes every feature's declared default
into the product's ``.env``, so there the environment wins over the
product's ``config.py`` for any key a feature declares. A product decides a
feature's key in its own ``[tool.splent.config]``, which that merge puts
above the feature's; ``config.py`` is for the keys no feature reads from the
environment.

A key a feature declares in ``[tool.splent.config_schema]`` is resolved by
the framework instead (splent_framework.params.runtime), with the same
layers and one more fact: it knows the default, so an environment value
that only carries the merged default no longer beats the product's
``config.py``, and drift is marked only for a ``bind = "derivation"`` key.
"""

import os

FRAMEWORK = "framework"
FEATURE = "feature"
PRODUCT = "product"
ENVIRONMENT = "environment"

RANK = {FRAMEWORK: 0, FEATURE: 1, PRODUCT: 2, ENVIRONMENT: 3}

FRAMEWORK_CONFIG_MODULE = "splent_framework.configuration.default_config"
#: Where ConfigManager keeps the values the product's config.py chose.
PRODUCT_VALUES = "splent_product_config"

#: What :func:`product_value` answers for a key no class of the product sets.
MISSING = object()
_MISSING = MISSING


def from_environment(key: str) -> bool:
    """Whether the environment holds a value for ``key``. Blank is unset."""
    return bool((os.environ.get(key) or "").strip())


def layer_of(entry: dict | None) -> str | None:
    """The layer of a trace entry, or None for a key nobody traced.

    Entries written before the trace had layers, or by code that does not
    set one, are read from their source.
    """
    if not entry:
        return None
    if entry.get("layer") in RANK:
        return entry["layer"]
    source = str(entry.get("source", ""))
    if source == "framework default":
        return FRAMEWORK
    if source.startswith("product"):
        return PRODUCT
    if source == "operator environment":
        return ENVIRONMENT
    return FEATURE


def rank(layer: str | None) -> int:
    """How strong a layer is. An untraced key is a Flask default, the weakest."""
    return RANK.get(layer, -1)


def product_declared_keys(config_class: type, instance) -> set[str]:
    """The keys a product's config class sets itself.

    Class attributes count when a class of the product defines them. The
    attributes set in ``__init__`` count only when a class of the product
    has an ``__init__`` and the value differs from the framework's own,
    because the framework's ``__init__`` fills in TIMEZONE, the locales and
    the database URI for every product.
    """
    keys: set[str] = set()
    framework_base = None
    own_init = False
    for klass in config_class.__mro__:
        if klass is object:
            continue
        if klass.__module__ == FRAMEWORK_CONFIG_MODULE:
            framework_base = framework_base or klass
            continue
        keys.update(key for key in vars(klass) if key.isupper())
        own_init = own_init or "__init__" in vars(klass)

    if not own_init:
        return keys
    reference = {}
    if framework_base is not None:
        try:
            reference = vars(framework_base())
        except Exception:
            # The framework's class cannot be built here although the
            # product's was, so the product's __init__ does not call it and
            # every attribute it sets is its own.
            reference = {}
    for key, value in vars(instance).items():
        if key.isupper() and reference.get(key, _MISSING) != value:
            keys.add(key)
    return keys


def product_value(config_class: type, key: str):
    """The value a class of the product gives ``key``, or :data:`MISSING`.

    The class attribute, which a variable of the same name hides once the
    framework's ``__init__`` has read it.
    """
    for klass in config_class.__mro__:
        if klass is object or klass.__module__ == FRAMEWORK_CONFIG_MODULE:
            continue
        if key in vars(klass):
            return vars(klass)[key]
    return MISSING


def drift(entry: dict, source: str, value) -> dict:
    """``entry``, a value from the environment, marked as drift from the
    ``value`` that ``source`` (the product) had chosen."""
    return {
        **entry,
        "drift": True,
        "overruled_source": source,
        "overruled_value": value,
    }


def carry_drift(entry: dict, previous: dict | None) -> dict:
    """``entry``, a value from the environment that replaces ``previous``,
    marked as drift if ``previous`` was the product's or already was."""
    if not previous:
        return entry
    if previous.get("drift"):
        return drift(entry, previous["overruled_source"], previous["overruled_value"])
    if layer_of(previous) == PRODUCT and previous.get("value") != entry["value"]:
        return drift(entry, previous.get("source"), previous.get("value"))
    return entry
