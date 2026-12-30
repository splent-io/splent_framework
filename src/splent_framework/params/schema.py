# splent_framework/params/schema.py
#
# The typed parameters a feature declares, read from its pyproject.toml
# without building an app.
#
# A feature lists the settings it reads, with their defaults, under
# [tool.splent.config]. That table says nothing about what a value may be,
# so a product that wrote MEDIA_MAX_UPLOAD_SIZE = "20Q" found out from a
# feature that quietly kept its default. The schema is a sibling table, one
# entry per key, and the values stay where they were:
#
#     [tool.splent.config]
#     MEDIA_MAX_UPLOAD_SIZE = "100M"
#
#     [tool.splent.config_schema]
#     MEDIA_MAX_UPLOAD_SIZE = { type = "size", bind = "deploy" }
#
# The framework resolves and checks the values at boot (params/runtime.py),
# and the CLI checks a product's values against the same declarations in
# product:validate, writes them to the environment in product:env and copies
# them to splent.contracts.json in product:build. Both read them through
# this module, which needs neither Flask nor an app.
#
# A feature without the table behaves exactly as before: nothing here is
# asked about it.

import json
import re
from dataclasses import dataclass, field

from splent_framework.params.fields import convert_fields

#: Every type a parameter may have. ``text`` is a string a reader sees, so a
#: product may write it per language (``es:Hola|en:Hello``, see
#: splent_framework.i18n). ``secret`` is a string that never leaves the
#: deployment's environment. ``fields`` are the fields the product adds to
#: a form (params/fields.py).
TYPES = (
    "bool",
    "int",
    "float",
    "str",
    "enum",
    "list",
    "map",
    "url",
    "template",
    "endpoint",
    "size",
    "secret",
    "text",
    "fields",
)

#: When a value is decided. ``derivation``: the product decides it when it
#: picks its features, in its [tool.splent.config], and an environment that
#: changes it is drift. ``deploy``: the deployment decides it in its .env.
#: ``runtime``: an administrator may change it in the settings panel.
BINDS = ("derivation", "deploy", "runtime")

#: What the items of a list and the values of a map may be.
ITEM_TYPES = ("str", "int", "float", "bool", "url")

#: What a parameter has to do with the server in front of the app, by type.
#: One feature asks and another gives, in the same words, so neither names
#: the other (splent_framework.front). ``request_size``: a request has to fit
#: this size. ``request_limit``: the largest request the server takes, which
#: the CLI fills with the largest of those. ``long_request`` and
#: ``guarded_form``: the list the CLI fills with the paths of the views
#: marked so.
FRONT = {
    "size": ("request_size", "request_limit"),
    "list": ("long_request", "guarded_form"),
}

#: The fields an entry of [tool.splent.config_schema] may carry.
FIELDS = (
    "type",
    "default",
    "choices",
    "min",
    "max",
    "pattern",
    "required",
    "bind",
    "uvl",
    "front",
    "label",
    "help",
    "items",
)

#: What a feature's [tool.splent.config] holds for a value only the
#: deployment can supply. Before the schema it was the only way to say a key
#: is required; it now means "no default".
PLACEHOLDER = "<SET>"

#: The words an .env file uses for yes and no, as the framework's
#: default_config and the settings panel read them.
TRUE_WORDS = frozenset({"1", "true", "yes", "on"})
FALSE_WORDS = frozenset({"0", "false", "no", "off"})

_KEY = re.compile(r"[A-Z][A-Z0-9_]*")
_ENDPOINT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*")
_SIZE_UNITS = {"": 1, "B": 1, "K": 1024, "KB": 1024, "M": 1024**2, "MB": 1024**2}
_SIZE_UNITS.update({"G": 1024**3, "GB": 1024**3})

_NUMERIC = ("int", "float", "size")
_TEXTUAL = ("str", "enum", "url", "template", "endpoint", "secret", "text")


