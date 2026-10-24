"""Typed parameters a feature declares in ``[tool.splent.config_schema]``.

``schema`` reads and checks the declarations and the values, with no app,
for the framework and the CLI alike. ``runtime`` resolves the values at
boot and serves them::

    from splent_framework.params import param

    if param("media", "MEDIA_PUBLIC_GALLERY"):
        ...

and in templates ``{{ param('media', 'MEDIA_PUBLIC_GALLERY') }}``.
"""

from splent_framework.params.runtime import ParamRegistry, param, settings_fields
from splent_framework.params.schema import (
    BINDS,
    MISSING,
    TYPES,
    FeatureParams,
    Param,
    ParamError,
    SchemaError,
    breaking_changes,
    env_text,
    parse_schema,
    read_pyproject,
)

__all__ = [
    "BINDS",
    "MISSING",
    "TYPES",
    "FeatureParams",
    "Param",
    "ParamError",
    "ParamRegistry",
    "SchemaError",
    "breaking_changes",
    "env_text",
    "param",
    "parse_schema",
    "read_pyproject",
    "settings_fields",
]
