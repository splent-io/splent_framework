"""
Feature loading infrastructure for SPLENT.

Each class has a single responsibility (SRP). FeatureLoader composes them via
constructor injection (DIP), so each collaborator can be swapped or mocked.

Classes:
    FeatureError            — domain exception
    FeatureRef              — immutable value object for a feature reference
    FeatureEntryParser      — parses "org/name@version" strings → FeatureRef
    FeatureLinkResolver     — locates the feature directory on the filesystem
    FeatureStructureValidator — validates the internal layout of a feature dir
    FeatureImporter         — handles all importlib operations
    FeatureIntegrator       — runs Flask integration hooks (config, init, blueprints)
    FeatureLoader           — orchestrates the full pipeline for one feature
"""

import glob
import importlib
import logging
import os
import sys
import types
from dataclasses import dataclass, replace

from flask import Blueprint

from splent_framework.configuration import layers
from splent_framework.utils.feature_package import (
    installed_namespace,
    source_namespace,
)
from splent_framework.utils.pyproject_reader import strip_source

logger = logging.getLogger(__name__)

# Conventional submodules attempted on every feature package
FEATURE_SUBMODULES = ("routes", "models", "hooks", "signals")


# ---------------------------------------------------------------------------
# Domain exception
# ---------------------------------------------------------------------------


class FeatureError(RuntimeError):
    """Raised when any stage of feature loading fails."""


# ---------------------------------------------------------------------------
# Value object
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FeatureRef:
    """Immutable reference to a feature package."""

    org: str  # original org slug        (e.g. "splent-io")
    org_safe: str  # the org as a folder name (e.g. "splent_io")
    name: str  # feature package name      (e.g. "splent_feature_auth")
    version: str | None  # declared version       (e.g. "v1.0.0"), or None if absent
    # The package the code is in, when it is not the org's: a fork keeps the
    # original's (utils/feature_package.py). Set by located().
    package: str | None = None

    @property
    def namespace(self) -> str:
        """The package that holds the feature's code."""
        return self.package or self.org_safe

    def import_name(self) -> str:
        """Fully qualified Python import name, e.g. 'splent_io.splent_feature_auth'."""
        return f"{self.namespace}.{self.name}"

    def located(self, feature_dir: str | None) -> "FeatureRef":
        """This reference with the namespace its code has, read from
        ``feature_dir`` or, without one, from what is installed.

        Unchanged when the code is not found or already is in the org's.
        """
        found = (
            source_namespace(feature_dir, self.name, self.org_safe)
            if feature_dir
            else None
        ) or installed_namespace(self.name, self.org_safe)
        return replace(self, package=None if found == self.org_safe else found)


# ---------------------------------------------------------------------------
# SRP: parse raw entry strings
# ---------------------------------------------------------------------------


class FeatureEntryParser:
    """Parse raw feature entry strings into FeatureRef instances.

    Accepted formats::

        org/name@vX.Y.Z  |  name@vX.Y.Z  |  org/name  |  name

    Each may name the git host first (``github.com/org/name@vX.Y.Z``); the
    host only tells the CLI where to fetch from and is dropped here.
    """

    DEFAULT_ORG = "splent-io"

    def parse(self, entry: str) -> FeatureRef:
        """Return a FeatureRef for the given entry string.

        Raises FeatureError if the entry has an empty name.
        """
        local = strip_source(entry)
        if "/" in local:
            org, rest = local.split("/", 1)
        else:
            org, rest = self.DEFAULT_ORG, local

        name, sep, version = rest.partition("@")
        version = version if sep else None
        if not name:
            raise FeatureError(f"Invalid feature entry (empty name): {entry!r}")

        return FeatureRef(
            org=org,
            # Same rule as the CLI's normalize_namespace: feature:create writes
            # src/<org with '-' and '.' as '_'>/, so look for the same folder.
            org_safe=org.replace("-", "_").replace(".", "_"),
            name=name,
            version=version,
        )


# ---------------------------------------------------------------------------
# SRP: locate the feature directory on the filesystem
# ---------------------------------------------------------------------------

# Set by ``splent feature:test`` for the feature whose suite it runs:
# ``name=directory[,name=directory]``, the directory being the feature's root
# (the one holding src/). The tests come from that copy, usually the editable
# working copy, so the app under test has to import the same copy even when
# the product pins another version of the feature.
FEATURE_SOURCES_ENV = "SPLENT_FEATURE_SOURCES"


