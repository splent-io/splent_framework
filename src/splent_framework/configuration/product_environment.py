"""The product's ``[tool.splent.config]``, as the defaults of the environment.

A product decides a feature's key, or one of the framework's (TIMEZONE), in
its own ``[tool.splent.config]``. In development ``product:env --merge``
writes those values into the .env, and ``product:up`` merges again when the
.env predates them. A deployment's .env is written once, from
``deploy/.env.example``, and nothing carried a key the product added later:
the app ran on the feature's default, or the framework's, while the
pyproject in its own image said otherwise.

The first step of the factory puts each key of that table into the process
environment, as the merge writes it, unless a variable of that name is set
already and not blank. The framework's config, every feature's
``inject_config`` and the commands the scheduler starts then read the
product's value. A variable that is set wins, as the deployment's .env
always has.

Left out: a value the environment cannot carry (a table, a list of tables
or of lists), a value holding ``__PRODUCT__`` (the names of a deployment's
containers, which its .env states) and a placeholder for a secret. A key a
feature declares in ``[tool.splent.config_schema]`` is typed by the
parameters (params.runtime), which read the same table and know an
environment value equal to the product's is the product's.
"""

import datetime
import logging
import os
import tomllib

from splent_framework.utils.path_utils import PathUtils

logger = logging.getLogger(__name__)

#: What a deployment's .env states instead of the product's pyproject.
PRODUCT_PLACEHOLDER = "__PRODUCT__"
#: A secret the product declares and never writes (params.schema.PLACEHOLDER).
SECRET_PLACEHOLDER = "<SET>"


def _scalar(value) -> str | None:
    """A TOML scalar as an env file holds it, or None for anything else."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float, str)):
        return str(value)
    if isinstance(value, (datetime.date, datetime.time)):
        return value.isoformat()
    return None


def env_text(value) -> str | None:
    """``value`` as the environment carries it, or None when it cannot:
    a list of scalars comma separated, as ``product:env`` writes it."""
    text = _scalar(value)
    if text is not None:
        return text
    if isinstance(value, list):
        items = [_scalar(item) for item in value]
        if all(item is not None and "," not in item for item in items):
            return ",".join(items)
    return None


def product_config(product_dir: str | None = None) -> dict:
    """The ``[tool.splent.config]`` of the product, or {} without one."""
    folder = product_dir or PathUtils.get_app_base_dir()
    try:
        with open(os.path.join(folder, "pyproject.toml"), "rb") as handle:
            data = tomllib.load(handle)
    except (OSError, tomllib.TOMLDecodeError):
        return {}
    declared = data.get("tool", {}).get("splent", {}).get("config", {})
    return declared if isinstance(declared, dict) else {}


def apply_product_config(product_dir: str | None = None) -> list[str]:
    """Put the product's ``[tool.splent.config]`` into the environment,
    under any variable already set. Answers the keys it put there."""
    applied = []
    for key, value in product_config(product_dir).items():
        if (os.environ.get(key) or "").strip():
            continue
        text = env_text(value)
        if text is None or PRODUCT_PLACEHOLDER in text or text == SECRET_PLACEHOLDER:
            continue
        os.environ[key] = text
        applied.append(key)
    if applied:
        logger.info(
            "The product's [tool.splent.config] set %d variable(s) the "
            "environment left out: %s",
            len(applied),
            ", ".join(sorted(applied)),
        )
    return applied
