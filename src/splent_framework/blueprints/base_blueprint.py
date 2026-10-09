# base_blueprint.py
from flask import Blueprint, abort
from flask import send_file as flask_send_file
import fnmatch
import importlib
import logging
import mimetypes
import os
import sys

logger = logging.getLogger(__name__)

# What a feature keeps next to its assets only to build them. A source map
# hands out the unminified source and the paths of the machine that built
# it, and a bundler or package manifest says how the feature is put
# together; none of it is for the browser. Matched against the file name,
# whatever the subfolder, so a map beside a bundle in dist/ is caught as
# well as a config beside the sources in js/.
BUILD_ONLY_PATTERNS = (
    "*.map",
    "webpack.config.*",
    "rollup.config.*",
    "vite.config.*",
    "babel.config.*",
    "postcss.config.*",
    "tailwind.config.*",
    "tsconfig*.json",
    "package.json",
    "package-lock.json",
    "yarn.lock",
    "pnpm-lock.yaml",
)

# A directory with any of these names holds a build's inputs, never its
# output. Dotfiles (.eslintrc, .env, .babelrc) are refused by name below.
BUILD_ONLY_DIRS = ("node_modules",)


def is_build_only(filename: str) -> bool:
    """Whether an asset path names a file that exists only to build assets.

    ``filename`` is the path below the subfolder, as the route receives it.
    """
    parts = [part for part in filename.replace("\\", "/").split("/") if part]
    if not parts:
        return False
    if any(part.startswith(".") and part not in (".", "..") for part in parts):
        return True
    if any(part in BUILD_ONLY_DIRS for part in parts[:-1]):
        return True
    name = parts[-1].lower()
    return any(fnmatch.fnmatchcase(name, pattern) for pattern in BUILD_ONLY_PATTERNS)


def create_blueprint(import_name: str, **kwargs) -> "BaseBlueprint":
    """Create a BaseBlueprint with the name inferred from the module.

    Extracts the short name from the module path::

        "splent_io.splent_feature_notes_tags" → "notes_tags"
        "splent_io.splent_feature_auth"       → "auth"

    Parameters
    ----------
    import_name : str
        Pass ``__name__`` from the feature's ``__init__.py``.
    **kwargs
        Extra arguments forwarded to :class:`BaseBlueprint`
        (e.g. ``url_prefix``, ``static_folder``).

    Returns
    -------
    BaseBlueprint
    """
    # "splent_io.splent_feature_notes_tags" → "splent_feature_notes_tags"
    pkg = import_name.rsplit(".", 1)[-1]
    # "splent_feature_notes_tags" → "notes_tags"
    short = (
        pkg.replace("splent_feature_", "") if pkg.startswith("splent_feature_") else pkg
    )
    return BaseBlueprint(short, import_name, **kwargs)


class BaseBlueprint(Blueprint):
    def __init__(
        self,
        name,
        import_name,  # typically __name__ of the feature package
        static_folder=None,
        static_url_path=None,
        template_folder=None,
        url_prefix=None,
        subdomain=None,
        url_defaults=None,
        root_path=None,
    ):
        super().__init__(
            name,
            import_name,
            static_folder=static_folder,
            static_url_path=static_url_path,
            template_folder=template_folder,
            url_prefix=url_prefix,
            subdomain=subdomain,
            url_defaults=url_defaults,
            root_path=root_path,
        )

        # Resolve feature package directory via Python's module system
        try:
            module = sys.modules.get(import_name) or importlib.import_module(
                import_name
            )
            pkg_dir = os.path.dirname(module.__file__)
        except (ImportError, AttributeError) as e:
            raise RuntimeError(f"Cannot resolve package path for {import_name}: {e}")

        # Root directory of this feature package (src/splent_io/splent_feature_xxx)
        self.feature_code_path = pkg_dir

        # Fall back to the feature's own templates/ if none was passed
        if self.template_folder is None:
            self.template_folder = os.path.join(self.feature_code_path, "templates")

        self.add_asset_routes()

    def add_asset_routes(self):
        assets_folder = os.path.join(self.feature_code_path, "assets")
        if os.path.exists(assets_folder):
            self.add_url_rule(
                f"/{self.name}/<subfolder>/<path:filename>",
                "assets",
                self.send_file,
            )

    def _resolve_asset_path(self, subfolder, filename):
        """Find an asset file in the feature package, then in the workspace working copy."""
        # Primary: feature_code_path (where the module was imported from)
        primary = os.path.join(self.feature_code_path, "assets", subfolder, filename)
        if os.path.isfile(primary):
            return os.path.realpath(primary), os.path.realpath(
                os.path.join(self.feature_code_path, "assets", subfolder)
            )

        # Fallback: the working copy at the workspace root. For an editable
        # feature the primary path already is that copy, so this only matters
        # for a pinned snapshot, whose compiled dist/ is gitignored and never
        # built: in dev it borrows the missing file from the working copy.
        workspace = os.getenv("WORKING_DIR")
        if workspace:
            # feature_code_path looks like .../src/splent_io/splent_feature_X
            # We need just the feature package name
            feature_name = os.path.basename(self.feature_code_path)
            org_name = os.path.basename(os.path.dirname(self.feature_code_path))
            fallback = os.path.join(
                workspace,
                feature_name,
                "src",
                org_name,
                feature_name,
                "assets",
                subfolder,
                filename,
            )
            if os.path.isfile(fallback):
                logger.debug(
                    "Asset %s/%s of %s is missing from %s; serving it from the "
                    "workspace working copy at %s",
                    subfolder,
                    filename,
                    feature_name,
                    self.feature_code_path,
                    fallback,
                )
                return os.path.realpath(fallback), os.path.realpath(
                    os.path.join(
                        workspace,
                        feature_name,
                        "src",
                        org_name,
                        feature_name,
                        "assets",
                        subfolder,
                    )
                )

        return None, None

    def send_file(self, subfolder, filename):
        # "vendor" is where a feature keeps a third-party library it ships
        # itself. Products run in places where a CDN is a dependency that
        # fails on someone else's bad day, so shipping the file is the
        # policy, and it needs somewhere to live that is neither the
        # feature's own js/ nor its build output. The traversal guard below
        # still applies, so this widens where assets may live and not what
        # may be reached.
        allowed_subfolders = {"js", "css", "dist", "vendor"}
        if subfolder not in allowed_subfolders:
            abort(404)

        # Build inputs and source maps answer as if they were not there,
        # rather than 403, so the route does not confirm what a feature
        # keeps beside its assets.
        if is_build_only(filename):
            abort(404)

        requested_path, base_dir = self._resolve_asset_path(subfolder, filename)

        if not requested_path:
            abort(404)

        # Prevent path traversal: resolved path must stay inside base_dir
        if (
            not requested_path.startswith(base_dir + os.sep)
            and requested_path != base_dir
        ):
            abort(403)

        # Served as bytes with the type guessed from the extension, so a
        # vendored font, image or SVG arrives intact and usable, not decoded
        # as text and labelled text/plain.
        mimetype = mimetypes.guess_type(requested_path)[0] or "application/octet-stream"
        return flask_send_file(requested_path, mimetype=mimetype)