def feature_source_overrides() -> dict[str, str]:
    """The feature copies SPLENT_FEATURE_SOURCES names, by feature name."""
    overrides = {}
    for item in os.getenv(FEATURE_SOURCES_ENV, "").split(","):
        name, sep, path = item.partition("=")
        if sep and name.strip() and path.strip():
            overrides[name.strip()] = path.strip()
    return overrides


class FeatureLinkResolver:
    """Locate the symlink (or plain directory) for a feature on the filesystem.

    Falls back to the first installed version when the exact version is absent.

    Boot resolves each feature several times (NamespaceManager, the contract
    read, the loader). Resolvers built with :meth:`for_app` share one record
    per app, so a fallback to another version is warned about once per
    feature per app and logged at DEBUG on the later passes.
    """

    # app.extensions key holding the features already warned about.
    _REPORTED_KEY = "splent_version_fallbacks"

    def __init__(self, reported: set | None = None) -> None:
        self._reported = reported

    @classmethod
    def for_app(cls, app) -> "FeatureLinkResolver":
        """A resolver that shares its fallback warnings with the app's others."""
        extensions = getattr(app, "extensions", None)
        if not isinstance(extensions, dict):
            return cls()
        return cls(reported=extensions.setdefault(cls._REPORTED_KEY, set()))

    def resolve(self, features_dir: str, ref: FeatureRef) -> str:
        """Return the resolved path to the feature directory.

        Uses os.path.abspath instead of os.path.realpath so that relative
        symlinks resolve within the current filesystem (e.g. inside a Docker
        container) rather than expanding to the host absolute path.

        Raises FeatureError if no matching path exists.

        A copy named in SPLENT_FEATURE_SOURCES wins over the product's link.
        """
        override = feature_source_overrides().get(ref.name)
        if override:
            if not os.path.isdir(override):
                raise FeatureError(
                    f"{FEATURE_SOURCES_ENV} names {override} for {ref.name}, "
                    "which is not a directory"
                )
            return os.path.abspath(override)
        link_path = self._expected_path(features_dir, ref)
        if not os.path.exists(link_path):
            link_path = self._fallback_path(features_dir, ref, link_path)
        return os.path.abspath(link_path)

    # ------------------------------------------------------------------

    def locate(self, features_dir: str, ref: FeatureRef) -> FeatureRef:
        """``ref`` with the namespace its code has (:meth:`FeatureRef.located`),
        in the product's copy or, without one, as installed."""
        try:
            feature_dir = self.resolve(features_dir, ref)
        except FeatureError:
            feature_dir = None
        return ref.located(feature_dir)

    def _expected_path(self, features_dir: str, ref: FeatureRef) -> str:
        if ref.version:
            return os.path.join(features_dir, ref.org_safe, f"{ref.name}@{ref.version}")
        return os.path.join(features_dir, ref.org_safe, ref.name)

    def _fallback_path(self, features_dir: str, ref: FeatureRef, expected: str) -> str:
        candidates = sorted(
            glob.glob(os.path.join(features_dir, ref.org_safe, f"{ref.name}@*"))
        )
        if candidates:
            chosen = candidates[0]
            # In a built image the feature links point at a cache that never
            # ships, so the entry glob finds is the very version the pin asked
            # for, just unresolvable as a path. That is layout, not drift.
            # Only a genuinely different version deserves the operator's
            # attention.
            log = (
                logger.debug
                if os.path.basename(chosen) == os.path.basename(expected)
                or not self._first_report(ref, chosen)
                else logger.warning
            )
            log(
                "Using available version for %s: %s",
                ref.name,
                os.path.basename(chosen),
            )
            return chosen
        raise FeatureError(f"Feature link not found: {expected}")

    def _first_report(self, ref: FeatureRef, chosen: str) -> bool:
        """True the first time this fallback is seen by the shared record."""
        if self._reported is None:
            return True
        key = (ref.org_safe, ref.name, os.path.basename(chosen))
        if key in self._reported:
            return False
        self._reported.add(key)
        return True


# ---------------------------------------------------------------------------
# SRP: validate internal directory structure
# ---------------------------------------------------------------------------