class _Missing:
    def __repr__(self):
        return "MISSING"

    def __bool__(self):
        return False


#: A parameter that has no default, or a layer that holds no value for it.
MISSING = _Missing()


class SchemaError(ValueError):
    """A declaration in [tool.splent.config_schema] that cannot be used."""


class ParamError(ValueError):
    """A value a parameter does not accept. The message says what was
    expected and what came instead."""


def short_name(feature: str) -> str:
    """``media`` for ``splent_feature_media`` or ``splent_io.splent_feature_media``."""
    return feature.rsplit(".", 1)[-1].removeprefix("splent_feature_")


@dataclass(frozen=True)
class Param:
    """One declared parameter of a feature."""

    feature: str  # the package name, splent_feature_media
    key: str
    type: str
    default: object = MISSING
    choices: tuple = ()
    min: object = None
    max: object = None
    pattern: str | None = None
    required: bool = False
    bind: str = "derivation"
    uvl: bool = False
    front: str = ""
    label: str = ""
    help: str = ""
    items: str = "str"
    _regex: object = field(default=None, repr=False, compare=False)

    @property
    def secret(self) -> bool:
        return self.type == "secret"

    @property
    def short(self) -> str:
        return short_name(self.feature)

    def expected(self) -> str:
        """What this parameter accepts, as a message says it."""
        if self.type == "enum":
            return "one of " + ", ".join(self.choices)
        if self.type == "list":
            text = f"a list of {_ITEM_WORDS[self.items]}"
            if self.choices:
                text += " among " + ", ".join(self.choices)
            return text
        if self.type == "map":
            return f"a table of {_ITEM_WORDS[self.items]}"
        text = _TYPE_WORDS[self.type]
        if self.min is not None and self.max is not None:
            text += f" from {self.min} to {self.max}"
        elif self.min is not None:
            text += f" of at least {self.min}"
        elif self.max is not None:
            text += f" of at most {self.max}"
        if self.pattern:
            text += f" matching {self.pattern}"
        return text

    def convert(self, value):
        """``value`` as this parameter's type, checked against its range,
        choices and pattern.

        ``value`` is what TOML gives (a bool, a number, a list, a table) or
        what the environment carries, which is always a string: ``true``,
        ``20M``, ``signup,login`` or a JSON array or object. Raises
        ParamError naming what was expected and what came.

        A size is a number of bytes, or None for no limit (``0``, ``none``,
        ``unlimited``), which is how the framework reads MAX_CONTENT_LENGTH.
        """
        if value is None:
            return None
        if self.type == "list":
            return self._convert_list(value)
        if self.type == "map":
            return self._convert_map(value)
        if self.type == "fields":
            return self._convert_fields(value)
        return self._convert_scalar(self.type, value)

    def as_dict(self) -> dict:
        """The declaration as JSON, with its default filled in.

        This is what product:build writes to splent.contracts.json, where a
        built image reads the schema of features whose pyproject.toml it does
        not ship. A secret's default is left out: a credential never goes to
        a file that is committed or baked into an image.
        """
        out = {"type": self.type, "bind": self.bind}
        if self.default is not MISSING and not self.secret:
            out["default"] = self.default
        for name in ("min", "max", "pattern", "label", "help"):
            value = getattr(self, name)
            if value not in (None, ""):
                out[name] = value
        if self.choices:
            out["choices"] = list(self.choices)
        if self.required:
            out["required"] = True
        if self.uvl:
            out["uvl"] = True
        if self.front:
            out["front"] = self.front
        if self.type in ("list", "map") and self.items != "str":
            out["items"] = self.items
        return out

    # -- conversion -----------------------------------------------------

    def _fail(self, value, reason: str = "") -> ParamError:
        got = repr(value) if not self.secret else "a value"
        detail = f" ({reason})" if reason else ""
        return ParamError(f"expected {self.expected()}, got {got}{detail}")

    def _convert_scalar(self, kind: str, value):
        if kind == "bool":
            if isinstance(value, bool):
                return value
            if isinstance(value, str):
                word = value.strip().lower()
                if word in TRUE_WORDS:
                    return True
                if word in FALSE_WORDS:
                    return False
            raise self._fail(value)
        if kind in ("int", "float"):
            number = self._number(kind, value)
            self._check_range(number, value)
            return number
        if kind == "size":
            size = self._size(value)
            if size is not None:
                self._check_range(size, value)
            return size
        if not isinstance(value, str):
            raise self._fail(value)
        if kind == "enum" and value not in self.choices:
            raise self._fail(value)
        if kind == "url" and value and not _is_url(value):
            raise self._fail(value, "an http or https address, or a path from /")
        if kind == "endpoint" and value and not _ENDPOINT.fullmatch(value):
            raise self._fail(value, "an endpoint is blueprint.view")
        if kind == "template" and value and not _is_template_path(value):
            raise self._fail(value, "a path under templates/, without .. or /")
        if self._regex is not None and value and not self._regex.fullmatch(value):
            raise self._fail(value)
        return value

    def _number(self, kind: str, value):
        if isinstance(value, bool):
            raise self._fail(value)
        if kind == "int":
            if isinstance(value, int):
                return value
            if isinstance(value, str):
                try:
                    return int(value.strip())
                except ValueError:
                    pass
            raise self._fail(value)
        if isinstance(value, (int, float)):
            return float(value)
        if isinstance(value, str):
            try:
                return float(value.strip())
            except ValueError:
                pass
        raise self._fail(value)

    def _size(self, value):
        try:
            return parse_size(value)
        except ValueError:
            raise self._fail(value) from None

    def _check_range(self, number, value) -> None:
        low = _bound(self, self.min)
        high = _bound(self, self.max)
        if (low is not None and number < low) or (high is not None and number > high):
            raise self._fail(value)

    def _item(self, value):
        if self.items == "str" and not isinstance(value, str):
            raise self._fail(value, "every item is a string")
        item = self._convert_scalar(self.items, value)
        if self.choices and item not in self.choices:
            raise self._fail(value, "not among the choices")
        return item

    def _convert_list(self, value):
        if isinstance(value, str):
            text = value.strip()
            if text.startswith("["):
                try:
                    value = json.loads(text)
                except ValueError:
                    raise self._fail(value, "not a JSON array") from None
            else:
                value = [part.strip() for part in text.split(",") if part.strip()]
        if not isinstance(value, (list, tuple)):
            raise self._fail(value)
        return [self._item(item) for item in value]

    def _convert_fields(self, value):
        if isinstance(value, str):
            try:
                value = json.loads(value.strip() or "[]")
            except ValueError:
                raise self._fail(value, "not a JSON array") from None
        try:
            return convert_fields(value)
        except ValueError as e:
            raise ParamError(str(e)) from None

    def _convert_map(self, value):
        if isinstance(value, str):
            text = value.strip()
            if not text:
                return {}
            try:
                value = json.loads(text)
            except ValueError:
                raise self._fail(value, "not a JSON object") from None
        if not isinstance(value, dict):
            raise self._fail(value)
        return {str(k): self._item(v) for k, v in value.items()}


