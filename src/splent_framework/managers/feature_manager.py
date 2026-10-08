"""
FeatureManager — public API for loading all features declared in pyproject.toml.

For the low-level loading pipeline (parsing, path resolution, imports, Flask
integration) see feature_loader.py.
"""

import json
import logging
import os
import sys
import tomllib

from splent_framework.utils.path_utils import PathUtils
from splent_framework.utils.pyproject_reader import PyprojectReader
from splent_framework.utils.uvl_resolver import resolve_product_uvl
from splent_framework.managers.feature_loader import (
    FeatureEntryParser,
    FeatureError,
    FeatureIntegrator,
    FeatureLinkResolver,
    FeatureLoader,
    FeatureRef,  # re-exported for backward compatibility
)
from splent_framework.managers.feature_order import FeatureLoadOrderResolver
from splent_framework.refinement.registry import (
    RefinementEntry,
    get_registry,
    clear_registry,
)
from splent_framework.refinement.parser import (
    parse_extensible,
    parse_refinement,
)
from splent_framework.refinement.validator import validate_refinements

__all__ = ["FeatureManager", "FeatureError", "FeatureRef"]

logger = logging.getLogger(__name__)

# Product-level snapshot of every feature's refinement metadata, written by
# product:build next to the product's pyproject.toml. A built image ships
# pip-installed features without their pyproject.toml, so this file is where
# the runtime finds [tool.splent.refinement] and
# [tool.splent.contract.extensible] there. Format::
#
#     {"format": 1,
#      "features": {"<package name>": {
#          "entry": "<org>/<package name>@<version>",
#          "refinement": {<[tool.splent.refinement] as JSON>},
#          "extensible": {<[tool.splent.contract.extensible] as JSON>}}}}
#
# "refinement" and "extensible" are optional; a feature listed with neither
# simply declares none.
CONTRACTS_SNAPSHOT = "splent.contracts.json"
CONTRACTS_FORMAT = 1


