"""Directories on the import path whose contents are read once.

A product in development puts the src/ of every feature it declares on
sys.path ahead of site-packages, so each import of a library looked in each
of them first. Python's finder checks the directory's modification time on
every lookup, one stat per directory and import, and on a bind mount from
the host that took most of a second of every app build with fifty features.

A feature's src/ holds its org's namespace folder and nothing else, and that
folder holds the feature's package, so what they hold is read once here, and
a name they did not hold then is not looked for in them again. Names they do
hold are found by Python's own finder, as before. Like any new module, one
added to such a directory while the process runs is found after
``importlib.invalidate_caches()``.
"""

from __future__ import annotations

import os
import pkgutil
import sys

_LISTED: set[str] = set()


class _ListedOnce:
    """The path entry finder of a listed directory: Python's own, asked
    only for the names the directory held."""

    def __init__(self, path: str, inner):
        self.path = path
        self._inner = inner
        self._names = self._list()

    def _list(self) -> set[str]:
        try:
            return {entry.partition(".")[0] for entry in os.listdir(self.path)}
        except OSError:
            return set()

    def find_spec(self, fullname, target=None):
        if fullname.rpartition(".")[2] not in self._names:
            return None
        return self._inner.find_spec(fullname, target)

    def invalidate_caches(self) -> None:
        self._names = self._list()
        self._inner.invalidate_caches()

    def iter_modules(self, prefix: str = ""):
        return pkgutil.iter_importer_modules(self._inner, prefix)


def _hook(path: str):
    if path not in _LISTED:
        raise ImportError(path)
    for hook in sys.path_hooks:
        if hook is _hook:
            continue
        try:
            inner = hook(path)
        except ImportError:
            continue
        return _ListedOnce(path, inner)
    raise ImportError(path)


def list_once(path: str) -> None:
    """Read what the directory PATH holds once, when the import system first
    looks in it, and not again for each import."""
    if _hook not in sys.path_hooks:
        sys.path_hooks.insert(0, _hook)
    if path not in _LISTED:
        _LISTED.add(path)
        sys.path_importer_cache.pop(path, None)