class FeatureStructureValidator:
    """Validate that a resolved feature directory has the expected layout.

    Expected::

        <feature_dir>/
        └── src/
            └── <namespace>/
                └── <name>/

    The namespace is the org's, or the original's in a fork.
    """

    def validate(self, feature_dir: str, ref: FeatureRef) -> tuple[str, str, str]:
        """Return (src_root, org_ns_dir, pkg_dir).

        Raises FeatureError if any expected directory is missing.
        """
        src_root = os.path.join(feature_dir, "src")
        namespace = source_namespace(feature_dir, ref.name, ref.org_safe)
        org_ns_dir = os.path.join(src_root, namespace or ref.org_safe)
        pkg_dir = os.path.join(org_ns_dir, ref.name)

        if not os.path.isdir(src_root):
            raise FeatureError(f"Missing src/ in feature: {feature_dir}")
        if not os.path.isdir(org_ns_dir):
            raise FeatureError(f"Missing namespace folder: {org_ns_dir}")
        if not os.path.isdir(pkg_dir):
            raise FeatureError(f"Feature package not found: {pkg_dir}")

        return src_root, org_ns_dir, pkg_dir


# ---------------------------------------------------------------------------
# SRP: importlib operations
# ---------------------------------------------------------------------------


class FeatureImporter:
    """Handle all importlib operations for a feature package."""

    def add_to_syspath(self, src_root: str, org_dir: str | None = None) -> None:
        """Insert src_root into sys.path so 'import namespace.feature_name' works.

        It and its org folder ORG_DIR are listed once (utils.listed_once).
        """
        from splent_framework.utils.listed_once import list_once

        list_once(src_root)
        if org_dir:
            list_once(org_dir)
        if src_root not in sys.path:
            sys.path.insert(0, src_root)
            logger.debug("Source path added: %s", src_root)

    def import_package(self, import_name: str) -> types.ModuleType:
        """Import and return the feature root package.

        Raises FeatureError on any import failure.
        """
        try:
            return importlib.import_module(import_name)
        except Exception as e:
            raise FeatureError(f"Cannot import {import_name}: {e}") from e

    def import_submodules(self, import_name: str) -> None:
        """Import conventional submodules (routes, models, hooks).

        Silently ignores missing modules; re-raises any other import error.
        """
        for sub in FEATURE_SUBMODULES:
            self._try_import(import_name, sub)

    # ------------------------------------------------------------------

    def _try_import(self, base: str, sub: str) -> None:
        """Import one conventional submodule, if the feature has it.

        ModuleNotFoundError means two different things here and only one of
        them is harmless. "This feature has no routes.py" is normal and is
        why the error is caught at all. "routes.py is right there and imports
        a package nobody installed" is a broken feature, and treating it as
        the first left the feature silently serving nothing: the blueprint
        registered, its asset route worked, and every page it should have
        answered was a 404 with not one line in the log. That cost an
        afternoon twice.

        The two are told apart by which module went missing. Python records
        it on the exception, so the only case ignored is the one where the
        submodule itself is what could not be found.
        """
        name = f"{base}.{sub}"
        try:
            importlib.import_module(name)
        except ModuleNotFoundError as e:
            if e.name == name:
                return
            raise FeatureError(
                f"Cannot import {name}: it needs {e.name}, which is not "
                f"installed. Declare it in the feature's dependencies and "
                f"reinstall the feature."
            ) from e
        except Exception as e:
            raise FeatureError(f"Cannot import {name}: {e}") from e


# ---------------------------------------------------------------------------
# SRP: Flask integration hooks
# ---------------------------------------------------------------------------


