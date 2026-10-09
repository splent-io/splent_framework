"""
Template overrides declared by refiners.

A refiner lists in ``[tool.splent.refinement.overrides] templates`` the paths
of its base it replaces. Only those paths are served from the refiner's
``templates/`` folder, which is found through the refiner's package (its
``__path__``, or the import system's spec before it is imported), not through
a blueprint name. Everything else the refiner ships is resolved the usual
Flask way. The product's own templates always come first. A file the base
also ships cannot hide there (the boot stops on it as an undeclared
template), but any other file follows Flask's blueprint order, so, like any
feature's file, it covers a template of the same path from a feature
registered after it.
"""

from __future__ import annotations

import importlib.util
import os
import sys

from jinja2 import BaseLoader, TemplateNotFound
from jinja2.loaders import split_template_path

from splent_framework.refinement.conflicts import template_files


def package_dirs(import_name: str) -> list[str]:
    """The directories of a package, imported or not. Empty when not found."""
    if not import_name:
        return []
    module = sys.modules.get(import_name)
    if module is not None:
        return [str(p) for p in (getattr(module, "__path__", None) or [])]
    try:
        spec = importlib.util.find_spec(import_name)
    except (ImportError, ValueError):
        return []
    if spec is None or not spec.submodule_search_locations:
        return []
    return [str(p) for p in spec.submodule_search_locations]


def package_import(feature: str, recorded: str = "") -> str:
    """The import name of a feature package.

    ``recorded`` is what the registry holds (``<org>.<feature>``). Older
    entries have none; the feature is then looked up among the imported
    modules as the second component of a package name.
    """
    if recorded:
        return recorded
    for name in list(sys.modules):
        parts = name.split(".")
        if len(parts) == 2 and parts[1] == feature:
            return name
    return ""


def templates_folders(import_name: str) -> list[str]:
    """``templates/`` under each directory of the package that has one."""
    return [
        os.path.join(directory, "templates")
        for directory in package_dirs(import_name)
        if os.path.isdir(os.path.join(directory, "templates"))
    ]


def shipped_templates(import_name: str) -> frozenset[str] | None:
    """Template paths a package ships, or None when it cannot be found."""
    directories = package_dirs(import_name)
    if not directories:
        return None
    found: set[str] = set()
    for directory in directories:
        found |= template_files(os.path.join(directory, "templates"))
    return frozenset(found)


def template_file(import_name: str, path: str) -> str | None:
    """The file that answers ``path`` in a package's templates, if any.

    A path that climbs out of the folder (``..``) answers nothing.
    """
    try:
        pieces = split_template_path(path)
    except TemplateNotFound:
        return None
    for folder in templates_folders(import_name):
        candidate = os.path.join(folder, *pieces)
        if os.path.isfile(candidate):
            return candidate
    return None


def template_key(path: str) -> str:
    """The name Jinja looks a template up by, normalised the way Jinja
    splits it (``./`` and empty parts dropped). Never raises."""
    parts = str(path).replace("\\", "/").split("/")
    return "/".join(p for p in parts if p and p != ".")


class DeclaredTemplateLoader(BaseLoader):
    """Serves exactly the declared override paths, each from its file."""

    def __init__(self, files: dict[str, str]) -> None:
        self._files = {template_key(name): path for name, path in files.items()}

    def get_source(self, environment, template):
        path = self._files.get(template_key(template))
        if path is None:
            raise TemplateNotFound(template)
        try:
            mtime = os.path.getmtime(path)
            with open(path, encoding="utf-8") as f:
                source = f.read()
        except OSError as e:
            raise TemplateNotFound(template) from e

        def uptodate() -> bool:
            try:
                return os.path.getmtime(path) == mtime
            except OSError:
                return False

        return source, path, uptodate

    def list_templates(self) -> list[str]:
        return sorted(self._files)
