import os
from importlib import metadata

from dotenv import load_dotenv

load_dotenv()


def uploads_folder_name():
    return os.getenv("UPLOADS_DIR", "uploads")


def get_app_version():
    """The running product's version.

    A ``.version`` file in WORKING_DIR wins, so a deployment can stamp its own
    tag. Otherwise it is the version of the installed product package, which
    product:release bumps and every image installs.
    """
    version_file_path = os.path.join(os.getenv("WORKING_DIR", ""), ".version")
    try:
        with open(version_file_path) as file:
            return file.readline().strip()
    except FileNotFoundError:
        pass
    product = os.getenv("SPLENT_APP")
    if product:
        try:
            return metadata.version(product)
        except metadata.PackageNotFoundError:
            pass
    return "unknown"


def is_develop():
    return os.getenv("FLASK_ENV") == "development"


def is_production():
    return os.getenv("FLASK_ENV") == "production"
