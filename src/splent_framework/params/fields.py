"""The fields a product adds to a form, declared in its configuration:

    [[tool.splent.config.SUBMISSIONS_FIELDS]]
    name = "kind"
    type = "enum"
    label = { es = "Tipo", en = "Kind" }
    choices = { talk = { es = "Charla", en = "Talk" }, stand = "Stand" }
    required = true

A feature takes them with a parameter of type ``fields``. Here is what a
declaration may hold, without Flask: the boot and the CLI check it alike.
What a form does with them is in splent_framework.fields.
"""

import re

FIELD_TYPES = ("text", "long_text", "int", "float", "bool", "date", "enum", "url")
KEYS = ("name", "type", "label", "help", "required", "min", "max", "choices")

_NAME = re.compile(r"[a-z][a-z0-9_]{0,63}")
_CHOICE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
_LANGUAGE = re.compile(r"[a-z]{2,3}([-_][A-Za-z]{2,4})?")


def check_text(value) -> str:
    """What is wrong with a text of the product: a string, or a table with
    one per language. Empty when nothing is."""
    if isinstance(value, str) and value.strip():
        return ""
    if isinstance(value, dict) and value:
        for language, text in value.items():
            if not _LANGUAGE.fullmatch(str(language)):
                return f"{language!r} is not a language"
            if not isinstance(text, str) or not text.strip():
                return f"the text in {language} is empty"
        return ""
    return "it must be a text, or a table with one per language"


def convert_fields(value) -> list[dict]:
    """The declaration, checked. Raises ValueError saying which field and
    what is wrong with it."""
    if not isinstance(value, (list, tuple)):
        raise ValueError("it must be a list of tables, one per field")
    fields, names = [], set()
    for position, field in enumerate(value, 1):
        if not isinstance(field, dict):
            raise ValueError(f"field {position} is not a table")
        problem = _problem(field)
        name = field.get("name")
        if not problem and name in names:
            problem = "there is another field with that name"
        if problem:
            raise ValueError(f"field {position} ({name or 'no name'}): {problem}")
        names.add(name)
        fields.append(dict(field))
    return fields


def _problem(field: dict) -> str:
    unknown = sorted(set(field) - set(KEYS))
    if unknown:
        return f"unknown {', '.join(unknown)} (it takes {', '.join(KEYS)})"
    name, kind = field.get("name"), field.get("type")
    if not isinstance(name, str) or not _NAME.fullmatch(name):
        return "name is written in small letters, digits and underscores"
    if kind not in FIELD_TYPES:
        return f"type is {kind!r}; it must be one of {', '.join(FIELD_TYPES)}"
    if "label" not in field:
        return "it needs a label"
    for text in ("label", "help"):
        if text in field and (wrong := check_text(field[text])):
            return f"{text}: {wrong}"
    if not isinstance(field.get("required", False), bool):
        return "required must be true or false"
    return _limits_problem(field, kind) or _choices_problem(field, kind)


def _limits_problem(field: dict, kind: str) -> str:
    for limit in ("min", "max"):
        if limit not in field:
            continue
        bound = field[limit]
        if kind not in ("int", "float", "text", "long_text"):
            return f"{limit} applies to a number, or to the characters of a text"
        whole = isinstance(bound, int) and not isinstance(bound, bool)
        if not whole and not (kind == "float" and isinstance(bound, float)):
            return f"{limit} must be a number"
    if "min" in field and "max" in field and field["min"] > field["max"]:
        return "min is greater than max"
    return ""


def _choices_problem(field: dict, kind: str) -> str:
    if kind != "enum":
        return "choices applies to an enum" if "choices" in field else ""
    choices = field.get("choices")
    if not isinstance(choices, (list, dict)) or not choices:
        return "an enum needs its choices, a list or a table with their texts"
    for choice in choices:
        if isinstance(choices, list):
            if not isinstance(choice, str) or not choice.strip():
                return "every choice is a text"
        elif not _CHOICE.fullmatch(choice):
            return f"{choice!r} cannot name a choice"
        elif wrong := check_text(choices[choice]):
            return f"choice {choice}: {wrong}"
    if len(set(choices)) != len(choices):
        return "a choice is repeated"
    return ""
