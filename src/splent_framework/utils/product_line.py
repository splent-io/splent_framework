"""A product that follows a release of its product line.

Such a product says which release it follows and what it chooses::

    [tool.splent]
    line = "openwiki_spl@1.0.0"
    select = ["skin_lab", "search"]

The release itself, ``splent.line.toml`` next to the pyproject, has every
feature of the line at the version it was tested with, the ones no product can
be without (``always``) and what each one brings (``needs``). ``splent
spl:release`` works both out of the model, so an application starts without
the network and without a solver. The file is the same in every product.

:func:`expand` turns the two lines into what the rest of SPLENT reads:
``features``, ``spl``, ``spl_model`` and ``runtime``. What the product writes
under those keys wins over the line, which is how it works on a feature or
takes a fix before the line does.
"""

import copy
import difflib
import os
import tomllib

LINE_FILE = "splent.line.toml"


class LineError(RuntimeError):
    """The product and its line do not fit together."""


def follows_a_line(data: dict) -> bool:
    return bool(data.get("tool", {}).get("splent", {}).get("line"))


def _identity(entry: str) -> str:
    """The feature an entry names, whatever its host, spelling or version."""
    from splent_framework.utils.pyproject_reader import _feature_identity

    (org, name), _ = _feature_identity(entry)
    return f"{org}/{name}"


def read_release(product_dir: str, wanted: str) -> dict:
    """The release *wanted* (``name@version``), from the product's folder."""
    path = os.path.join(product_dir, LINE_FILE)
    try:
        with open(path, "rb") as f:
            release = tomllib.load(f)
    except FileNotFoundError:
        raise LineError(
            f"The product follows {wanted}, and {path} is missing."
        ) from None
    except tomllib.TOMLDecodeError as e:
        raise LineError(f"Invalid TOML in {path}: {e}") from e
    line = release.get("line", {})
    found = f"{line.get('name')}@{line.get('version')}"
    if found != wanted:
        raise LineError(f"The product follows {wanted}, and {path} is {found}.")
    return release


def selection(release: dict, select: list[str]) -> list[str]:
    """The features of a product that chooses *select*, in the line's order."""
    features = release.get("features", {})
    for name in select:
        if name not in features:
            near = difflib.get_close_matches(name, features, 1)
            hint = f" Did you mean {near[0]}?" if near else ""
            raise LineError(f"{release['line']['name']} has no feature {name}.{hint}")
    chosen = {n for n, f in features.items() if f.get("always")} | set(select)
    for name in tuple(chosen):
        chosen.update(features[name].get("needs", ()))
    return [name for name in features if name in chosen]


def expand(data: dict, product_dir: str) -> dict:
    """*data* with what its line gives it. Unchanged when it follows none."""
    if not follows_a_line(data):
        return data
    data = copy.deepcopy(data)
    splent = data["tool"]["splent"]
    release = read_release(product_dir, splent["line"])
    features = release["features"]

    own = {
        _identity(entry): entry
        for key in ("features", "features_dev", "features_prod")
        for entry in splent.get(key) or []
    }
    pins = [
        f"{features[name]['package']}@{features[name]['version']}"
        for name in selection(release, splent.get("select") or [])
    ]
    splent["features"] = [p for p in pins if _identity(p) not in own] + list(
        splent.get("features") or []
    )
    splent.setdefault("spl", release["line"]["name"])
    splent.setdefault("spl_model", dict(release.get("model", {})))
    splent["runtime"] = {**release.get("runtime", {}), **splent.get("runtime", {})}
    return data
