import os
import importlib.util
from dotenv import load_dotenv

from splent_framework.utils.pyproject_reader import normalize_splent_env

load_dotenv()


def is_splent_dev_mode():
    return os.getenv("SPLENT", "false").lower() in ("true", "1", "yes")


class PathUtils:
    @staticmethod
    def get_working_dir():
        return os.getenv("WORKING_DIR", "")

    @staticmethod
    def get_app_base_dir():
        working_dir = PathUtils.get_working_dir()
        splent_app = os.getenv("SPLENT_APP", "splent_app")
        return os.path.join(working_dir, splent_app)

    @staticmethod
    def get_app_dir():
        splent_app = os.getenv("SPLENT_APP", "splent_app")
        return os.path.join(PathUtils.get_app_base_dir(), "src", splent_app)

    @staticmethod
    def get_app_env_file():
        working_dir = PathUtils.get_working_dir()
        splent_app = os.getenv("SPLENT_APP", "splent_app")
        docker_dir = os.path.join(working_dir, splent_app, "docker")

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
            return os.path.join(working_dir, splent_app, uploads_folder_name())

        try:
            package = importlib.util.find_spec(splent_app)
        except (ModuleNotFoundError, ValueError):
            package = None

        if package and package.origin:
            return os.path.join(os.path.dirname(package.origin), uploads_folder_name())

        raise FileNotFoundError(
            f"Could not resolve uploads directory for '{splent_app}'."
        )
