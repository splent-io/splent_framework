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

:func:`collapse` is the way back. A command changes the expanded lists as it
does in any product, and what is written is the choice they amount to.
"""

import copy
import difflib
import os
import tomllib

LINE_FILE = "splent.line.toml"
# The list a feature goes in, by the ``env`` the release gives it.
_LISTS = {None: "features", "dev": "features_dev", "prod": "features_prod"}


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
    return with_release(data, read_release(product_dir, data["tool"]["splent"]["line"]))


def with_release(data: dict, release: dict) -> dict:
    """*data*, of a product that follows *release*, with what it gives it."""
    data = copy.deepcopy(data)
    splent = data["tool"]["splent"]
    features = release["features"]

    own = {
        _identity(entry): entry
        for key in _LISTS.values()
        for entry in splent.get(key) or []
    }
    given: dict[str, list[str]] = {key: [] for key in _LISTS.values()}
    for name in selection(release, splent.get("select") or []):
        pin = _pin(features[name])
        if _identity(pin) not in own:
            given[_LISTS[features[name].get("env")]].append(pin)
    for key, pins in given.items():
        if pins or key in splent or key == "features":
            splent[key] = pins + list(splent.get(key) or [])
    splent.setdefault("spl", release["line"]["name"])
    splent.setdefault("spl_model", dict(release.get("model", {})))
    splent["runtime"] = {**release.get("runtime", {}), **splent.get("runtime", {})}
    return data


def _pin(feature: dict) -> str:
    return f"{feature['package']}@{feature['version']}"


def _choice(release: dict, before: list[str], wanted: list[str]) -> list[str]:
    """The shortest ``select`` that gives *wanted*, keeping *before*."""
    features = release["features"]
    select = [name for name in before if name in wanted]
    covered = set(selection(release, select))
    left = [name for name in wanted if name not in covered]
    brought = {n for name in left for n in features[name].get("needs", ())}
    select += [name for name in left if name not in brought]
    return select


def collapse(data: dict, written: dict, product_dir: str) -> dict:
    """*data*, expanded and then changed, as the product should write it."""
    if not follows_a_line(written) or not follows_a_line(data):
        return data
    release = read_release(product_dir, data["tool"]["splent"]["line"])
    return as_choice(data, written, release)


def as_choice(data: dict, written: dict, release: dict) -> dict:
    """:func:`collapse`, with the release at hand.

    *written* is what the pyproject says now, unexpanded. A feature at the
    line's version becomes part of ``select``. Any other version, or a feature
    the line does not have, stays under ``features``.
    """
    data = copy.deepcopy(data)
    splent, was = data["tool"]["splent"], written["tool"]["splent"]
    features = release["features"]
    names = {_identity(f["package"]): name for name, f in features.items()}

    own: dict[str, list[str]] = {key: [] for key in _LISTS.values()}
    at_line = []
    for key in _LISTS.values():
        for entry in splent.get(key) or []:
            name = names.get(_identity(entry))
            if (
                name
                and entry == _pin(features[name])
                and key == _LISTS[features[name].get("env")]
            ):
                at_line.append(name)
            else:
                own[key].append(entry)
    elsewhere = {names.get(_identity(e)) for entries in own.values() for e in entries}
    before = [n for n in splent.get("select") or [] if n in {*at_line, *elsewhere}]
    select = _choice(release, before, before + at_line)
    for name in selection(release, select):
        if name not in at_line and name not in elsewhere:
            holders = [n for n in select if name in features[n].get("needs", ())]
            why = (
                f"{', '.join(holders)} brings it"
                if holders
                else f"every product of {release['line']['name']} has it"
            )
            raise LineError(f"{name} cannot be taken out, {why}.")

    for key, value in {**own, "select": select}.items():
        if value or key in was:
            splent[key] = value
        else:
            splent.pop(key, None)
    for key, given in (
        ("spl", release["line"]["name"]),
        ("spl_model", release.get("model", {})),
    ):
        if key not in was and splent.get(key) == given:
            splent.pop(key, None)
    line_runtime, own_runtime = release.get("runtime", {}), was.get("runtime", {})
    runtime = {
        k: v
        for k, v in splent.get("runtime", {}).items()
        if k in own_runtime or line_runtime.get(k) != v
    }
    if runtime or "runtime" in was:
        splent["runtime"] = runtime
    else:
        splent.pop("runtime", None)
    return data