_TYPE_WORDS = {
    "bool": "true or false",
    "int": "a whole number",
    "float": "a number",
    "str": "a string",
    "url": "an address (http, https, or a path from /)",
    "template": "a template path",
    "endpoint": "an endpoint (blueprint.view)",
    "size": "a size (100M, 1G or a number of bytes)",
    "secret": "a string",
    "text": "a string",
    "fields": "a list of fields",
}
_ITEM_WORDS = {
    "str": "strings",
    "int": "whole numbers",
    "float": "numbers",
    "bool": "true or false",
    "url": "addresses",
}


def _bound(param: Param, bound):
    if bound is None:
        return None
    if param.type == "size":
        return parse_size(bound) or 0
    return bound


def _is_url(value: str) -> bool:
    if value.startswith("/") and not value.startswith("//"):
        return True
    scheme, sep, rest = value.partition("://")
    return bool(sep) and scheme.lower() in ("http", "https") and bool(rest.strip("/"))


def _is_template_path(value: str) -> bool:
    return not value.startswith("/") and ".." not in value.split("/")


def parse_size(raw) -> int | None:
    """A size in bytes from ``16777216``, ``16M`` or ``16 MB``; None for no
    limit (``0``, ``none``, ``unlimited``). Raises ValueError otherwise.

    The rule of the framework's MAX_CONTENT_LENGTH (default_config.parse_size),
    kept here so this module imports nothing that needs a configured app.
    """
    if raw is None:
        return None
    if isinstance(raw, bool):
        raise ValueError(f"{raw!r} is not a size")
    if isinstance(raw, int):
        if raw < 0:
            raise ValueError(f"{raw!r} is not a size")
        return raw or None
    if not isinstance(raw, str):
        raise ValueError(f"{raw!r} is not a size")
    text = raw.strip().upper().replace(" ", "")
    if text in ("0", "NONE", "UNLIMITED"):
        return None
    number = text.rstrip("KMGB")
    unit = text[len(number) :]
    if not number.isdigit() or unit not in _SIZE_UNITS:
        raise ValueError(f"{raw!r} is not a size such as 16777216, 16M or 16MB")
    return int(number) * _SIZE_UNITS[unit] or None


