"""
Find the UVL model a product derives from, on disk only.

The runtime needs the model for one thing: ordering features (and their
migrations) by the UVL constraints. It must never download anything, so this
module only looks at what the workspace already holds, in the same order the
CLI's ``spl_store.find_uvl`` does:

  1. Working copy: ``<workspace>/splent_spl_<name without _spl>/`` (or the
     literal ``splent_spl_<name>/``).
  2. Cache: ``<workspace>/.splent_cache/spls/<name>@<version or DOI slug>/``,
     keyed on the product's pin (``[tool.splent].spl`` plus
     ``[tool.splent.spl_model]``), then any other cached copy of that name.
  3. Legacy product file: ``[tool.splent.uvl].file`` → ``product_dir/uvl/{file}``.

The directory naming is duplicated from the CLI on purpose: the framework runs
inside deployed images where splent_cli is not installed. Keep both in sync.
"""

import logging
import os
import re
import tomllib

from splent_framework.utils.path_utils import PathUtils
from splent_framework.utils.pyproject_reader import PyprojectReader

logger = logging.getLogger(__name__)

WORKING_COPY_PREFIX = "splent_spl_"
CACHE_ROOT_PARTS = (".splent_cache", "spls")
METADATA_FILENAME = "metadata.toml"


# ── paths (mirrors splent_cli.services.spl_store) ─────────────────────────


def working_copy_candidates(workspace: str, name: str) -> list[str]:
    """Directories that may hold the editable copy of *name*, best first."""
    core = name[: -len("_spl")] if name.endswith("_spl") else name
    stripped = f"{WORKING_COPY_PREFIX}{core or name}"
    literal = f"{WORKING_COPY_PREFIX}{name}"
    dirs = [os.path.join(workspace, stripped)]
    if literal != stripped:
        dirs.append(os.path.join(workspace, literal))
    return dirs


def doi_slug(doi: str) -> str:
    """A DOI as a single filesystem-safe path segment."""
    return re.sub(r"[^A-Za-z0-9._-]+", "_", doi.strip()).strip("_")


def cache_dir(
    workspace: str, name: str, version: str | None = None, doi: str | None = None
) -> str:
    """``<name>@<version>``, else ``<name>@<doi slug>``, else ``<name>``."""
    if version:
        leaf = f"{name}@{version}"
    elif doi:
        leaf = f"{name}@{doi_slug(doi)}"
    else:
        leaf = name
    return os.path.join(workspace, *CACHE_ROOT_PARTS, leaf)


def _cached_doi(directory: str) -> str | None:
    """The DOI recorded in a cache directory's metadata.toml, if any."""
    meta = os.path.join(directory, METADATA_FILENAME)
    if not os.path.isfile(meta):
        return None
    try:
        with open(meta, "rb") as f:
            data = tomllib.load(f)
    except (OSError, tomllib.TOMLDecodeError):
        return None
    spl = data.get("spl") if isinstance(data.get("spl"), dict) else {}
    uvl = spl.get("uvl") if isinstance(spl.get("uvl"), dict) else {}
    return str(uvl.get("doi") or "").strip() or None


def cache_candidates(
    workspace: str, name: str, version: str | None = None, doi: str | None = None
) -> list[str]:
    """Cache directories to look in, most specific first.

    A directory whose recorded DOI contradicts the pin is skipped: using it
    would order features by a model the product does not pin.
    """
    dirs = [cache_dir(workspace, name, version)] if version else []
    if doi:
        dirs.append(cache_dir(workspace, name, None, doi))
    dirs.append(cache_dir(workspace, name, None))
    if not version:
        # No version pinned: any cached copy of this SPL will do.
        root = os.path.join(workspace, *CACHE_ROOT_PARTS)
        if os.path.isdir(root):
            for entry in sorted(os.listdir(root)):
                path = os.path.join(root, entry)
                if os.path.isdir(path) and entry.startswith(f"{name}@"):
                    dirs.append(path)

    seen: list[str] = []
    for candidate in dirs:
        if candidate in seen:
            continue
        if doi:
            recorded = _cached_doi(candidate)
            if recorded and recorded != doi:
                continue
        seen.append(candidate)
    return seen


def _model_in(directory: str, name: str, *, any_uvl: bool) -> str | None:
    """``<name>.uvl`` in *directory*, or (if *any_uvl*) the first ``*.uvl``."""
    if not os.path.isdir(directory):
        return None
    exact = os.path.join(directory, f"{name}.uvl")
    if os.path.isfile(exact):
        return exact
    if any_uvl:
        for entry in sorted(os.listdir(directory)):
            path = os.path.join(directory, entry)
            if entry.endswith(".uvl") and os.path.isfile(path):
                return path
    return None


# ── resolution ────────────────────────────────────────────────────────────


def _pin_value(model: dict, key: str) -> str | None:
    raw = model.get(key)
    if raw is None:
        return None
    return str(raw).strip() or None


def find_spl_uvl(
    workspace: str, name: str, *, version: str | None = None, doi: str | None = None
) -> str | None:
    """Path to SPL *name*'s model if it is on disk. Never touches the network."""
    for directory in working_copy_candidates(workspace, name):
        if os.path.isdir(directory):
            # An author may keep the model under the name the UVL mirror knows it by.
            model = _model_in(directory, name, any_uvl=True)
            if model:
                return model
            break

    for directory in cache_candidates(workspace, name, version, doi):
        model = _model_in(directory, name, any_uvl=False)
        if model:
            return model

    return None


def resolve_product_uvl(product_dir: str, workspace: str | None = None) -> str | None:
    """Return the UVL path for the product at *product_dir*, or None.

    The legacy ``[tool.splent.uvl].file`` path is returned even when the file
    is missing, as before: the order resolver then falls back to pyproject
    order on its own.
    """
    try:
        reader = PyprojectReader.for_product(product_dir)
    except (FileNotFoundError, RuntimeError):
        return None

    spl_name = reader.splent_config.get("spl")
    if spl_name and isinstance(spl_name, str):
        model = reader.splent_config.get("spl_model", {})
        if not isinstance(model, dict):
            model = {}
        found = find_spl_uvl(
            workspace if workspace is not None else PathUtils.get_working_dir(),
            spl_name,
            version=_pin_value(model, "version"),
            doi=_pin_value(model, "doi"),
        )
        if found:
            return found

    uvl_cfg = reader.uvl_config
    uvl_file = uvl_cfg.get("file") if isinstance(uvl_cfg, dict) else None
    legacy = os.path.join(product_dir, "uvl", uvl_file) if uvl_file else None

    if spl_name and isinstance(spl_name, str):
        if legacy and os.path.isfile(legacy):
            logger.debug(
                "SPL '%s' not on disk; using the product's copy %s", spl_name, legacy
            )
        else:
            # Runtime survives without the model, but features (and their
            # migrations) then load in pyproject.toml order, which need not
            # respect the UVL constraints. A built image ships neither the
            # SPL working copy nor .splent_cache, so say it at WARNING: the
            # product would otherwise run in a different order than in dev.
            logger.warning(
                "UVL model for SPL '%s' not found; features load in "
                "pyproject.toml order, which may not respect the UVL "
                "constraints. Run 'splent spl:fetch %s', or ship the model "
                "as <product>/uvl/<file> named by [tool.splent.uvl].file.",
                spl_name,
                spl_name,
            )

    return legacy
