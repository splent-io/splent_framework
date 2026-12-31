"""
FeatureManager — public API for loading all features declared in pyproject.toml.

For the low-level loading pipeline (parsing, path resolution, imports, Flask
integration) see feature_loader.py.
"""

import importlib
import json
import logging
import os
import sys
import tomllib
from dataclasses import dataclass, field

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
from splent_framework.managers.feature_order import (
    FeatureLoadOrderResolver,
    required_package,
)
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
from splent_framework.params import runtime as params_runtime
from splent_framework.params.schema import FeatureParams, parse_schema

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
# simply declares none. So is "config_schema", the feature's
# [tool.splent.config_schema] with every default filled in and no secret's
# (splent_framework.params.schema.Param.as_dict).
CONTRACTS_SNAPSHOT = "splent.contracts.json"
CONTRACTS_FORMAT = 1


@dataclass
class _Contracts:
    """The refinement metadata of a product's features, read once per boot."""

    # package name -> (extensible raw, refinement raw)
    by_name: dict[str, tuple[object, object]] = field(default_factory=dict)
    # package name -> its [tool.splent.config_schema], parsed
    params: dict[str, FeatureParams] = field(default_factory=dict)
    # package name -> its [tool.splent.schedule], raw (None without one)
    schedules: dict[str, object] = field(default_factory=dict)
    # package name -> the packages its contract requires
    requires: dict[str, list[str]] = field(default_factory=dict)
    # features found in no source
    missing: list[str] = field(default_factory=list)

    def refines(self) -> dict[str, str]:
        """{refiner: base} for the load order. Malformed tables are skipped
        here; the registry setup reports them."""
        pairs = {}
        for name, (_, refinement) in self.by_name.items():
            if isinstance(refinement, dict):
                base = refinement.get("refines")
                if isinstance(base, str) and base:
                    pairs[name] = base
        return pairs


def _required_packages(requires: object) -> list[str]:
    """The packages of a raw [tool.splent.contract.requires]. The CLI reports
    one that is malformed; here it orders nothing."""
    features = requires.get("features") if isinstance(requires, dict) else None
    if not isinstance(features, list):
        return []
    names = [required_package(entry) for entry in features if isinstance(entry, str)]
    return [name for name in names if name]