# -- reading a declaration -----------------------------------------------


@dataclass
class FeatureParams:
    """What a feature declares: its parameters and the problems found in
    the declaration. ``declared`` is False for a feature with no schema."""

    feature: str
    params: dict = field(default_factory=dict)
    errors: list = field(default_factory=list)
    declared: bool = False

    def get(self, key: str) -> Param | None:
        return self.params.get(key)


def parse_schema(feature: str, schema_raw, config_raw=None) -> FeatureParams:
    """The parameters ``feature`` declares in ``schema_raw``, its
    [tool.splent.config_schema] table.

    ``config_raw`` is the feature's [tool.splent.config], where a key without
    a ``default`` of its own takes it from. Every problem with the
    declaration is collected in ``errors``, each naming the key, and the key
    is left out of ``params``.
    """
    result = FeatureParams(feature=feature, declared=schema_raw is not None)
    if schema_raw is None:
        return result
    if not isinstance(schema_raw, dict):
        result.errors.append(
            "[tool.splent.config_schema] must be a table, one entry per key"
        )
        return result
    config = config_raw if isinstance(config_raw, dict) else {}
    for key, entry in schema_raw.items():
        try:
            result.params[key] = _parse_entry(feature, key, entry, config)
        except SchemaError as e:
            result.errors.append(f"{key}: {e}")
    return result


def read_pyproject(feature: str, data: dict) -> FeatureParams:
    """:func:`parse_schema` on a pyproject.toml already loaded with tomllib."""
    splent = data.get("tool", {}).get("splent", {}) if isinstance(data, dict) else {}
    if not isinstance(splent, dict):
        splent = {}
    return parse_schema(feature, splent.get("config_schema"), splent.get("config"))