class FeatureIntegrator:
    """Run Flask integration hooks for a loaded feature module.

    Responsibilities (in order):
      1. Inject feature configuration via ``<feature>.config.inject_config(app)``,
         then resolve the parameters it declares in [tool.splent.config_schema]
         (splent_framework.params.runtime)
      2. Apply the model mixins this feature declares as a refiner
      3. Call ``<feature>.init_feature(app)`` if present
      4. Log service overrides from the RefinementRegistry
      5. Import refiners' route extensions, then register the feature's own
         Flask Blueprints
      6. Collect context vars, translations and CLI commands
    """

    def __init__(self, app, strict: bool = True, registry=None) -> None:
        self._app = app
        self._strict = strict
        self._registry = registry

    @property
    def strict(self) -> bool:
        return self._strict

    def integrate(self, module, import_name: str) -> None:
        """Run all integration steps for the given feature module."""
        earlier = dict(self._app.extensions.get("splent_config_trace", {}))
        self._inject_config(import_name)
        self._resolve_params(import_name, earlier)
        self._apply_model_extensions(import_name)
        self._call_init(module, import_name)
        self._apply_service_overrides(import_name)
        self._register_blueprints(module, import_name)
        self._register_context_vars(module, import_name)
        self._register_translations(module, import_name)
        self._register_commands(import_name)

    # ------------------------------------------------------------------

    def _apply_model_extensions(self, import_name: str) -> None:
        """Apply the model mixins this feature declares as a refiner.

        Runs when the REFINER integrates, before its init_feature, and takes
        each mixin from the refiner's own ``models`` module, which
        import_submodules has just imported from the copy the product
        pinned. Applying them while the base integrated imported the refiner
        early, before its pinned src was on sys.path, so another copy could
        run in its place, and it guessed the refiner's org.
        """
        if not self._registry:
            return

        feature_name = import_name.rsplit(".", 1)[-1]
        entries = [
            entry
            for entry in self._registry.all_entries()
            if entry.refiner == feature_name and entry.category == "model"
        ]
        if not entries:
            return

        # Looked up on the module so tests can replace it.
        from splent_framework.refinement import model_extender

        mixin_module_name = f"{import_name}.models"
        for entry in entries:
            try:
                mod = importlib.import_module(mixin_module_name)
                mixin_cls = getattr(mod, entry.replacement)
            except (ImportError, AttributeError) as e:
                message = (
                    f"Cannot apply model mixin {entry.replacement} from "
                    f"{mixin_module_name} to {entry.target}: {e}"
                )
                if self._strict:
                    raise FeatureError(message) from e
                logger.warning(message)
                continue
            # The refiner is named, not guessed from mixin_cls.__module__: a
            # mixin taken from a shared module still belongs to the refiner
            # that declared the extension, and its migrations own the columns.
            if not model_extender.apply_model_mixin(
                entry.target, mixin_cls, refiner=feature_name
            ):
                logger.warning(
                    "Model mixin %s declared by %s added nothing to %s. The "
                    "model is not mapped or the mixin has nothing to apply, "
                    "so the refinement's columns are missing.",
                    entry.replacement,
                    feature_name,
                    entry.target,
                )

    def _import_route_extensions(self, import_name: str) -> list:
        """Import the route modules refiners declared for this BASE feature.

        Flask refuses new routes on a blueprint that is already registered,
        and the base registers its blueprints before any refiner integrates.
        So each refiner's routes module is imported here, right before the
        base registers, and adds its routes to the base blueprint. The module
        should import only the base blueprint at that point.

        Returns the route entries imported, for the checks that follow the
        registration.
        """
        if not self._registry:
            return []

        feature_name = import_name.rsplit(".", 1)[-1]
        base_org = import_name.rsplit(".", 1)[0]
        entries = list(self._registry.get_overrides(feature_name, "route"))
        for entry in entries:
            refiner_import = (
                getattr(entry, "refiner_import", "") or f"{base_org}.{entry.refiner}"
            )
            module_name = f"{refiner_import}.{entry.replacement}"
            try:
                importlib.import_module(module_name)
            except Exception as e:
                raise FeatureError(
                    f"Cannot import route extension {module_name} declared by "
                    f"{entry.refiner} for {feature_name}: {e}"
                ) from e
            logger.info(
                "Route extension: %s adds routes to %s (blueprint %s)",
                module_name,
                feature_name,
                entry.target,
            )
        return entries

    def _apply_service_overrides(self, import_name: str) -> None:
        """Log service overrides applied by this feature (if it's a refiner).

        The actual override happens in the refiner's init_feature(), which
        calls refine_service() (checked against the declaration). The load
        order guarantees the refiner runs after the base, since every refiner
        gets an edge to the feature it refines.
        """
        if not self._registry:
            return

        feature_name = import_name.rsplit(".", 1)[-1]
        if not self._registry.is_refiner(feature_name):
            return

        for entry in self._registry.all_entries():
            if entry.refiner == feature_name and entry.category == "service":
                logger.info(
                    "Service override: %s.%s → %s (by %s)",
                    entry.base,
                    entry.target,
                    entry.replacement,
                    entry.refiner,
                )

    def _inject_config(self, import_name: str) -> None:
        config_name = f"{import_name}.config"
        try:
            config_mod = importlib.import_module(config_name)
        except ModuleNotFoundError as e:
            # Only a feature without config.py is "not found". A config.py
            # that imports a package nobody installed is a broken feature,
            # in either mode (same rule as FeatureImporter._try_import).
            if e.name != config_name:
                raise FeatureError(
                    f"Cannot import {config_name}: it needs {e.name}, which is "
                    f"not installed. Declare it in the feature's dependencies "
                    f"and reinstall the feature."
                ) from e
            if self._strict:
                raise FeatureError(f"{config_name} not found")
            return
        except Exception as e:
            raise FeatureError(f"Error importing {import_name}.config: {e}") from e

        if hasattr(config_mod, "inject_config"):
            snapshot = dict(self._app.config)
            try:
                config_mod.inject_config(self._app)
            except Exception as e:
                raise FeatureError(
                    f"Error in {import_name}.config.inject_config: {e}"
                ) from e
            self._trace_config_changes(snapshot, import_name)
        elif self._strict:
            raise FeatureError(f"{import_name}.config lacks inject_config(app)")

    def _resolve_params(self, import_name: str, earlier: dict) -> None:
        """Put the typed value of every parameter the feature declares in
        app.config, replacing what its inject_config wrote for those keys.

        A feature without [tool.splent.config_schema] is left as its
        inject_config configured it. A value a parameter refuses is a
        FeatureError in both modes: the feature would run on a value nobody
        chose.
        """
        from splent_framework.params import runtime
        from splent_framework.params.schema import ParamError

        try:
            runtime.resolve_feature(self._app, import_name, earlier)
        except ParamError as e:
            raise FeatureError(str(e)) from e

    def _trace_config_changes(self, snapshot: dict, source: str) -> None:
        """Record which config keys *source* added or changed, and undo a
        change that a stronger layer had already decided.

        A feature's value is its default, or the environment when a
        variable named like the key is set (configuration/layers.py). It
        does not replace what the product's config.py chose unless it came
        from the environment: default < product < environment.
        """
        trace = self._app.extensions.setdefault("splent_config_trace", {})
        for key, value in list(self._app.config.items()):
            if not key.isupper():
                continue
            if key in snapshot and snapshot[key] == value:
                continue
            env = layers.from_environment(key)
            layer = layers.ENVIRONMENT if env else layers.FEATURE
            prev = trace.get(key)
            prev_layer = layers.layer_of(prev)
            if key not in snapshot:
                trace[key] = {
                    "value": value,
                    "source": source,
                    "layer": layer,
                    "action": "added",
                }
            elif layers.rank(layer) < layers.rank(prev_layer):
                # The product chose this key and the feature only brought its
                # default: the product's value stays.
                self._app.config[key] = snapshot[key]
                trace[key] = {
                    **prev,
                    "action": "kept",
                    "overruled_source": source,
                    "overruled_value": value,
                }
            elif prev_layer in (None, layers.FRAMEWORK):
                # Nobody chose the key before, so the old value is a default
                # from Flask or the framework (Flask ships SESSION_COOKIE_NAME
                # = "session"). Configuring a default is not a conflict, and
                # reporting it as one made check:product warn on every
                # product that uses session_redis.
                trace[key] = {
                    "value": value,
                    "source": source,
                    "layer": layer,
                    "action": "added",
                    "prev_value": snapshot[key],
                }
            else:
                entry = {
                    "value": value,
                    "source": source,
                    "layer": layer,
                    "action": "overwritten",
                    "prev_source": prev["source"],
                    "prev_value": snapshot[key],
                }
                if layer == layers.ENVIRONMENT:
                    entry = layers.carry_drift(entry, prev)
                trace[key] = entry

    def _call_init(self, module, import_name: str) -> None:
        if hasattr(module, "init_feature"):
            snapshot = dict(self._app.config)
            try:
                module.init_feature(self._app)
            except Exception as e:
                raise FeatureError(
                    f"Error in {import_name}.init_feature(app): {e}"
                ) from e
            self._trace_init_changes(snapshot, import_name)
        elif self._strict:
            raise FeatureError(f"{import_name} lacks init_feature(app)")

    def _trace_init_changes(self, snapshot: dict, source: str) -> None:
        """Record the config keys *source*'s init_feature set, as its own.

        A feature that loads later and declares one of those keys as a
        parameter then finds the value there and keeps it, as it keeps what
        an earlier inject_config wrote (params.runtime). Without this a skin
        that set THEME_TOKENS and loaded before the theme lost its palette
        to the theme's empty default. Nothing is undone here: init_feature
        runs after the parameters are resolved, so what it writes is
        deliberate.
        """
        trace = self._app.extensions.setdefault("splent_config_trace", {})
        for key, value in list(self._app.config.items()):
            if not key.isupper():
                continue
            if key in snapshot and snapshot[key] == value:
                continue
            entry = {
                "value": value,
                "source": source,
                "layer": layers.FEATURE,
                "action": "added" if key not in snapshot else "overwritten",
            }
            if key in snapshot:
                entry["prev_value"] = snapshot[key]
                prev = trace.get(key)
                if prev:
                    entry["prev_source"] = prev.get("source")
            trace[key] = entry

    def _register_context_vars(self, module, import_name: str) -> None:
        """Collect the feature's ``inject_context_vars`` so the JinjaManager
        context processor merges its returned dict into every template's context
        on each request (see docs: framework/template-system, framework/
        feature-loading). Without this the function is never called.
        """
        fn = getattr(module, "inject_context_vars", None)
        if fn is None:
            return
        if not hasattr(self._app, "context_processors"):
            self._app.context_processors = []
        self._app.context_processors.append(fn)

    def _register_blueprints(self, module, import_name: str) -> None:
        extensions = self._import_route_extensions(import_name)
        candidates = self._collect_candidate_modules(module, import_name)
        registered = sum(
            self._register_from_module(mod, import_name, extensions)
            for mod in candidates
        )
        if extensions:
            self._check_route_extensions(import_name, extensions)

        if registered == 0:
            logger.warning("No blueprints registered for %s", import_name)
            if self._strict:
                raise FeatureError(f"No blueprints found in {import_name}")

    def _collect_candidate_modules(
        self, module: types.ModuleType, import_name: str
    ) -> list[types.ModuleType]:
        """Return the feature root module plus any already-imported submodules."""
        return [module] + [
            sys.modules[f"{import_name}.{sub}"]
            for sub in FEATURE_SUBMODULES
            if f"{import_name}.{sub}" in sys.modules
        ]

    def _register_from_module(
        self, mod: types.ModuleType, import_name: str, extensions=()
    ) -> int:
        """Register all Blueprint instances found in *mod*. Returns count registered.

        A blueprint that fails to register is logged, or a FeatureError in
        strict mode. When refiners added routes to it (``extensions``), the
        failure comes from what they added, so it is a FeatureError in both
        modes, because the half registered blueprint would serve the wrong
        views.
        """
        registered = 0
        trace = self._app.extensions.setdefault("splent_blueprint_trace", {})
        for attr in dir(mod):
            try:
                obj = getattr(mod, attr)
            except Exception as e:
                logger.warning("Error accessing attribute '%s': %s", attr, e)
                continue

            if not isinstance(obj, Blueprint):
                continue

            # Only the feature's own blueprints. One imported from another
            # feature belongs to that feature: registering it here would
            # credit it to the wrong feature and freeze it before its owner's
            # routes.py could add a single route.
            if obj.import_name != import_name and not obj.import_name.startswith(
                import_name + "."
            ):
                continue

            registered_bp = self._app.blueprints.get(obj.name)
            if registered_bp is obj:
                # The same object seen again: routes.py re-imports the
                # blueprint from __init__.py, which is the documented pattern.
                continue
            if registered_bp is not None:
                if self._strict:
                    raise FeatureError(
                        f"Blueprint name collision: {obj.name} in {mod.__name__}"
                    )
                continue

            try:
                self._app.register_blueprint(obj)
                trace[obj.name] = import_name
                registered += 1
            except Exception as e:
                refiners = sorted(
                    {x.refiner for x in extensions if x.target == obj.name}
                )
                if refiners:
                    raise FeatureError(
                        f"The blueprint {obj.name} of "
                        f"{import_name.rsplit('.', 1)[-1]} could not be registered "
                        f"once {' and '.join(refiners)} added routes to it. Flask "
                        f"says {e!s}. When two views share an endpoint name, "
                        "give one of the view functions in the route modules "
                        "another name."
                    ) from e
                logger.error("Failed to register blueprint '%s': %s", obj.name, e)

        return registered

    def _check_route_extensions(self, import_name: str, extensions) -> None:
        """A URL a refiner added that the base, or another refiner, serves.

        Flask keeps both rules and always answers with the first, so the
        other route can never be reached. Compared by rule and by the HTTP
        methods both accept (HEAD and OPTIONS aside).
        """
        from splent_framework.refinement import conflicts

        base = import_name.rsplit(".", 1)[-1]
        owners = {}
        for entry in extensions:
            refiner_import = getattr(entry, "refiner_import", "") or (
                f"{import_name.rsplit('.', 1)[0]}.{entry.refiner}"
            )
            owners[refiner_import] = entry.refiner
        uvl_names = getattr(self._registry, "uvl_names", None)

        found = []
        for blueprint in sorted({entry.target for entry in extensions}):
            seen: dict[str, list[tuple[str, set[str]]]] = {}
            for rule in self._app.url_map.iter_rules():
                if not rule.endpoint.startswith(blueprint + "."):
                    continue
                view = self._app.view_functions.get(rule.endpoint)
                owner = _route_owner(view, owners) or base
                methods = set(rule.methods or ()) - {"HEAD", "OPTIONS"}
                for other_owner, other_methods in seen.get(rule.rule, []):
                    shared = _shared_methods(methods, other_methods)
                    if other_owner == owner or shared is None:
                        continue
                    # The base first when it is involved, else load order.
                    first, second = (
                        (owner, other_owner) if owner == base else (other_owner, owner)
                    )
                    found.append(
                        conflicts.duplicate_route(
                            blueprint,
                            base,
                            rule.rule,
                            shared,
                            first,
                            second,
                            uvl_names=uvl_names,
                        )
                    )
                seen.setdefault(rule.rule, []).append((owner, methods))
        if found:
            raise FeatureError(conflicts.format_conflicts(found))

    def _register_translations(self, module, import_name: str) -> None:
        """Register the feature's translations/ directory with Flask-Babel."""
        pkg_dir = (
            os.path.dirname(module.__file__) if hasattr(module, "__file__") else None
        )
        if not pkg_dir:
            return
        translations_dir = os.path.join(pkg_dir, "translations")
        if os.path.isdir(translations_dir):
            from splent_framework.managers.locale_manager import LocaleManager

            LocaleManager.register_translation_dir(self._app, translations_dir)

    def _register_commands(self, import_name: str) -> None:
        """Collect Click commands from the feature's ``commands`` submodule.

        If the feature defines ``<package>.commands`` with a ``cli_commands``
        list, each Click command is stored in
        ``app.extensions["splent_feature_commands"]`` keyed by feature short
        name (e.g. ``"mail"``).  The CLI reads this registry at runtime.
        """
        commands_name = f"{import_name}.commands"
        try:
            cmd_mod = importlib.import_module(commands_name)
        except ModuleNotFoundError as e:
            if e.name != commands_name:
                # commands.py exists but needs a package nobody installed.
                # Commands are auxiliary, so the feature still loads, but the
                # reason its commands are missing must reach the log.
                logger.warning(
                    "Cannot import %s: it needs %s, which is not installed. "
                    "The feature's CLI commands are not available.",
                    commands_name,
                    e.name,
                )
            return
        except Exception as e:
            logger.warning("Error importing %s.commands: %s", import_name, e)
            return

        commands = getattr(cmd_mod, "cli_commands", None)
        if not commands:
            return

        # Derive short name: "splent_feature_mail" → "mail"
        feature_pkg = import_name.rsplit(".", 1)[-1]
        short = (
            feature_pkg[len("splent_feature_") :]
            if feature_pkg.startswith("splent_feature_")
            else feature_pkg
        )

        registry = self._app.extensions.setdefault("splent_feature_commands", {})
        from click import BaseCommand

        valid = [c for c in commands if isinstance(c, BaseCommand)]
        if valid:
            registry[short] = valid
            logger.info(
                "Registered %d CLI command(s) for feature '%s': %s",
                len(valid),
                short,
                [c.name for c in valid],
            )


