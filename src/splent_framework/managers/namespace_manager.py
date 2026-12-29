# splent_framework/managers/namespace_manager.py

import importlib
import logging
import os
import sys

from splent_framework.managers.feature_loader import (
    FeatureEntryParser,
    FeatureError,
    FeatureLinkResolver,
    FeatureRef,
    FeatureStructureValidator,
)
from splent_framework.utils.listed_once import list_once
from splent_framework.utils.path_utils import PathUtils, product_folder
from splent_framework.utils.pyproject_reader import PyprojectReader

logger = logging.getLogger(__name__)


class NamespaceManager:
    @staticmethod
    def init_app(app=None):
        """Make the active product's declared features importable.

        In development each feature the product declares (for the current
        SPLENT_ENV) sits behind a link in ``<product>/features/``. The src/ of
        each one is put on sys.path here, before any feature is imported, so
        a feature may import a declared sibling at module level whatever the
        load order. Nothing else goes on sys.path: not an undeclared working
        copy at the workspace root, not another cached version. That is the
        same set a production image can import, so an import that works in
        dev also works there. Nothing is written to ``.splent_cache``.

        In production features are pip-installed. Their entries cannot be
        resolved on disk and are skipped, and the import comes from
        site-packages. With no SPLENT_APP or no product pyproject (the CLI
        container), sys.path is left alone.
        """
        working_dir = PathUtils.get_working_dir()
        refs = NamespaceManager._declared_features(working_dir)
        if refs:
            features_dir = os.path.join(
                working_dir, product_folder(os.environ["SPLENT_APP"]), "features"
            )
            resolver = (
                FeatureLinkResolver.for_app(app)
                if app is not None
                else FeatureLinkResolver()
            )
            NamespaceManager._add_declared_features(features_dir, refs, resolver)
            refs = [resolver.locate(features_dir, ref) for ref in refs]

        # Always try to import the namespace packages. In production,
        # pip-installed features make splent_io available without any
        # workspace directories.
        orgs = list(dict.fromkeys(ref.namespace for ref in refs)) or ["splent_io"]
        NamespaceManager._import_namespaces(orgs)

    # ------------------------------------------------------------------

    @staticmethod
    def _declared_features(working_dir: str) -> list[FeatureRef]:
        """Feature refs declared by the active product for SPLENT_ENV.

        Returns an empty list when there is no active product to read. An
        unreadable pyproject is left for FeatureManager to report.
        """
        splent_app = os.getenv("SPLENT_APP")
        if not splent_app:
            return []
        product_dir = os.path.join(working_dir, product_folder(splent_app))
        try:
            entries = PyprojectReader.for_product(product_dir).features_for_env(
                os.getenv("SPLENT_ENV")
            )
        except FileNotFoundError:
            return []
        except (RuntimeError, ValueError) as e:
            logger.debug("Cannot read the features of %s: %s", splent_app, e)
            return []

        parser = FeatureEntryParser()
        refs = []
        for entry in entries:
            try:
                refs.append(parser.parse(entry))
            except FeatureError as e:
                logger.debug("Skipping feature entry %r: %s", entry, e)
        return refs

    @staticmethod
    def _add_declared_features(
        features_dir: str,
        refs: list[FeatureRef],
        resolver: FeatureLinkResolver | None = None,
    ) -> None:
        """Insert the src/ of each declared feature that resolves on disk.

        Resolved the same way FeatureLoader resolves it, through the
        product's link, so the path is the one the loader adds later.
        """
        resolver = resolver or FeatureLinkResolver()
        validator = FeatureStructureValidator()
        for ref in refs:
            try:
                feature_dir = resolver.resolve(features_dir, ref)
                src_root, namespace_dir, _ = validator.validate(feature_dir, ref)
            except FeatureError:
                # Pip-installed, as in a production image.
                continue
            list_once(src_root)
            list_once(namespace_dir)
            if src_root not in sys.path:
                sys.path.insert(0, src_root)
                logger.debug("Declared feature src added: %s", src_root)

    @staticmethod
    def _import_namespaces(orgs: list[str]) -> None:
        """Import each org namespace package so Python can resolve feature imports."""
        importlib.invalidate_caches()
        for org in orgs:
            try:
                importlib.import_module(org)
                logger.debug("Namespace '%s' registered.", org)
            except (ImportError, ModuleNotFoundError) as e:
                # Recoverable and routine: the CLI container ships the framework
                # but not the features, which are installed in the product's web
                # container, so their namespace is legitimately absent there.
                # Callers carry on regardless, and a stack trace at error level
                # reads like a crash while burying the real output below it.
                logger.warning("Namespace '%s' is not importable here: %s", org, e)
