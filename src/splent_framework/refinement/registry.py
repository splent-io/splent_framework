"""
RefinementRegistry — in-memory store for all declared refinement overrides.

Populated during startup validation (before feature loading).
Read during the integrate phase to apply overrides, and by the runtime
checks of refine_model, refine_service and replace_template_hook, which ask
it whether a call comes from a feature of the product and whether that
feature declared what it does.
"""

from __future__ import annotations

import sys
from collections.abc import Mapping
from dataclasses import dataclass

# Feature packages are named splent_feature_<name> (feature:create enforces
# it). Used to recognise a feature's module before a product has booted.
FEATURE_PREFIX = "splent_feature_"


@dataclass(frozen=True)
class RefinementEntry:
    """A single override or extension declared by a refining feature."""

    refiner: str  # e.g. "splent_feature_auth_2fa"
    base: str  # e.g. "splent_feature_auth"
    category: str  # "service", "template", "model", "route", "hook"
    target: str  # e.g. "AuthenticationService", "auth/login_form.html"
    replacement: str = ""  # e.g. "AuthenticationService2FA", "" for hooks
    action: str = "override"  # "override", "extend", "replace", "add"
    # Import name of the refiner package, e.g. "splent_io.splent_feature_auth_2fa".
    # Empty when the entry was built without one (older callers).
    refiner_import: str = ""
    # Import name of the base package, e.g. "splent_io.splent_feature_auth".
    # A declared refiner's models are looked up inside it. Empty when unknown.
    base_import: str = ""


@dataclass(frozen=True)
class RefinerRecord:
    """One refining feature, recorded even when it declares nothing else."""

    refiner: str
    base: str
    refiner_import: str = ""
    base_import: str = ""


