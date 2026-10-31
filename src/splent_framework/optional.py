"""A module of a feature the product may not have.

A feature that works with another when the product has it (auth tells
legal which pages stay open, captcha_image asks auth's limiter) cannot
import it with a statement: the contract would list it as a requirement.
Five features looked it up by name with the same lines, each telling "the
feature is not here" apart from "the feature is here and broken"::

    registry = optional_module("splent_io.splent_feature_legal.registry")
    if registry is not None:
        registry.register_gate_exemption("profile.delete_account")

or, for one name of it::

    register = optional_attr(
        "splent_io.splent_feature_legal.registry", "register_gate_exemption"
    )

None when the module, or a package above it, is not installed. A module
that is there and fails while importing (it needs a package nobody
installed) raises, as a broken feature should.
"""

from __future__ import annotations

import importlib


def optional_module(name: str):
    """The module ``name``, or None when its feature is not installed."""
    try:
        return importlib.import_module(name)
    except ModuleNotFoundError as error:
        missing = error.name or ""
        if missing and (name == missing or name.startswith(missing + ".")):
            return None
        raise


def optional_attr(name: str, attr: str, default=None):
    """``attr`` of the module ``name``, or ``default`` without it (an older
    release of the feature that has the module but not the name)."""
    module = optional_module(name)
    return getattr(module, attr, default) if module is not None else default