def _parse_entry(feature: str, key: str, entry, config: dict) -> Param:
    if not _KEY.fullmatch(key):
        raise SchemaError("a key is written in capitals, digits and underscores")
    if not isinstance(entry, dict):
        raise SchemaError('must be a table, such as { type = "bool" }')
    unknown = sorted(set(entry) - set(FIELDS))
    if unknown:
        raise SchemaError(
            f"unknown field {', '.join(unknown)} (the fields are {', '.join(FIELDS)})"
        )

    kind = entry.get("type")
    if kind not in TYPES:
        raise SchemaError(
            f"type is {kind!r}; it must be one of {', '.join(TYPES)}"
            if kind is not None
            else f"type is missing; it must be one of {', '.join(TYPES)}"
        )
    bind = entry.get("bind", "deploy" if kind == "secret" else "derivation")
    if bind not in BINDS:
        raise SchemaError(f"bind is {bind!r}; it must be one of {', '.join(BINDS)}")
    if kind == "secret" and bind == "runtime":
        raise SchemaError(
            "a secret cannot be bound at runtime: the settings panel would show it"
        )
    if kind == "fields" and bind == "runtime":
        raise SchemaError("fields cannot be bound at runtime: no panel writes them")

    items = entry.get("items", "str")
    if "items" in entry and kind not in ("list", "map"):
        raise SchemaError("items applies to a list or a map")
    if items not in ITEM_TYPES:
        raise SchemaError(
            f"items is {items!r}; it must be one of {', '.join(ITEM_TYPES)}"
        )

    choices = entry.get("choices", ())
    if "choices" in entry:
        if kind not in ("enum", "list"):
            raise SchemaError("choices applies to an enum or a list")
        if not isinstance(choices, list) or not choices:
            raise SchemaError("choices must be a non-empty list")
        if kind == "enum" or items == "str":
            if not all(isinstance(c, str) for c in choices):
                raise SchemaError("choices must be strings")
    elif kind == "enum":
        raise SchemaError("an enum needs its choices")

    for bound in ("min", "max"):
        if bound in entry:
            if kind not in _NUMERIC:
                raise SchemaError(f"{bound} applies to an int, a float or a size")
            _check_bound(kind, bound, entry[bound])
    low, high = entry.get("min"), entry.get("max")
    if low is not None and high is not None:
        if kind == "size":
            low, high = parse_size(low) or 0, parse_size(high) or 0
        if low > high:
            raise SchemaError("min is greater than max")

    pattern = entry.get("pattern")
    regex = None
    if pattern is not None:
        if kind not in _TEXTUAL and not (kind == "list" and items == "str"):
            raise SchemaError("pattern applies to a string or a list of strings")
        if not isinstance(pattern, str):
            raise SchemaError("pattern must be a string")
        try:
            regex = re.compile(pattern)
        except re.error as e:
            raise SchemaError(f"pattern does not compile: {e}") from None

    for flag in ("required", "uvl"):
        if flag in entry and not isinstance(entry[flag], bool):
            raise SchemaError(f"{flag} must be true or false")
    uvl = entry.get("uvl", False)
    # A list without choices selects one node, the one that stands for it,
    # whenever it is not empty (hubfile's HUBFILE_FILE_EXTENSIONS, a hub of
    # files of any kind); one with choices selects a node per choice. An int
    # or a size is an Integer node, which the rules of the model compare.
    if uvl and kind not in ("bool", "enum", "list", "int", "size"):
        raise SchemaError(
            "uvl applies to a bool, an enum, a list, an int or a size, the "
            "values a feature model has"
        )
    front = entry.get("front", "")
    if "front" in entry and front not in FRONT.get(kind, ()):
        raise SchemaError(
            f"front is {front!r}; it applies to a size ({', '.join(FRONT['size'])}) "
            f"or a list ({', '.join(FRONT['list'])})"
        )
    for text in ("label", "help"):
        if text in entry and not isinstance(entry[text], str):
            raise SchemaError(f"{text} must be a string")

    required = entry.get("required", False)
    param = Param(
        feature=feature,
        key=key,
        type=kind,
        choices=tuple(choices),
        min=entry.get("min"),
        max=entry.get("max"),
        pattern=pattern,
        required=required,
        bind=bind,
        uvl=uvl,
        front=front,
        label=entry.get("label", ""),
        help=entry.get("help", ""),
        items=items,
        _regex=regex,
    )

    raw_default = entry["default"] if "default" in entry else config.get(key, MISSING)
    if raw_default is MISSING or raw_default == PLACEHOLDER:
        return param
    if required and raw_default == "":
        return param
    if required:
        raise SchemaError(
            "a required key has no default; leave the value out, or write "
            f'"{PLACEHOLDER}" in [tool.splent.config]'
        )
    if kind == "secret" and raw_default != "":
        raise SchemaError(
            "a secret has no default in a committed file; leave it empty and "
            "let the deployment's .env set it"
        )
    where = "default" if "default" in entry else "the value in [tool.splent.config]"
    try:
        default = param.convert(raw_default)
    except ParamError as e:
        raise SchemaError(f"{where}: {e}") from None
    return _with_default(param, default)


