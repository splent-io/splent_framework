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
"""

from splent_framework.refinement.model_extender import apply_model_mixin
from splent_framework.services.service_locator import (
    get_service_class,
    register_service,
)


def refine_model(model_name: str, mixin_cls: type) -> bool:
    """Extend an existing model with a mixin.

    Injects columns, relationships and methods from ``mixin_cls`` into the
    model registered under ``model_name`` in SQLAlchemy's mapper registry
    (see :func:`apply_model_mixin` for the attribute kinds supported).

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
      If another refiner has merged the service first, the class is merged
      on top of that refinement instead, so the result does not depend on
      which refiner loads first.
    - A class that defines its own ``__init__`` without subclassing the base
      service is rejected at startup with ``FeatureError``: merged with the
      base, its ``super().__init__(...)`` would reach the base service's
      ``__init__`` with the wrong arguments on the first request.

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
        from the base service.
    """
    base_cls = get_service_class(app, service_name)

    if issubclass(replacement_cls, base_cls):
        register_service(app, service_name, replacement_cls)
        return

    # A subclass of the service as it was before any refine_service merge,
    # with its own __init__, is accepted when it comes first (registered
    # unchanged above). It is accepted after another refiner's merge as
    # well, by merging it on top of that class: its __init__ was written for
    # the original service, which the merged class still ends in.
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
