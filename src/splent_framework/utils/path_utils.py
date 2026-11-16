import functools
import os
import tomllib
import importlib.util
from splent_framework.utils.workspace_env import load_workspace_env

from splent_framework.utils.pyproject_reader import normalize_splent_env

load_workspace_env()


def is_splent_dev_mode():
    return os.getenv("SPLENT", "false").lower() in ("true", "1", "yes")


def protected_uploads_dir() -> str:
    """The product's directory for files the app serves behind an access check.

    PROTECTED_UPLOADS_DIR, which the production compose mounts as a named
    volume so its contents survive redeploys, and otherwise the app's
    instance/protected_uploads. Resolve only: creating it here would let an
    unmounted volume look like an empty directory, so writers create the
    folder they write to.
    """
    from flask import current_app, has_app_context

    configured = has_app_context() and current_app.config.get("PROTECTED_UPLOADS_DIR")
    if configured:
        return configured
    if os.getenv("PROTECTED_UPLOADS_DIR"):
        return os.environ["PROTECTED_UPLOADS_DIR"]
    if has_app_context():
        return os.path.join(current_app.instance_path, "protected_uploads")
    raise RuntimeError(
        "PROTECTED_UPLOADS_DIR is not set and there is no app to take the "
        "instance folder from."
    )


def product_folder(default: str | None = None) -> str | None:
    """The folder of the active product in the workspace.

    SPLENT_APP names the product (its package, the one Python imports);
    SPLENT_APP_DIR is the folder it is checked out in, when that is not the
    same, as a repository called uvlhub holding the product uvlhub_splent.
    Without SPLENT_APP_DIR the folder is the product's name, which is what a
    production image always has.

    SPLENT_APP_DIR counts only when it holds the product SPLENT_APP names:
    a SPLENT_APP set for one process (a test, an override) is never sent to
    the folder the workspace .env selected for another product.
    """
    app = os.getenv("SPLENT_APP", "").strip()
    folder = os.getenv("SPLENT_APP_DIR", "").strip()
    if folder and (not app or folder == app or _holds(folder, app)):
        return folder
    return app or folder or default


def _holds(folder: str, app: str) -> bool:
    """Whether WORKING_DIR/<folder> is the product called *app*."""
    return _project_name(os.getenv("WORKING_DIR", ""), folder) == app


@functools.lru_cache(maxsize=32)
def _project_name(working_dir: str, folder: str) -> str | None:
    try:
        with open(os.path.join(working_dir, folder, "pyproject.toml"), "rb") as f:
            return (tomllib.load(f).get("project") or {}).get("name")
    except (OSError, tomllib.TOMLDecodeError):
        return None


class PathUtils:
    @staticmethod
    def get_working_dir():
        return os.getenv("WORKING_DIR", "")

    @staticmethod
    def get_app_base_dir():
        working_dir = PathUtils.get_working_dir()
        return os.path.join(working_dir, product_folder("splent_app"))

    @staticmethod
    def get_app_dir():
        splent_app = os.getenv("SPLENT_APP", "splent_app")
        return os.path.join(PathUtils.get_app_base_dir(), "src", splent_app)

    @staticmethod
    def get_app_env_file():
        docker_dir = os.path.join(PathUtils.get_app_base_dir(), "docker")

        # In production the container is configured through the deploy env_file
        # (``.env.deploy``), which is the single source of truth for prod values
        # such as ``MARIADB_HOSTNAME``. The development ``.env`` is baked into the
        # production image at build time (it points at the *dev* database host),
        # so loading it with ``override=True`` would clobber the correct deploy
        # values that the container already received from its ``env_file``.
        #
        # When running in production, return the ``.env.deploy`` path. It is not
        # baked into the image (it is generated after the build), so callers that
        # guard with ``os.path.exists(...)`` simply skip the load and keep the
        # authoritative process environment untouched. If it ever is present, it
        # carries the correct production values, so loading it is still right.
        # Read the way ConfigManager and the feature lists read it, so
        # SPLENT_ENV=production picks the deploy file as it picks
        # ProductionConfig.
        if normalize_splent_env(os.getenv("SPLENT_ENV")) == "prod":
            return os.path.join(docker_dir, ".env.deploy")

        return os.path.join(docker_dir, ".env")

    @staticmethod
    def get_modules_dir():
        return os.path.join(PathUtils.get_app_dir(), "modules")

    @staticmethod
    def get_migrations_dir():
        return os.path.join(PathUtils.get_app_dir(), "migrations")

    @staticmethod
    def get_env_dir():
        return os.path.join(PathUtils.get_working_dir(), ".env")

    @staticmethod
    def get_app_log_dir():
        return os.path.join(PathUtils.get_working_dir(), "app.log")

    @staticmethod
    def get_uploads_dir():
        from splent_framework.configuration.configuration import uploads_folder_name

        splent_app = os.getenv("SPLENT_APP")
        working_dir = PathUtils.get_working_dir()

        # Checked before either branch: in dev mode an empty name would
        # otherwise resolve to <WORKING_DIR>/uploads, the workspace's own
        # folder, and a caller that clears uploads would clear that.
        if not splent_app:
            raise FileNotFoundError(
                "SPLENT_APP is not set, so the uploads directory cannot be resolved."
            )

        if is_splent_dev_mode():
            return os.path.join(
                working_dir, product_folder(splent_app), uploads_folder_name()
            )

        try:
            package = importlib.util.find_spec(splent_app)
        except (ModuleNotFoundError, ValueError):
            package = None

        if package and package.origin:
            return os.path.join(os.path.dirname(package.origin), uploads_folder_name())

        raise FileNotFoundError(
            f"Could not resolve uploads directory for '{splent_app}'."
        )