def _with_default(param: Param, default) -> Param:
    values = {name: getattr(param, name) for name in param.__dataclass_fields__}
    values["default"] = default
    return Param(**values)


def _check_bound(kind: str, name: str, value) -> None:
    if kind == "size":
        try:
            parse_size(value)
        except ValueError:
            raise SchemaError(f"{name} must be a size such as 100M") from None
        return
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise SchemaError(f"{name} must be a number")
    if kind == "int" and not isinstance(value, int):
        raise SchemaError(f"{name} must be a whole number")


# -- the environment -----------------------------------------------------


def env_text(param: Param, value) -> str:
    """``value``, as written in a pyproject, as the string the environment
    carries for ``param``, which :meth:`Param.convert` reads back.

    A list of scalars stays comma separated, as an .env has always held
    one, unless an item has a comma in it: then it is a JSON array. A map is
    a JSON object. Raises ParamError for a value the parameter does not
    accept, so nothing is written that the app would refuse at boot.
    """
    typed = param.convert(value)
    if typed is None:
        return "" if param.type != "size" else "0"
    if param.type == "list":
        items = [_scalar_text(item) for item in typed]
        if any("," in item for item in items):
            return json.dumps(typed, ensure_ascii=False)
        return ",".join(items)
    if param.type in ("map", "fields"):
        return json.dumps(typed, ensure_ascii=False)
    if param.type == "size" and isinstance(value, str):
        # As written: 20M reads better in a .env than 20971520.
        return value.strip()
    return _scalar_text(typed)


def _scalar_text(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


# -- compatibility -------------------------------------------------------


def breaking_changes(old: dict, new: dict) -> list[str]:
    """What a product that worked with the parameters ``old`` declares may
    find broken under ``new``: a key removed, a type changed, choices or a
    range narrowed, a pattern added or changed, a key that became required.

    ``old`` and ``new`` map keys to Param. A release with any of these
    changes is a new major version (feature:release refuses less).
    """
    changes = []
    for key in sorted(old):
        before = old[key]
        after = new.get(key)
        if after is None:
            changes.append(f"{key} was removed")
            continue
        if before.type != after.type:
            changes.append(f"{key} changed type from {before.type} to {after.type}")
            continue
        if before.type in ("list", "map") and before.items != after.items:
            changes.append(
                f"{key} changed its items from {before.items} to {after.items}"
            )
        dropped = [c for c in before.choices if c not in after.choices]
        if dropped and after.choices:
            changes.append(f"{key} no longer accepts {', '.join(dropped)}")
        elif after.choices and not before.choices:
            changes.append(f"{key} now accepts only {', '.join(after.choices)}")
        if _narrower(before, after, "min", lambda a, b: b > a):
            changes.append(f"{key} raised its min from {before.min} to {after.min}")
        if _narrower(before, after, "max", lambda a, b: b < a):
            changes.append(f"{key} lowered its max from {before.max} to {after.max}")
        if after.pattern and after.pattern != before.pattern:
            changes.append(f"{key} now has to match {after.pattern}")
        if after.required and not before.required:
            changes.append(f"{key} became required")
    return changes


def _narrower(before: Param, after: Param, name: str, tighter) -> bool:
    new = _bound(after, getattr(after, name))
    if new is None:
        return False
    old = _bound(before, getattr(before, name))
    return old is None or tighter(old, new)