def _shared_methods(first: set[str], second: set[str]) -> set[str] | None:
    """HTTP methods two rules both answer, None when they share none. An
    empty set stands for a rule open to any method."""
    if first and second:
        return (first & second) or None
    return first | second


def _route_owner(view, owners: dict[str, str]) -> str | None:
    """The refiner whose package defines ``view``, if any."""
    module = getattr(view, "__module__", None) or ""
    for refiner_import, refiner in owners.items():
        if module == refiner_import or module.startswith(refiner_import + "."):
            return refiner
    return None


# ---------------------------------------------------------------------------
# Orchestrator: load a single feature (DIP — collaborators injected)
# ---------------------------------------------------------------------------


class FeatureLoader:
    """Orchestrate the full loading pipeline for a single FeatureRef.

    All collaborators are injected so each can be replaced or mocked in tests.
    Default instances are created automatically when not provided.
    """

    def __init__(
        self,
        features_dir: str,
        integrator: FeatureIntegrator,
        *,
        resolver: FeatureLinkResolver | None = None,
        validator: FeatureStructureValidator | None = None,
        importer: FeatureImporter | None = None,
    ) -> None:
        self._features_dir = features_dir
        self._integrator = integrator
        self._resolver = resolver or FeatureLinkResolver()
        self._validator = validator or FeatureStructureValidator()
        self._importer = importer or FeatureImporter()

    def load(self, ref: FeatureRef) -> None:
        """Fully load and integrate one feature.

        In development, features live on disk (symlinks → cache or workspace
        root) so we resolve, validate, and add src/ to sys.path.

        In production, features are pip-installed from PyPI — there are no
        symlinks.  When the resolver cannot find a directory we fall back to
        a direct import, which works because pip already placed the package
        in site-packages.
        """
        ref = self._resolver.locate(self._features_dir, ref)
        feature_dir = None
        local_error = None
        try:
            feature_dir = self._resolver.resolve(self._features_dir, ref)
            src_root, org_dir, _ = self._validator.validate(feature_dir, ref)
            self._importer.add_to_syspath(src_root, org_dir)
        except FeatureError as e:
            # No usable local directory: the feature must be pip-installed.
            # In a built image every link dangles, so this stays quiet; the
            # check after the import is what catches the dev case.
            local_error = e
            logger.debug(
                "No local directory for %s (%s), assuming pip-installed package.",
                ref.import_name(),
                e,
            )

        import_name = ref.import_name()
        try:
            module = self._importer.import_package(import_name)
        except FeatureError as e:
            if local_error is None:
                raise
            raise FeatureError(
                f"{e}. No usable local copy either: {local_error}"
            ) from local_error
        self._check_origin(module, import_name, feature_dir)
        self._importer.import_submodules(import_name)

        self._integrator.integrate(module, import_name)

    def _check_origin(self, module, import_name: str, feature_dir: str | None) -> None:
        """Report a feature that ran from a copy other than its product link.

        The product link (pinned snapshot or editable checkout) is the copy
        the product asked for. When the link is broken, or something imported
        the package before its turn, Python takes whichever copy comes first
        on sys.path, which in development is often the editable working copy
        at the workspace root: a different version running without a word.
        A package from site-packages is the production layout and is fine.
        """
        module_file = getattr(module, "__file__", None)
        if feature_dir is None or not module_file:
            return
        expected_src = os.path.join(feature_dir, "src")
        real_file = os.path.realpath(module_file)
        if real_file.startswith(os.path.realpath(expected_src) + os.sep):
            return
        parts = set(real_file.split(os.sep)) | set(module_file.split(os.sep))
        if parts & {"site-packages", "dist-packages"}:
            return

        message = (
            f"{import_name} was imported from {os.path.dirname(module_file)}, "
            f"not from the product's copy at {expected_src}. Another copy of "
            f"the feature is ahead of it on sys.path, or the link is broken "
            f"(run product:derive or check:product)."
        )
        if getattr(self._integrator, "strict", False):
            raise FeatureError(message)
        logger.warning(message)