class RefinementRegistry:
    """Module-level singleton (same pattern as template_hooks.py)."""

    def __init__(self) -> None:
        self._entries: list[RefinementEntry] = []
        # base_feature -> {category -> [entries]}
        self._index: dict[str, dict[str, list[RefinementEntry]]] = {}
        # refiner -> what it refines, in registration order
        self._refiners: dict[str, RefinerRecord] = {}
        # every feature of the booted product: package name -> import name
        self._features: dict[str, str] = {}
        self._uvl_names: dict[str, str] = {}
        self._ready = False
        self._loading = False

    # -- declarations ---------------------------------------------------

    def register(self, entry: RefinementEntry) -> None:
        self._entries.append(entry)
        self._index.setdefault(entry.base, {}).setdefault(entry.category, []).append(
            entry
        )
        if entry.refiner not in self._refiners:
            self.register_refiner(
                entry.refiner,
                entry.base,
                refiner_import=getattr(entry, "refiner_import", ""),
                base_import=getattr(entry, "base_import", ""),
            )

    def register_refiner(
        self,
        refiner: str,
        base: str,
        *,
        refiner_import: str = "",
        base_import: str = "",
    ) -> None:
        """Record that ``refiner`` refines ``base``."""
        self._refiners[refiner] = RefinerRecord(
            refiner, base, refiner_import, base_import
        )

    def get_overrides(self, base_feature: str, category: str) -> list[RefinementEntry]:
        return self._index.get(base_feature, {}).get(category, [])

    def get_all_for_base(self, base_feature: str) -> dict[str, list[RefinementEntry]]:
        return self._index.get(base_feature, {})

    def get_refiners(self) -> set[str]:
        """Return the set of feature names that act as refiners."""
        return {e.refiner for e in self._entries} | set(self._refiners)

    def get_bases(self) -> set[str]:
        """Return the set of feature names that are being refined."""
        return set(self._index.keys()) | {r.base for r in self._refiners.values()}

    def is_refiner(self, feature_name: str) -> bool:
        return feature_name in self.get_refiners()

    def refiner_records(self) -> list[RefinerRecord]:
        """Every refiner, in the order they were recorded (load order)."""
        return list(self._refiners.values())

    def refines_of(self, refiner: str) -> str | None:
        """The base ``refiner`` refines, or None when it refines nothing."""
        record = self._refiners.get(refiner)
        return record.base if record else None

    def all_entries(self) -> list[RefinementEntry]:
        return list(self._entries)

    def entries_of(
        self, refiner: str, category: str | None = None
    ) -> list[RefinementEntry]:
        return [
            e
            for e in self._entries
            if e.refiner == refiner and (category is None or e.category == category)
        ]

    def declared(
        self, refiner: str, category: str, target: str
    ) -> RefinementEntry | None:
        """The entry by which ``refiner`` declares ``target``, if any."""
        for entry in self._entries:
            if (
                entry.refiner == refiner
                and entry.category == category
                and entry.target == target
            ):
                return entry
        return None

    # -- the booted product ---------------------------------------------

    @property
    def ready(self) -> bool:
        """True once a product boot has recorded and validated its features."""
        return self._ready

    def mark_ready(self) -> None:
        self._ready = True

    @property
    def loading(self) -> bool:
        """True while a product boot imports and loads its features.

        The boot imports some features ahead of their turn for its conflict
        check, so a feature's code may run before the features it refines
        have loaded. Hook replacements asked for meanwhile wait until every
        feature has loaded (see ``template_hooks``).
        """
        return self._loading

    def begin_loading(self) -> None:
        self._loading = True

    def end_loading(self) -> None:
        self._loading = False

    @property
    def features(self) -> dict[str, str]:
        """Every feature of the product, as package name -> import name."""
        return dict(self._features)

    def set_features(self, features: Mapping[str, str]) -> None:
        self._features = dict(features)

    def is_product_feature(self, name: str) -> bool:
        return self._ready and name in self._features

    @property
    def uvl_names(self) -> dict[str, str]:
        """Package name -> UVL feature name, for conflict messages."""
        return dict(self._uvl_names)

    def set_uvl_names(self, names: Mapping[str, str]) -> None:
        self._uvl_names = dict(names)

    def feature_of_module(self, module: str | None) -> str | None:
        """The feature whose package holds ``module``, or None.

        Once a product has booted, only its features count. Before that (a
        test, a script, a console without a product) a module counts as a
        feature's when its package follows the splent_feature_ naming.
        """
        module = module or ""
        if self._ready:
            return self._product_feature_of(module)
        owner = module_owner(module)
        return owner if owner.startswith(FEATURE_PREFIX) else None

    def _product_feature_of(self, module: str) -> str | None:
        if not module:
            return None
        for name, import_name in self._features.items():
            if import_name and (
                module == import_name or module.startswith(import_name + ".")
            ):
                return name
        return None

    def feature_of_caller(self) -> str | None:
        """The feature whose code made the current call into the framework.

        See :func:`calling_module`.
        """
        return self.feature_of_module(calling_module())

    def clear(self) -> None:
        self._entries.clear()
        self._index.clear()
        self._refiners.clear()
        self._features.clear()
        self._uvl_names.clear()
        self._ready = False
        self._loading = False


def module_owner(module: str | None) -> str:
    """The feature package a module belongs to, or else its top package.

    ``<org>.splent_feature_<name>.<...>`` belongs to component [1], and so
    does a module of any feature the booted product lists, whatever its
    name. Any other module (a product package such as ``innosoft_app.hooks``,
    a script, ``functools``) belongs to its top-level package.
    """
    module = module or ""
    parts = module.split(".")
    if len(parts) > 1 and parts[1].startswith(FEATURE_PREFIX):
        return parts[1]
    if _registry.ready:
        feature = _registry._product_feature_of(module)
        if feature:
            return feature
    return parts[0]


# Modules whose frames are skipped when looking for the caller: the
# framework itself, which calls the hook and refinement APIs on behalf of the
# feature that called it.
_FRAMEWORK = "splent_framework"


def calling_module() -> str:
    """The module whose code called into the framework.

    Walks up the stack past every frame of the framework itself, and returns the ``__name__`` of the first
    other frame ("" when there is none). That is the module that called
    ``register_template_hook``, ``replace_template_hook``, ``refine_model``
    or ``refine_service``, which is who the call belongs to, whatever the
    callable or class it passes (a ``functools.partial``, a wrapper from
    another module, a mixin re-exported from a shared module).
    """
    frame = sys._getframe(1)
    while frame is not None:
        name = frame.f_globals.get("__name__") or ""
        if name != _FRAMEWORK and not name.startswith(_FRAMEWORK + "."):
            return name
        frame = frame.f_back
    return ""


# Module-level singleton
_registry = RefinementRegistry()


def get_registry() -> RefinementRegistry:
    return _registry


def clear_registry() -> None:
    _registry.clear()