class FeatureManager:
    """
    Load and register all features declared in the active product's pyproject.toml.

    Load order is determined by the UVL constraints file: if the UVL declares
    'A => B' (A requires B), B is guaranteed to load before A, and so is what
    the contract of A requires.  A refiner
    always loads after the feature it refines, UVL or not.  Otherwise the
    order from pyproject.toml is preserved.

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

        # The nav, menu and asset registries are process-global; clear them
        # before loading so the composed menus / injected assets reflect ONLY
        # this product's installed features (no leakage when several
        # products' create_app() run in one interpreter).
        # The file access and search registries are cleared for a stronger
        # reason: a stale resolver left by another product would widen access
        # to protected files, or answer a search with another product's
        # material, rather than merely leak UI.
        from splent_framework.assets.asset_registry import clear_assets
        from splent_framework.managers.csp import clear_asked
        from splent_framework.nav.menu_registry import clear_menus
        from splent_framework.nav.nav_registry import clear_nav_items
        from splent_framework.services.file_access import (
            clear_file_access_resolvers,
        )
        from splent_framework.search.search_registry import clear_search_sources
        from splent_framework.storage import clear_storage_moves
        from splent_framework.settings.settings_schema import clear_settings_schemas
        from splent_framework.roles import clear_role_holders
        from splent_framework.targets import clear_targets

        clear_nav_items()
        clear_menus()
        clear_assets()
        clear_settings_schemas()
        params_runtime.clear()
        clear_file_access_resolvers()
        clear_search_sources()
        clear_storage_moves()
        clear_targets()
        clear_role_holders()
        clear_asked()

        splent_app = self._require_splent_app()
        product_dir = PathUtils.get_app_base_dir()

        features_raw = self._read_features(product_dir)
        self._apply_layout_menu(product_dir)
        self._apply_csp_approvals(product_dir)
        if not features_raw:
            logger.info("No features declared.")
            return

        uvl_path = self._resolve_uvl_path(product_dir)

        # ── Refinement metadata, read once: it orders and it validates ──
        contracts = self._read_contracts(product_dir, features_raw)
        ordered = self._order_resolver.resolve(
            features_raw,
            uvl_path,
            refines=contracts.refines(),
            requires=contracts.requires,
        )

        # ── Parameters: declared before any feature loads ───────────────
        self._install_params(product_dir, contracts)
        self._install_wording(product_dir)

        # ── Periodic jobs: what each feature declares and the product
        # decides, checked once the features' commands are known
        # (managers/schedule_manager.py) ────────────────────────────────
        self._keep_schedules(product_dir, features_raw, contracts)

        # ── Refinement: collect, validate, populate registry ────────────
        self._setup_refinement_registry(
            product_dir, ordered, contracts=contracts, uvl_path=uvl_path
        )

        # From here until every feature has loaded, hook replacements wait:
        # the conflict check imports some features ahead of their turn, and
        # a replacement must find its base's callbacks already in the slot.
        registry = get_registry()
        registry.begin_loading()
        try:
            # ── Conflicts between refiners, before any mixin is applied ──
            self._check_refinement_conflicts(product_dir, ordered)

            # ── Load features ─────────────────────────────────────────
            features_dir = os.path.join(product_dir, "features")
            loader = FeatureLoader(
                features_dir,
                FeatureIntegrator(self._app, strict=self._strict, registry=registry),
                resolver=FeatureLinkResolver.for_app(self._app),
            )
            loaded: list[tuple[str, FeatureRef]] = []
            for entry in ordered:
                ref = self._located(product_dir, entry)
                loader.load(ref)
                loaded.append((entry, ref))

            # ── Post-load: apply template overrides ───────────────────
            self._apply_template_overrides(registry)
        finally:
            registry.end_loading()

        # ── Post-load: hook replacements that waited for the load ─────
        self._finish_hook_overrides(registry)

        # ── Post-load: models of features this app does not load ──────
        # A test or a feature that imports another feature's models maps
        # them without loading it; they stay out of this app's mappers.
        from splent_framework.managers.mapper_guard import set_loaded_features

        set_loaded_features(ref.import_name() for _, ref in loaded)

        # ── Lifecycle: only now has the product booted ────────────────
        self._mark_active(product_dir, splent_app, loaded)

    @classmethod
    def read_refines(cls, product_dir: str, entries: list[str]) -> dict[str, str]:
        """{refiner: base} for the given feature entries of a product.

        Read from the metadata the boot reads (each feature's pyproject.toml
        through the product link, then the product's splent.contracts.json),
        so a caller that orders features without booting (db:seed,
        product:up, feature:order) can pass it to
        ``FeatureLoadOrderResolver.resolve(..., refines=...)`` and get the
        boot's order. A feature without metadata refines nothing here.
        """
        manager = cls(None, strict=False)
        return manager._read_contracts(product_dir, entries).refines()

    @classmethod
    def read_requires(
        cls, product_dir: str, entries: list[str]
    ) -> dict[str, list[str]]:
        """{package: the packages its contract requires}, read and passed on
        as :meth:`read_refines` is, for ``resolve(..., requires=...)``."""
        manager = cls(None, strict=False)
        return manager._read_contracts(product_dir, entries).requires

    def get_features(self) -> list[str]:
        """Return the raw feature entries from the active product's pyproject.toml."""
        self._require_splent_app()
        product_dir = PathUtils.get_app_base_dir()
        return self._read_features(product_dir)

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _apply_template_overrides(self, registry) -> None:
        """Serve each declared template override from its refiner.

        Only the declared paths are served, each from the templates/ folder
        of the refiner's package (found through the package, not through a
        blueprint name). They are looked up after the product's own templates
        (the application first, as Flask does) and before every feature
        blueprint, so a refiner's file wins over its base's. Anything else a
        refiner ships is left to Flask's usual blueprint order: it cannot
        cover a template its base ships (that is the undeclared-template
        conflict, which stops the start), but like any feature's file it can
        cover one of the same path from a feature registered after it.

        A declared file the refiner does not ship, or one path declared by
        two refiners, is a FeatureError (the boot check reports both earlier
        when it has the facts; this is the last line).
        """
        from jinja2 import ChoiceLoader

        from splent_framework.refinement import conflicts
        from splent_framework.refinement.templates import (
            DeclaredTemplateLoader,
            package_import,
            template_file,
            template_key,
        )

        entries = [e for e in registry.all_entries() if e.category == "template"]
        if not entries:
            return

        files: dict[str, str] = {}
        claimed: dict[str, RefinementEntry] = {}
        problems = []
        for entry in entries:
            key = template_key(entry.target)
            first = claimed.setdefault(key, entry)
            if first.refiner != entry.refiner:
                problems.append(
                    conflicts.duplicate_override(
                        conflicts.TEMPLATES,
                        entry.target,
                        first.refiner,
                        entry.refiner,
                        first.base,
                        entry.base,
                        uvl_names=getattr(registry, "uvl_names", None),
                    )
                )
                continue
            refiner_import = package_import(
                entry.refiner, getattr(entry, "refiner_import", "")
            )
            path = template_file(refiner_import, entry.target)
            if path is None:
                problems.append(
                    conflicts.missing_template(entry.refiner, entry.base, entry.target)
                )
                continue
            files[key] = path
            logger.info(
                "Template override: %s (from %s, by %s)",
                entry.target,
                entry.base,
                entry.refiner,
            )
        if problems:
            raise FeatureError(conflicts.format_conflicts(problems))

        app = self._app
        loaders = [app.jinja_loader] if app.jinja_loader is not None else []
        loaders += [DeclaredTemplateLoader(files), app.jinja_env.loader]
        app.jinja_env.loader = ChoiceLoader(loaders)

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

    def _install_params(self, product_dir: str, contracts: "_Contracts") -> None:
        """Give the app the parameters its features declare and the values
        the product decides in [tool.splent.config].

        Each feature's are resolved as it loads (FeatureIntegrator). A
        declaration that cannot be used stops the boot, in strict and lenient
        mode alike, like a refinement that does not validate: the feature
        would read values nobody checked.
        """
        product = PyprojectReader.for_product(product_dir).splent_config.get(
            "config", {}
        )
        registry = params_runtime.ParamRegistry(
            product if isinstance(product, dict) else {}
        )
        errors = []
        for name, declared in contracts.params.items():
            errors.extend(f"{name}: {e}" for e in declared.errors)
            registry.add(declared)
        if errors:
            raise FeatureError(
                "[tool.splent.config_schema] cannot be used:\n"
                + "\n".join(f"  - {e}" for e in errors)
            )
        params_runtime.install(self._app, registry)

    def _install_wording(self, product_dir: str) -> None:
        """The product's own words, its [tool.splent.wording]."""
        from splent_framework.i18n import wording

        said = PyprojectReader.for_product(product_dir).splent_config.get("wording")
        if said is None:
            return
        errors = wording.wording_errors(said)
        if errors:
            raise FeatureError(
                "[tool.splent.wording] cannot be used:\n"
                + "\n".join(f"  - {e}" for e in errors)
            )
        self._app.extensions[wording.WORDING] = said

    def _keep_schedules(
        self, product_dir: str, entries: list[str], contracts: "_Contracts"
    ) -> None:
        """Each feature's [tool.splent.schedule], in load order, and the
        product's, for the schedule step of the factory."""
        from splent_framework import schedule

        declared = {}
        for entry in entries:
            name = self._parser.parse(entry).name
            if name in contracts.schedules:
                declared[name] = contracts.schedules[name]
        product = PyprojectReader.for_product(product_dir).splent_config.get("schedule")
        self._app.extensions[schedule.DECLARED] = declared
        self._app.extensions[schedule.DECLARED_BY_PRODUCT] = product

    def _located(self, product_dir: str, entry: str) -> FeatureRef:
        """The entry's reference, with the namespace its code has."""
        return FeatureLinkResolver.for_app(self._app).locate(
            os.path.join(product_dir, "features"), self._parser.parse(entry)
        )

    def _read_contracts(self, product_dir: str, entries: list[str]) -> "_Contracts":
        """Each feature's ``(extensible_raw, refinement_raw)``, read once.

        Each feature is read from its own pyproject.toml through the product
        link (see :meth:`_read_feature_pyproject`), or else from the product
        snapshot ``splent.contracts.json`` (see :data:`CONTRACTS_SNAPSHOT`).
        """
        features_dir = os.path.join(product_dir, "features")
        snapshot = self._read_contracts_snapshot(product_dir)
        contracts = _Contracts()
        for entry in entries:
            ref = self._parser.parse(entry)
            found = self._read_feature_declarations(features_dir, ref, snapshot)
            if found is None:
                contracts.missing.append(ref.name)
            else:
                ext_raw, ref_raw, schema_raw, config_raw, schedule_raw, needs = found
                contracts.requires[ref.name] = _required_packages(needs)
                contracts.by_name[ref.name] = (ext_raw, ref_raw)
                contracts.schedules[ref.name] = schedule_raw
                contracts.params[ref.name] = parse_schema(
                    ref.name, schema_raw, config_raw
                )
        return contracts

    def _setup_refinement_registry(
        self,
        product_dir: str,
        ordered: list[str],
        *,
        contracts: "_Contracts | None" = None,
        uvl_path: str | None = None,
    ) -> None:
        """Read extensible/refinement declarations, validate them, and populate
        the global RefinementRegistry.

        Sources, per feature: its own pyproject.toml through the product link
        (see :meth:`_read_feature_pyproject`), then the product snapshot
        ``splent.contracts.json`` (see :data:`CONTRACTS_SNAPSHOT`). Features
        found in neither are reported in one warning, or a FeatureError in
        strict mode. ``contracts`` is what :meth:`_read_contracts` already
        read, when the caller has it.

        Besides the declarations, the registry learns every feature of the
        product and its import name, the UVL name of each feature (for the
        conflict messages) and, last, that it is ready. From then on
        refine_model, refine_service and replace_template_hook check their
        callers against it.
        """
        clear_registry()
        registry = get_registry()
        if contracts is None:
            contracts = self._read_contracts(product_dir, ordered)

        extensibles = {}  # feature_name -> ExtensibleContract
        refinements = {}  # feature_name -> RefinementConfig
        known_features = set()
        refs: dict[str, FeatureRef] = {}  # feature_name -> FeatureRef
        errors: list[str] = []

        for entry in ordered:
            ref = self._located(product_dir, entry)
            known_features.add(ref.name)
            refs[ref.name] = ref

            contract = contracts.by_name.get(ref.name)
            if contract is None:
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

        missing = [name for name in contracts.missing if name in known_features]
        if missing:
            self._report_missing_contracts(missing)

        # Validate the contracts. Conflicts between refiners are checked
        # with every rule at once by _check_refinement_conflicts.
        errors.extend(
            validate_refinements(
                refinements, extensibles, known_features, conflicts=False
            )
        )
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
                "base_import": refs[config.refines].import_name(),
            }
            registry.register_refiner(
                refiner_name,
                config.refines,
                refiner_import=common["refiner_import"],
                base_import=common["base_import"],
            )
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

        registry.set_features({name: ref.import_name() for name, ref in refs.items()})
        registry.set_uvl_names(self._uvl_names(uvl_path))
        registry.mark_ready()

    def _check_refinement_conflicts(self, product_dir: str, ordered: list[str]) -> None:
        """Run the conflict rules on facts taken from the selected features.

        Called after the registry is populated and before any feature loads,
        so before any mixin is applied. Every declared feature's src goes on
        sys.path first (NamespaceManager did it already when the app factory
        runs; doing it again is harmless), so the mixin and model classes are
        imported from the product's own copies. Any conflict is a
        FeatureError listing all of them, in strict and lenient mode alike.

        Importing ``<refiner>.models`` and ``<base>.models`` runs those
        packages' ``__init__`` here, so a refiner's ``__init__`` runs before
        its base has loaded. The registry is loading meanwhile, so a hook
        replacement made then waits for every feature (see
        :mod:`splent_framework.hooks.template_hooks`). An import that fails
        is warned about and its facts are left out; the loader reports the
        error when the feature's turn comes.
        """
        from splent_framework.managers.namespace_manager import NamespaceManager
        from splent_framework.refinement.conflicts import (
            find_conflicts,
            format_conflicts,
        )
        from splent_framework.refinement.facts import collect_runtime_facts

        registry = get_registry()
        if not registry.refiner_records():
            return

        refs = [self._parser.parse(entry) for entry in ordered]
        NamespaceManager._add_declared_features(
            os.path.join(product_dir, "features"),
            refs,
            FeatureLinkResolver.for_app(self._app),
        )
        importlib.invalidate_caches()

        refiners, bases = collect_runtime_facts(registry)
        found = find_conflicts(refiners, bases, uvl_names=registry.uvl_names)
        if found:
            raise FeatureError(format_conflicts(found))

    def _finish_hook_overrides(self, registry) -> None:
        """Apply the hook replacements asked for before the boot or while the
        features loaded, then warn about declared hook overrides that nobody
        applied."""
        from splent_framework.hooks import template_hooks

        template_hooks.resolve_pending_replacements()
        for entry in template_hooks.unreplaced_hook_overrides(registry):
            logger.warning(
                "%s declares an override of the hook %s of %s, but never calls "
                "replace_template_hook for it, so the callbacks of %s stay in "
                "the slot. Call replace_template_hook in its hooks.py, or remove "
                "the declaration.",
                entry.refiner,
                entry.target,
                entry.base,
                entry.base,
            )

    def _uvl_names(self, uvl_path: str | None) -> dict[str, str]:
        """{package name: UVL feature name}, read from the product's UVL."""
        if not uvl_path or not os.path.isfile(uvl_path):
            return {}
        try:
            with open(uvl_path, encoding="utf-8", errors="replace") as f:
                text = f.read()
        except OSError:
            return {}
        package_map = FeatureLoadOrderResolver._parse_package_map(text)
        return {package: short for short, package in package_map.items()}

    def _read_feature_contract(
        self, features_dir: str, ref: FeatureRef, snapshot: dict
    ) -> tuple[object, object] | None:
        """Return ``(extensible_raw, refinement_raw)`` for a feature, or None
        when neither its pyproject.toml nor the snapshot has it."""
        found = self._read_feature_declarations(features_dir, ref, snapshot)
        return None if found is None else found[:2]

    def _read_feature_declarations(
        self, features_dir: str, ref: FeatureRef, snapshot: dict
    ) -> tuple[object, object, object, object, object, object] | None:
        """:meth:`_read_feature_contract`, the feature's parameters, its
        periodic jobs and what it requires: ``(extensible_raw,
        refinement_raw, schema_raw, config_raw, schedule_raw, requires_raw)``. ``schema_raw`` is None for a feature
        that declares no [tool.splent.config_schema], ``schedule_raw`` for
        one that declares no [tool.splent.schedule]."""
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
            return (
                ext_raw,
                splent.get("refinement", {}),
                splent.get("config_schema"),
                splent.get("config"),
                splent.get("schedule"),
                contract.get("requires") if isinstance(contract, dict) else None,
            )

        item = snapshot.get(ref.name)
        if item is None:
            return None
        self._warn_if_snapshot_stale(ref, item)
        return (
            item.get("extensible") or {},
            item.get("refinement") or {},
            item.get("config_schema"),
            None,
            item.get("schedule"),
            item.get("requires"),
        )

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

    def _apply_layout_menu(self, product_dir: str) -> None:
        """Put the product's [tool.splent.layout.menu] in the app config.

        The menu registry reads it from app.config["SPLENT_LAYOUT_MENU"] on
        every render, so the shell hides and orders the entries the product
        names. A product without the table leaves the config untouched. A
        malformed table stops the boot with the reason, like a malformed
        feature list: a hidden entry that shows anyway is found too late.
        """
        from splent_framework.nav.menu_registry import (
            LAYOUT_MENU_CONFIG,
            parse_layout_menu,
        )

        reader = PyprojectReader.for_product(product_dir)
        raw = reader.layout_menu
        if raw is None:
            return
        try:
            value = parse_layout_menu(raw)
        except ValueError as e:
            raise FeatureError(
                f"[tool.splent.layout.menu] in {reader.path}: {e}"
            ) from e
        self._app.config[LAYOUT_MENU_CONFIG] = value
        trace = self._app.extensions.setdefault("splent_config_trace", {})
        trace[LAYOUT_MENU_CONFIG] = {
            "value": value,
            "source": "product pyproject ([tool.splent.layout.menu])",
            "layer": "product",
            "action": "set",
        }

    def _apply_csp_approvals(self, product_dir: str) -> None:
        """Put the product's [tool.splent.csp] in the app config.

        It is what the product approves of what its features ask to add to
        a page's Content-Security-Policy, which managers/csp.py composes
        per response from app.config["SPLENT_CSP_APPROVED"]. A product
        without the table leaves the config untouched. A malformed table,
        or one that approves a source never added ('unsafe-inline'), stops
        the boot with the reason.
        """
        from splent_framework.managers.csp import APPROVED_CONFIG, parse_approvals

        reader = PyprojectReader.for_product(product_dir)
        raw = reader.csp
        if raw is None:
            return
        try:
            value = parse_approvals(raw)
        except ValueError as e:
            raise FeatureError(f"[tool.splent.csp] in {reader.path}: {e}") from e
        self._app.config[APPROVED_CONFIG] = value
        trace = self._app.extensions.setdefault("splent_config_trace", {})
        trace[APPROVED_CONFIG] = {
            "value": value,
            "source": "product pyproject ([tool.splent.csp])",
            "layer": "product",
            "action": "set",
        }

    def _resolve_uvl_path(self, product_dir: str) -> str | None:
        """Return the absolute path to the UVL file, or None.

        See :func:`splent_framework.utils.uvl_resolver.resolve_product_uvl`
        for the resolution order (working copy, cache, legacy
        [tool.splent.uvl].file).
        """
        return resolve_product_uvl(product_dir, PathUtils.get_working_dir())
