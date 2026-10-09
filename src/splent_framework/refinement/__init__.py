"""
SPLENT Refinement API.

High-level helpers for refinement features. Use these in your
``init_feature(app)`` instead of calling the lower-level internals directly.

Usage::

    from splent_framework.refinement import refine_model, refine_service

    from .models import NotesTagsMixin
    from .services import NotesServiceWithTags

    def init_feature(app):
        refine_model("Notes", NotesTagsMixin)
        refine_service(app, "NotesService", NotesServiceWithTags)

Both calls must match what the feature declares in its pyproject.toml
(``[tool.splent.refinement]``), and the boot checks the declarations of every
refiner against each other before anything is applied (see
:mod:`splent_framework.refinement.conflicts`).
"""

from splent_framework.refinement.model_extender import apply_model_mixin
from splent_framework.refinement.registry import (
    calling_module,
    get_registry,
    module_owner,
)
from splent_framework.services.service_locator import (
    get_service_class,
    register_service,
)

# app.extensions key: service name -> the feature that refined it.
_SERVICE_REFINERS = "splent_service_refiners"


def refine_model(model_name: str, mixin_cls: type) -> bool:
    """Extend an existing model with a mixin.

    Injects columns, relationships and methods from ``mixin_cls`` into the
    model registered under ``model_name`` in SQLAlchemy's mapper registry
    (see :func:`apply_model_mixin` for the attribute kinds supported, the
    collisions that stop the start and how the model is found).

    Parameters
    ----------
    model_name : str
        Name of the base model class (e.g. ``"Notes"``).
    mixin_cls : type
        Mixin class containing columns, relationships and/or methods.

    Returns
    -------
    bool
        True if the mixin was applied successfully.
    """
    return apply_model_mixin(model_name, mixin_cls)


def refine_service(app, service_name: str, replacement_cls: type) -> None:
    """Override a registered service with a replacement class.

    Automatically resolves the base service, sets ``replacement_cls``
    to inherit from it, and registers the replacement under the same name.

    Rules:

    - A plain class (no ``__init__``) is merged with the base service, so
      its methods win and ``super()`` reaches the base service.
    - A class that already subclasses the base service is registered as is.
    - A class that defines its own ``__init__`` without subclassing the base
      service is rejected at startup with ``FeatureError``: merged with the
      base, its ``super().__init__(...)`` would reach the base service's
      ``__init__`` with the wrong arguments on the first request.
    - One feature only may refine a service. Once a product has booted, the
      feature (the one whose code calls refine_service, or else the package
      of ``replacement_cls``) must declare the service
      in ``[tool.splent.refinement.overrides] services``; two declarations
      of one service stop the start before any feature loads. A second
      feature refining a service another one refined is a ``FeatureError``
      as well, declared or not. A class from outside any feature package (a
      test, a script) is not checked.

    Parameters
    ----------
    app : Flask
        The Flask application instance.
    service_name : str
        Name of the service to override (e.g. ``"NotesService"``).
    replacement_cls : type
        Replacement class. Will inherit from the base service at runtime.

    Raises
    ------
    FeatureError
        When ``replacement_cls`` defines ``__init__`` and does not derive
        from the base service, when its feature did not declare the
        override, or when another feature already refined the service.
    """
    feature = _check_declared(service_name, replacement_cls)
    owners = _service_refiners(app)
    if feature:
        _check_one_refiner(app, service_name, feature, owners)

    _replace(app, service_name, replacement_cls)

    if feature:
        owners.setdefault(service_name, feature)