class FeatureManager:
    """
    Load and register all features declared in the active product's pyproject.toml.

    Load order is determined by the UVL constraints file: if the UVL declares
    'A => B' (A requires B), B is guaranteed to load before A.  When no UVL
    is available the order from pyproject.toml is preserved.

    Usage::

        FeatureManager(app, strict=False).register_features()
    """

    def __init__(self, app, *, strict: bool = True) -> None:
        self._app = app
        self._strict = strict
        self._registered = False
        self._parser = FeatureEntryParser()
        self._order_resolver = FeatureLoadOrderResolver(self._parser)

    def register_features(self) -> None:
        """Parse pyproject.toml, resolve load order via UVL, and load every feature."""
        if self._registered:
            return
        self._registered = True

        # The nav and asset registries are process-global; clear them before
        # loading so the composed menu / injected assets reflect ONLY this
        # product's installed features (no leakage when several products'
        # create_app() run in one interpreter).
        # The file access and search registries are cleared for a stronger
        # reason: a stale resolver left by another product would widen access
        # to protected files, or answer a search with another product's
        # material, rather than merely leak UI.
        from splent_framework.assets.asset_registry import clear_assets
        from splent_framework.nav.nav_registry import clear_nav_items
        from splent_framework.services.file_access import (
            clear_file_access_resolvers,
        )
        from splent_framework.search.search_registry import clear_search_sources
        from splent_framework.settings.settings_schema import clear_settings_schemas

        clear_nav_items()
        clear_assets()
        clear_settings_schemas()
        clear_file_access_resolvers()
        clear_search_sources()

        splent_app = self._require_splent_app()
        product_dir = os.path.join(PathUtils.get_working_dir(), splent_app)

        features_raw = self._read_features(product_dir)
        if not features_raw:
            logger.info("No features declared.")
            return

        uvl_path = self._resolve_uvl_path(product_dir)
        ordered = self._order_resolver.resolve(features_raw, uvl_path)

        # ── Refinement: collect, validate, populate registry ────────────
        self._setup_refinement_registry(product_dir, ordered)

        # ── Load features ─────────────────────────────────────────────
        features_dir = os.path.join(product_dir, "features")
        registry = get_registry()
        loader = FeatureLoader(
            features_dir,
            FeatureIntegrator(self._app, strict=self._strict, registry=registry),
            resolver=FeatureLinkResolver.for_app(self._app),
        )
        loaded: list[tuple[str, FeatureRef]] = []
        for entry in ordered:
            ref = self._parser.parse(entry)
            loader.load(ref)
            loaded.append((entry, ref))

        # ── Post-load: apply template overrides ───────────────────────
        self._apply_template_overrides(registry)

        # ── Lifecycle: only now has the product booted ────────────────
        self._mark_active(product_dir, splent_app, loaded)

    def get_features(self) -> list[str]:
        """Return the raw feature entries from the active product's pyproject.toml."""
        splent_app = self._require_splent_app()
        product_dir = os.path.join(PathUtils.get_working_dir(), splent_app)
        return self._read_features(product_dir)

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _apply_template_overrides(self, registry) -> None:
        """Make refiner templates win over the base feature's same-path templates.

        Flask's DispatchingJinjaLoader searches blueprints in REGISTRATION order
        (first registered wins), and a refiner loads AFTER its base — so the base
        template would win. We prepend each refiner's template folder to the
        app's Jinja loader so its override is resolved first.
        """
        from jinja2 import ChoiceLoader, FileSystemLoader

        template_overrides = [
            e for e in registry.all_entries() if e.category == "template"
        ]
        if not template_overrides:
            return

        app = self._app
        folders: list[str] = []
        seen: set[str] = set()
        for entry in template_overrides:
            short = entry.refiner.replace("splent_feature_", "")
            bp = app.blueprints.get(short)
            if bp is None or not bp.template_folder:
                continue
            folder = os.path.join(bp.root_path, bp.template_folder)
            if folder not in seen and os.path.isdir(folder):
                seen.add(folder)
                folders.append(folder)
            logger.info(
                "Template override: %s (from %s, by %s)",
                entry.target,
                entry.base,
                entry.refiner,
            )

        if folders:
            app.jinja_env.loader = ChoiceLoader(
                [FileSystemLoader(folders), app.jinja_env.loader]
            )

    def _mark_active(
        self, product_dir: str, splent_app: str, loaded: list[tuple[str, FeatureRef]]
    ) -> None:
        """Advance every loaded feature to 'active' in the CLI manifest.

        Called once the whole boot (every feature and the template overrides)
        has succeeded, so a failed start marks nothing. 'active' requires
        'migrated' (the CLI's REQUIRED_MIN_STATE), so a feature that ships
        migrations is advanced only once db:upgrade recorded it as migrated.
        A feature without a migrations/ directory never reaches 'migrated'
        and satisfies the requirement as it is.
        """
        try:
            from splent_cli.utils.lifecycle import (
                advance_state,
                resolve_feature_key_from_entry,
                state_rank,
            )
            from splent_cli.utils.manifest import get_feature_state
        except ImportError:
            return  # CLI may not be installed (e.g. production without dev deps)

        for entry, ref in loaded:
            try:
                key, ns, name, version = resolve_feature_key_from_entry(entry)
                if self._ships_migrations(ref):
                    current = get_feature_state(product_dir, key)
                    if state_rank(current) < state_rank("migrated"):
                        logger.debug(
                            "Not marking %s active: state is %s, migrations "
                            "not applied yet.",
                            key,
                            current,
                        )
                        continue
                advance_state(
                    product_dir,
                    splent_app,
                    key,
                    to="active",
                    namespace=ns,
                    name=name,
                    version=version,
                )
            except Exception:
                # The manifest is CLI bookkeeping; never fail a boot over it.
                logger.debug(
                    "Could not record lifecycle state for %s", entry, exc_info=True
                )

    @staticmethod
    def _ships_migrations(ref: FeatureRef) -> bool:
        """True if the loaded package has a migrations/ directory.

        When the package cannot be inspected, assume it does, so the
        'migrated' requirement is kept rather than skipped.
        """
        module = sys.modules.get(ref.import_name())
        paths = list(getattr(module, "__path__", None) or []) if module else []
        if not paths:
            return True
        return any(os.path.isdir(os.path.join(p, "migrations")) for p in paths)

    def _setup_refinement_registry(self, product_dir: str, ordered: list[str]) -> None:
        """Read extensible/refinement declarations, validate them, and populate
        the global RefinementRegistry.

        Sources, per feature: its own pyproject.toml through the product link
        (see :meth:`_read_feature_pyproject`), then the product snapshot
        ``splent.contracts.json`` (see :data:`CONTRACTS_SNAPSHOT`). Features
        found in neither are reported in one warning, or a FeatureError in
        strict mode.
        """
        clear_registry()
        registry = get_registry()

        features_dir = os.path.join(product_dir, "features")
        snapshot = self._read_contracts_snapshot(product_dir)

        extensibles = {}  # feature_name -> ExtensibleContract
        refinements = {}  # feature_name -> RefinementConfig
        known_features = set()
        refs: dict[str, FeatureRef] = {}  # feature_name -> FeatureRef
        missing: list[str] = []
        errors: list[str] = []

        for entry in ordered:
            ref = self._parser.parse(entry)
            known_features.add(ref.name)
            refs[ref.name] = ref

            contract = self._read_feature_contract(features_dir, ref, snapshot)
            if contract is None:
                missing.append(ref.name)
                continue
            ext_raw, ref_raw = contract

            try:
                # Extensible contract
                if ext_raw:
                    extensibles[ref.name] = parse_extensible(ext_raw)

                # Refinement config
                ref_config = parse_refinement(ref_raw)
            except ValueError as e:
                errors.append(f"{ref.name}: {e}")
                continue
            if ref_config:
                refinements[ref.name] = ref_config

        if missing:
            self._report_missing_contracts(missing)

        # Validate
        errors.extend(validate_refinements(refinements, extensibles, known_features))
        if errors:
            msg = "Refinement validation failed:\n" + "\n".join(
                f"  - {e}" for e in errors
            )
            raise FeatureError(msg)

        # Populate registry
        for refiner_name, config in refinements.items():
            common = {
                "refiner": refiner_name,
                "base": config.refines,
                "refiner_import": refs[refiner_name].import_name(),
            }
            for svc in config.overrides_services:
                registry.register(
                    RefinementEntry(
                        **common,
                        category="service",
                        target=svc.target,
                        replacement=svc.replacement,
                        action="override",
                    )
                )
            for tpl in config.overrides_templates:
                registry.register(
                    RefinementEntry(
                        **common,
                        category="template",
                        target=tpl.target,
                        replacement=tpl.replacement,
                        action="override",
                    )
                )
            for hook in config.overrides_hooks:
                registry.register(
                    RefinementEntry(
                        **common,
                        category="hook",
                        target=hook.target,
                        replacement=hook.replacement,
                        action="replace",
                    )
                )
            for model in config.extends_models:
                registry.register(
                    RefinementEntry(
                        **common,
                        category="model",
                        target=model.target,
                        replacement=model.mixin,
                        action="extend",
                    )
                )
            for route in config.adds_routes:
                registry.register(
                    RefinementEntry(
                        **common,
                        category="route",
                        target=route.blueprint,
                        replacement=route.module,
                        action="add",
                    )
                )

    def _read_feature_contract(
        self, features_dir: str, ref: FeatureRef, snapshot: dict
    ) -> tuple[object, object] | None:
        """Return ``(extensible_raw, refinement_raw)`` for a feature, or None
        when neither its pyproject.toml nor the snapshot has it."""
        data = self._read_feature_pyproject(features_dir, ref)
        if data is not None:
            splent = data.get("tool", {}).get("splent", {})
            if not isinstance(splent, dict):
                splent = {}
            contract = splent.get("contract", {})
            ext_raw = (
                contract.get("extensible", {})
                if isinstance(contract, dict)
                else contract
            )
            return ext_raw, splent.get("refinement", {})

        item = snapshot.get(ref.name)
        if item is None:
            return None
        self._warn_if_snapshot_stale(ref, item)
        return item.get("extensible") or {}, item.get("refinement") or {}

    def _warn_if_snapshot_stale(self, ref: FeatureRef, item: dict) -> None:
        """The snapshot describes the version product:build saw. Say so when
        the product now declares another one."""
        listed = item.get("entry")
        if not isinstance(listed, str):
            return
        try:
            listed_ref = self._parser.parse(listed)
        except FeatureError:
            return
        if listed_ref.version != ref.version:
            logger.warning(
                "%s lists %s, but the product declares %s. Rebuild the product "
                "(product:build) so the refinement metadata matches.",
                CONTRACTS_SNAPSHOT,
                listed,
                f"{ref.org}/{ref.name}@{ref.version}" if ref.version else ref.name,
            )

    def _read_contracts_snapshot(self, product_dir: str) -> dict[str, dict]:
        """Read ``<product>/splent.contracts.json`` into {package name: entry}.

        Returns {} when the file is absent. A file that cannot be used is a
        FeatureError in strict mode and a warning otherwise.
        """
        path = os.path.join(product_dir, CONTRACTS_SNAPSHOT)
        if not os.path.isfile(path):
            return {}
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError) as e:
            self._contracts_problem(f"Cannot read {path}: {e}")
            return {}
        if not isinstance(data, dict):
            self._contracts_problem(f"{path} must hold a JSON object.")
            return {}
        fmt = data.get("format")
        if fmt != CONTRACTS_FORMAT:
            self._contracts_problem(
                f"{path} has format {fmt}, but this framework reads format "
                f"{CONTRACTS_FORMAT}. Rebuild the product (product:build) with "
                "a CLI that matches the framework."
            )
            return {}
        features = data.get("features", {})
        if not isinstance(features, dict):
            self._contracts_problem(f'{path}: "features" must be an object.')
            return {}
        result: dict[str, dict] = {}
        for name, item in features.items():
            if not isinstance(item, dict):
                self._contracts_problem(
                    f"{path}: the entry for {name} must be an object."
                )
                continue
            result[name] = item
        return result

    def _contracts_problem(self, message: str) -> None:
        if self._strict:
            raise FeatureError(message)
        logger.warning("%s The snapshot is ignored.", message)

    def _report_missing_contracts(self, missing: list[str]) -> None:
        message = (
            f"No refinement metadata found for {len(missing)} feature(s): "
            f"{', '.join(missing)}. Their template overrides, hook replacements "
            "and model extensions are not applied and not validated. In "
            "development, check the feature links (product:derive). A built "
            "image does not ship the feature sources; product:build writes "
            f"this metadata to {CONTRACTS_SNAPSHOT} in the product directory."
        )
        if self._strict:
            raise FeatureError(message)
        logger.warning(message)

    def _read_feature_pyproject(
        self, features_dir: str, ref: FeatureRef
    ) -> dict | None:
        """Read and return the pyproject.toml data for a feature, or None.

        The feature is found through its link under ``features/``. Only an
        unversioned (editable) entry falls back to ``<WORKING_DIR>/<name>/``:
        that directory is the editable working copy, so a pinned entry must
        not borrow its metadata.

        Raises FeatureError naming the feature and file on invalid TOML.
        """
        resolver = FeatureLinkResolver.for_app(self._app)
        try:
            feature_dir = resolver.resolve(features_dir, ref)
        except FeatureError:
            if ref.version:
                return None
            # Editable, no local link: try the working copy at the workspace root
            feature_dir = os.path.join(PathUtils.get_working_dir(), ref.name)

        pyproject_path = os.path.join(feature_dir, "pyproject.toml")
        if not os.path.isfile(pyproject_path):
            return None
        try:
            with open(pyproject_path, "rb") as f:
                return tomllib.load(f)
        except tomllib.TOMLDecodeError as e:
            raise FeatureError(
                f"Invalid TOML in the pyproject.toml of {ref.name} "
                f"({pyproject_path}): {e}"
            ) from e

    def _require_splent_app(self) -> str:
        splent_app = os.getenv("SPLENT_APP")
        if not splent_app:
            raise FeatureError("SPLENT_APP not set")
        return splent_app

    def _read_features(self, product_dir: str) -> list[str]:
        try:
            env = os.getenv("SPLENT_ENV")
            return PyprojectReader.for_product(product_dir).features_for_env(env)
        except FileNotFoundError as e:
            raise FeatureError(str(e)) from e
        except (RuntimeError, ValueError) as e:
            raise FeatureError(f"Failed to parse features: {e}") from e

    def _resolve_uvl_path(self, product_dir: str) -> str | None:
        """Return the absolute path to the UVL file, or None.

        See :func:`splent_framework.utils.uvl_resolver.resolve_product_uvl`
        for the resolution order (working copy, cache, legacy
        [tool.splent.uvl].file).
        """
        return resolve_product_uvl(product_dir, PathUtils.get_working_dir())
