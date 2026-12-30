"""The fields a product adds to the form of a feature.

The product declares them (splent_framework.params.fields) and the feature
says where they go, without knowing which they are:

    declared = current_app.config["SUBMISSIONS_FIELDS"]

    {{ field_inputs(declared, values) }}          in its form
    written = written_fields(declared, request.form)
    values, problems = check_fields(declared, written)
    {{ field_values(declared, item.fields) }}     in its page

``values`` goes as it is to a JSON column. A draft may lack a required
field, so ``check_fields`` only asks for them with ``complete=True``.
"""

from splent_framework.fields.forms import (
    check_fields,
    field_inputs,
    field_rows,
    field_values,
    written_fields,
)

__all__ = [
    "check_fields",
    "field_inputs",
    "field_rows",
    "field_values",
    "written_fields",
]
