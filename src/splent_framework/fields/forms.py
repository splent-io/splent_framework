from __future__ import annotations

import datetime
import math
import re

from flask_babel import format_date, format_decimal
from flask_babel import gettext as _
from markupsafe import Markup

from splent_framework.i18n import localized

#: Before the name of a field in a form, so none takes the place of one of
#: the feature's own.
PREFIX = "field_"
#: Most characters of a text that does not say.
LENGTHS = {"text": 255, "long_text": 5000, "url": 2000}

_INT = re.compile(r"[+-]?[0-9]{1,15}")
_URL = re.compile(r"https?://[^\s/]+\S*", re.IGNORECASE)


def written_fields(declared, form) -> dict:
    """What was written in each field of a form, as it came."""
    return {f["name"]: form.get(PREFIX + f["name"], "") for f in declared}


def check_fields(declared, written, complete: bool = False) -> tuple[dict, list]:
    """The values, typed and ready for a JSON column, and what is wrong.

    ``written`` holds what came from a form, or values this gave before: the
    declaration may have changed since. An empty field is left out.
    """
    values, problems = {}, []
    for field in declared:
        name, label = field["name"], localized(field["label"])
        value = _clean(field, written.get(name))
        if value in (None, ""):
            if complete and field.get("required"):
                problems.append(_("%(field)s is missing.", field=label))
            continue
        try:
            values[name] = _typed(field, value)
        except _Wrong as wrong:
            problems.append(f"{label}: {wrong}")
            continue
        if values[name] is False and complete and field.get("required"):
            problems.append(_("%(field)s has to be ticked.", field=label))
    return values, problems


class _Wrong(ValueError):
    pass


def _clean(field, value):
    if field["type"] == "bool":
        return value is True or str(value or "").lower() in ("1", "true", "on", "yes")
    if isinstance(value, str):
        value = value.replace("\r\n", "\n").strip()
        return " ".join(value.split()) if field["type"] == "text" else value
    return value


def _typed(field, value):
    kind = field["type"]
    if kind == "bool":
        return value
    if kind in ("int", "float"):
        return _number(field, kind, value)
    value = str(value)
    if kind == "date":
        try:
            return datetime.date.fromisoformat(value).isoformat()
        except ValueError:
            raise _Wrong(_("it is not a date.")) from None
    if kind == "enum":
        if value not in field["choices"]:
            raise _Wrong(_("choose one of the list."))
        return value
    if kind == "url" and not _URL.fullmatch(value):
        raise _Wrong(_("it is not a web address."))
    most, least = field.get("max", LENGTHS[kind]), field.get("min", 0)
    if len(value) > most:
        raise _Wrong(_("%(count)s characters at most.", count=most))
    if len(value) < least:
        raise _Wrong(_("%(count)s characters at least.", count=least))
    return value


def _number(field, kind, value):
    text = str(value).replace(",", ".")
    if kind == "int":
        if not _INT.fullmatch(text):
            raise _Wrong(_("it is not a whole number."))
        number = int(text)
    else:
        try:
            number = float(text)
        except ValueError:
            number = math.nan
        if not math.isfinite(number):
            raise _Wrong(_("it is not a number."))
    if "min" in field and number < field["min"]:
        raise _Wrong(_("%(number)s at least.", number=_shown_number(field["min"])))
    if "max" in field and number > field["max"]:
        raise _Wrong(_("%(number)s at most.", number=_shown_number(field["max"])))
    return number


# -- in a page ----------------------------------------------------------------


def field_rows(declared, values) -> list[tuple]:
    """Each field with a value, as ``(label, value)``, in the order declared.

    One the product no longer declares comes last under its name, since what
    somebody wrote is still there.
    """
    values = dict(values or {})
    rows = []
    for field in declared:
        if field["name"] in values:
            value = _shown(field, values.pop(field["name"]))
            rows.append((localized(field["label"]), value))
    rows += [(name, _shown({"type": "text"}, value)) for name, value in values.items()]
    return rows


