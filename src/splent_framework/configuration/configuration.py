import json
import os
import re
import tomllib
from importlib import metadata
from pathlib import Path
from urllib.parse import unquote, urlparse

from splent_framework.utils.workspace_env import load_workspace_env

load_workspace_env()


def uploads_folder_name():
    return os.getenv("UPLOADS_DIR", "uploads")


def get_app_version():
    """The running product's version.

    A ``.version`` file in WORKING_DIR wins, so a deployment can stamp its own
    tag. Otherwise it is the version of the installed product package, which
    product:release bumps and every image installs. For an editable install,
    the product in development, it is the version its checkout's
    pyproject.toml declares (:func:`_installed_version`).
    """
    version_file_path = os.path.join(os.getenv("WORKING_DIR", ""), ".version")
    try:
        with open(version_file_path) as file:
            return file.readline().strip()
    except FileNotFoundError:
        pass
    product = os.getenv("SPLENT_APP")
    if product:
        version = _installed_version(product)
        if version:
            return version
    return "unknown"


def _installed_version(name: str) -> str | None:
    """The version of the distribution NAME this Python runs, None without it.

    An editable install records its version once, when it is installed, and
    the checkout moves on with every release: the version a product showed
    was the one of the day its container was built. For an editable install
    it is therefore the version its checkout's pyproject.toml declares, as
    splent_cli's running_version reads it; for anything else, or a checkout
    that declares none, the version pip recorded.

    Every distribution of that name is asked, since setuptools also leaves
    an egg-info in the checkout's src/, which is on the path ahead of the
    record pip keeps and says nothing of where it was installed from.
    """
    found = list(metadata.distributions(name=name))
    if not found:
        return None
    for dist in found:
        source = _editable_source(dist)
        if source is not None:
            declared = _declared_version(source / "pyproject.toml", name)
            if declared:
                return declared
    return found[0].version


def _editable_source(dist) -> Path | None:
    """The directory an editable install of DIST points at, or None.

    pip records it in the distribution's direct_url.json (PEP 610) as a
    ``file://`` URL with ``dir_info.editable`` set.
    """
    try:
        raw = dist.read_text("direct_url.json")
    except (OSError, UnicodeDecodeError):
        return None
    if not raw:
        return None
    try:
        record = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(record, dict):
        return None
    dir_info = record.get("dir_info")
    if not (isinstance(dir_info, dict) and dir_info.get("editable")):
        return None
    url = urlparse(str(record.get("url") or ""))
    if url.scheme != "file" or not url.path:
        return None
    return Path(unquote(url.path))


def _canonical(name: str) -> str:
    """NAME as PEP 503 compares project names."""
    return re.sub(r"[-_.]+", "-", name).lower()


def _declared_version(pyproject: Path, name: str) -> str | None:
    """``[project].version`` of PYPROJECT when it is the project NAME."""
    try:
        project = tomllib.loads(pyproject.read_text()).get("project", {})
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        return None
    if not isinstance(project, dict) or not project.get("version"):
        return None
    if _canonical(str(project.get("name") or "")) != _canonical(name):
        return None
    return str(project["version"])


def is_develop():
    return os.getenv("FLASK_ENV") == "development"


def is_production():
    return os.getenv("FLASK_ENV") == "production"
