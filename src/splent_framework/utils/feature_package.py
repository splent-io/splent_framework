"""The package a feature's code is imported from.

A feature is stored under the organization its reference names
(``features/my_team/splent_feature_x@v1.0.0``), and its code is a package,
``src/<namespace>/<feature>/``. The two are the same word in a feature an
organization wrote. In a fork they are not: ``my-team/splent_feature_x`` still
holds ``src/splent_io/splent_feature_x``, and every import of it, its own and
those of other features, says ``splent_io``. So the namespace is read from the
code and never deduced from the organization.
"""

import glob
import os
import sys

DEFAULT_NAMESPACE = "splent_io"


def source_namespace(feature_dir: str, name: str, expected: str) -> str | None:
    """The namespace of ``name`` in the source tree ``feature_dir``.

    ``expected`` when the feature is there, the only other one that holds it
    otherwise. None when none does, or when several do.
    """
    src_root = os.path.join(feature_dir, "src")
    if os.path.isdir(os.path.join(src_root, expected, name)):
        return expected
    found = {
        os.path.basename(os.path.dirname(path))
        for path in glob.glob(os.path.join(glob.escape(src_root), "*", name))
        if os.path.isdir(path)
    }
    return found.pop() if len(found) == 1 else None


def installed_namespace(name: str, expected: str) -> str | None:
    """The namespace of ``name`` among what can be imported now, or None.

    ``expected`` first, then ``splent_io``, then any other folder on sys.path
    with the package inside.
    """
    roots = [path for path in dict.fromkeys(sys.path) if path and os.path.isdir(path)]
    for namespace in dict.fromkeys((expected, DEFAULT_NAMESPACE)):
        for root in roots:
            if os.path.isfile(os.path.join(root, namespace, name, "__init__.py")):
                return namespace
    for root in roots:
        for path in sorted(
            glob.glob(os.path.join(glob.escape(root), "*", name, "__init__.py"))
        ):
            namespace = os.path.basename(os.path.dirname(os.path.dirname(path)))
            if namespace.isidentifier():
                return namespace
    return None