def _replace(app, service_name: str, replacement_cls: type) -> None:
    base_cls = get_service_class(app, service_name)

    if issubclass(replacement_cls, base_cls):
        register_service(app, service_name, replacement_cls)
        return

    # A subclass of the service as it was before any refine_service merge,
    # with its own __init__, is accepted when it comes first (registered
    # unchanged above). It is accepted after a merge as well, by merging it
    # on top of that class: its __init__ was written for the original
    # service, which the merged class still ends in.
    original = _original_service(base_cls)
    if original is not base_cls and issubclass(replacement_cls, original):
        _register_merged(app, service_name, replacement_cls, base_cls)
        return

    own_init = [
        klass.__name__
        for klass in replacement_cls.__mro__
        if klass is not object
        and klass not in base_cls.__mro__
        and "__init__" in vars(klass)
    ]
    if own_init:
        from splent_framework.managers.feature_loader import FeatureError

        raise FeatureError(
            f"refine_service('{service_name}'): {replacement_cls.__name__} "
            f"defines __init__ (in {', '.join(own_init)}) but does not derive "
            f"from {base_cls.__name__}. refine_service does not support "
            "__init__ in a class that does not subclass the base service, "
            f"because merged with {base_cls.__name__} its super().__init__() "
            f"would reach {base_cls.__name__}.__init__. Either remove "
            "__init__ and let refine_service merge the class with "
            f"{base_cls.__name__}, or subclass {base_cls.__name__} directly. "
            "See the service locator documentation."
        )

    _register_merged(app, service_name, replacement_cls, base_cls)


def _check_declared(service_name: str, replacement_cls: type) -> str | None:
    """The feature refining the service, after checking its declaration.

    The feature is the one whose code calls refine_service, whatever module
    the class comes from; a call from outside any feature counts as the
    class's feature. None when neither is a feature.
    """
    registry = get_registry()
    feature = registry.feature_of_module(
        calling_module()
    ) or registry.feature_of_module(replacement_cls.__module__)
    if feature is None or not registry.ready:
        return feature
    if registry.declared(feature, "service", service_name) is not None:
        return feature

    from splent_framework.managers.feature_loader import FeatureError

    base = registry.refines_of(feature)
    if base:
        raise FeatureError(
            f"{feature} refines the service {service_name} without declaring "
            f'it. Add {{ target = "{service_name}" }} to '
            "[tool.splent.refinement.overrides] services in its pyproject.toml, "
            f"so the boot checks it against the other refiners of {base}."
        )
    raise FeatureError(
        f"{feature} refines the service {service_name}, but it declares no "
        "refinement. Declare one in [tool.splent.refinement] of its "
        f"pyproject.toml, with refines naming the feature that provides "
        f'{service_name} and {{ target = "{service_name}" }} in '
        "[tool.splent.refinement.overrides] services, or register a service "
        "of its own instead."
    )


def _check_one_refiner(app, service_name: str, feature: str, owners: dict) -> None:
    first = owners.get(service_name)
    if first is None or first == feature:
        return
    from splent_framework.managers.feature_loader import FeatureError
    from splent_framework.refinement import conflicts

    registry = get_registry()
    fallback = module_owner(
        _original_service(get_service_class(app, service_name)).__module__
    )
    conflict = conflicts.duplicate_override(
        conflicts.SERVICES,
        service_name,
        first,
        feature,
        registry.refines_of(first) or fallback,
        registry.refines_of(feature) or fallback,
        uvl_names=registry.uvl_names,
    )
    raise FeatureError(conflict.message)


def _service_refiners(app) -> dict:
    extensions = getattr(app, "extensions", None)
    if not isinstance(extensions, dict):
        return {}
    return extensions.setdefault(_SERVICE_REFINERS, {})


# Set on each class refine_service builds: the class it was merged on top of.
_MERGED_ON = "__splent_refines__"


def _original_service(cls: type) -> type:
    """The service class before any refine_service merge built on it."""
    while _MERGED_ON in vars(cls):
        cls = vars(cls)[_MERGED_ON]
    return cls


def _register_merged(
    app, service_name: str, replacement_cls: type, base_cls: type
) -> None:
    # Build a class that inherits from the replacement first (so its
    # methods win) and then from the base (so super() chains correctly).
    # This preserves Python 3 implicit super() because the original
    # replacement_cls stays in the MRO.
    merged = type(
        replacement_cls.__name__,
        (replacement_cls, base_cls),
        {_MERGED_ON: base_cls},
    )
    register_service(app, service_name, merged)