def _shown(field, value):
    kind = field["type"]
    if isinstance(value, bool):
        return _("Yes") if value else _("No")
    if kind in ("int", "float") and isinstance(value, (int, float)):
        return _shown_number(value)
    if kind == "date":
        try:
            return format_date(datetime.date.fromisoformat(str(value)), "long")
        except ValueError:
            return str(value)
    if kind == "enum":
        return _choice_text(field["choices"], value)
    if kind == "url" and _URL.fullmatch(str(value)):
        return Markup('<a href="{0}" rel="noopener nofollow">{0}</a>').format(value)
    if kind == "long_text":
        return Markup('<span style="white-space: pre-line">{}</span>').format(value)
    return str(value)


def _shown_number(value) -> str:
    return format_decimal(value)


def _choice_text(choices, value) -> str:
    if isinstance(choices, dict) and value in choices:
        return localized(choices[value])
    return str(value)


def field_values(declared, values) -> Markup:
    """The fields that have a value, for a page. Nothing without any."""
    rows = Markup("").join(
        Markup(
            '<dt class="col-sm-4 col-lg-3">{}</dt>'
            '<dd class="col-sm-8 col-lg-9 text-break">{}</dd>'
        ).format(label, value)
        for label, value in field_rows(declared, values)
    )
    return Markup('<dl class="row mb-4">{}</dl>').format(rows) if rows else Markup("")


def field_inputs(declared, values=None) -> Markup:
    """The inputs of the fields, for inside a form. ``values`` is what they
    hold: the ones kept, or what was written when something was wrong."""
    values = values or {}
    return Markup("").join(_input(f, values.get(f["name"])) for f in declared)


def _input(field, value) -> Markup:
    kind, name = field["type"], PREFIX + field["name"]
    id = name.replace("_", "-")
    label, about = localized(field["label"]), localized(field.get("help") or "")
    attrs = Markup('class="{}" id="{}" name="{}"').format(
        {"enum": "form-select", "bool": "form-check-input"}.get(kind, "form-control"),
        id,
        name,
    )
    if about:
        attrs += Markup(' aria-describedby="{}-help"').format(id)
        about = Markup('<div class="form-text" id="{}-help">{}</div>').format(id, about)
    if kind == "bool":
        ticked = Markup(" checked") if _clean(field, value) else ""
        return Markup(
            '<div class="form-check mb-3"><input type="checkbox" value="1" {}{}>'
            '<label class="form-check-label" for="{}">{}</label>{}</div>'
        ).format(attrs, ticked, id, label, about)
    return Markup(
        '<div class="mb-3"><label class="form-label" for="{}">{}</label>{}{}</div>'
    ).format(id, label, _control(field, "" if value is None else value, attrs), about)


def _control(field, value, attrs) -> Markup:
    kind = field["type"]
    if kind == "enum":
        options = Markup('<option value="">{}</option>').format(_("Choose one"))
        for choice in field["choices"]:
            options += Markup('<option value="{}"{}>{}</option>').format(
                choice,
                Markup(" selected") if choice == value else "",
                _choice_text(field["choices"], choice),
            )
        return Markup("<select {}>{}</select>").format(attrs, options)
    if kind in LENGTHS:
        attrs += Markup(' maxlength="{}"').format(field.get("max", LENGTHS[kind]))
    if kind == "long_text":
        # The first line break after the tag is not part of the text.
        return Markup('<textarea rows="5" {}>\n{}</textarea>').format(attrs, value)
    if kind in ("int", "float"):
        for limit in ("min", "max"):
            if limit in field:
                attrs += Markup(' {}="{}"').format(limit, field[limit])
        attrs += Markup(' step="{}"').format("1" if kind == "int" else "any")
    type_ = {"int": "number", "float": "number", "date": "date", "url": "url"}
    return Markup('<input type="{}" {} value="{}">').format(
        type_.get(kind, "text"), attrs, value
    )
