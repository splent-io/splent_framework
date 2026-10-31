# splent_framework/icons/__init__.py
#
# Icons drawn by the server, as inline SVG, from an icon library a feature
# installs with npm.
#
# The framework draws icons and brings none. A shell feature (the theme, the
# hub's shell) installs a library in its frontend/ (lucide-static,
# simple-icons) and its build writes each set as one JSON file in its
# assets/dist/: {"name": "<inner SVG markup>", ...}, aliases included. At
# init it registers the file:
#
#     register_icon_set(app, "lucide", path, attrs=LUCIDE_ATTRS, default=True)
#     register_icon_set(app, "brands", path, attrs={"fill": "currentColor"})
#
# Templates then draw any icon of a set, in the colour of the text around it:
#
#     {{ icon("download") }}                      the default set
#     {{ icon("github", set="brands") }}          another set
#     {{ icon("x", size=20, class_="me-1") }}     a size in px, extra classes
#     {{ icon("alert-triangle", label="Error") }} an icon that says something
#
# An icon is hidden from assistive technology unless it has a label: where it
# carries meaning, the markup around it says it in words, or label= does.
#
# Without a registered set, icon() writes <i data-feather="name">, which a
# shell that still draws icons in the browser replaces. With no set named, a
# name the default set lacks is looked for in the others, in the order they
# were registered: Feather had "github", which Lucide leaves to the brand
# logos. A name no set has draws nothing visible, is logged once, and is
# listed by missing_icons() for the tests and the product checks to find.

import json
import logging
import os
from dataclasses import dataclass, field

from flask import current_app, has_app_context
from markupsafe import Markup, escape

logger = logging.getLogger(__name__)

#: The extension key the registered sets live under, per app.
EXTENSION = "splent_icons"

#: The default size, in px: the line height of small text.
DEFAULT_SIZE = 16

#: The attributes of a Lucide icon, the stroke set the shells draw with.
LUCIDE_ATTRS = {
    "viewBox": "0 0 24 24",
    "fill": "none",
    "stroke": "currentColor",
    "stroke-width": "2",
    "stroke-linecap": "round",
    "stroke-linejoin": "round",
}

#: The attributes of a brand logo of simple-icons: one filled path.
BRAND_ATTRS = {"viewBox": "0 0 24 24", "fill": "currentColor"}


@dataclass
class IconSet:
    name: str
    path: str
    attrs: dict
    _icons: dict | None = field(default=None, repr=False)

    def icons(self) -> dict:
        if self._icons is None:
            with open(self.path, encoding="utf-8") as handle:
                self._icons = json.load(handle)
        return self._icons


@dataclass
class _Registry:
    sets: dict = field(default_factory=dict)
    default: str | None = None
    missing: set = field(default_factory=set)


def _registry(app) -> _Registry:
    return app.extensions.setdefault(EXTENSION, _Registry())


def register_icon_set(app, name: str, path, attrs=None, default=False) -> None:
    """Make the icons of the JSON file at ``path`` drawable as set ``name``.

    ``attrs`` are the attributes of every <svg> of the set (its viewBox, fill
    and stroke). The first set registered, or the one with ``default=True``,
    is the one icon() draws from when it is not told another. A set
    registered again under the same name replaces the earlier one, so a
    product can bring its own build of a shell's set.
    """
    path = os.fspath(path)
    if not os.path.isfile(path):
        raise FileNotFoundError(
            f"The icon set {name!r} has no file at {path}: build the frontend "
            "of the feature that registers it (splent feature:compile)."
        )
    registry = _registry(app)
    registry.sets[name] = IconSet(name, path, dict(attrs or LUCIDE_ATTRS))
    if default or registry.default is None:
        registry.default = name


def icon_sets(app=None) -> dict:
    """The registered sets, by name."""
    return _registry(app or current_app).sets


def missing_icons(app=None) -> set:
    """The ("set", "name") pairs drawn so far that their set does not have."""
    return set(_registry(app or current_app).missing)


def _resolve(registry, name: str, set_name: str | None):
    """(set, markup) of ``name``: in ``set_name`` when one is asked for, else
    in the default set and then in the others, in the order they were
    registered, so a name Feather had and Lucide left to the brand logos
    ("github") is still drawn. (None, None) when no set has it."""
    if set_name:
        icon_set = registry.sets.get(set_name)
        body = icon_set.icons().get(name) if icon_set else None
        return (icon_set, body) if body is not None else (icon_set, None)
    order = [registry.default] + [n for n in registry.sets if n != registry.default]
    for candidate in order:
        icon_set = registry.sets.get(candidate)
        body = icon_set.icons().get(name) if icon_set else None
        if body is not None:
            return icon_set, body
    return registry.sets.get(registry.default), None


def has_icon(name: str, set: str | None = None) -> bool:
    """Whether a registered set has the icon ``name`` ("set:name" too); with
    no set named, any set icon() would draw it from."""
    name = str(name or "").strip()
    if ":" in name and set is None:
        set, name = name.split(":", 1)
    _icon_set, body = _resolve(_registry(current_app), name, set)
    return body is not None


def _size(size) -> str:
    if size is None:
        return str(DEFAULT_SIZE)
    if isinstance(size, (int, float)):
        return str(int(size))
    return str(escape(size))


def icon(
    name: str,
    size=None,
    class_: str = "",
    label: str | None = None,
    set: str | None = None,
) -> Markup:
    """An icon of a registered set, as inline SVG markup.

    ``name`` may carry its set as ``"brands:github"``. ``size`` is in px (an
    int) or any CSS length ("1em"). ``class_`` adds classes to the
    ``splent-icon`` every icon has. ``label`` makes the icon an image with
    that accessible name; without it the icon is aria-hidden.
    """
    name = str(name or "").strip()
    if ":" in name and set is None:
        set, name = name.split(":", 1)

    app = current_app._get_current_object() if has_app_context() else None
    registry = _registry(app) if app is not None else None
    icon_set = body = None
    if registry is not None and registry.sets:
        icon_set, body = _resolve(registry, name, set)

    # splent-icon on every icon, the caller's classes, and the icon's name,
    # as Lucide's own lucide-<name>, for a stylesheet or a test to find it.
    classes = (
        "splent-icon"
        + (f" {escape(class_)}" if class_ else "")
        + f" splent-icon-{escape(name)}"
    )
    if label:
        a11y = f' role="img" aria-label="{escape(label)}"'
    else:
        a11y = ' aria-hidden="true" focusable="false"'

    if icon_set is None:
        # No set to draw from: a placeholder a shell's script replaces.
        return Markup(f'<i class="{classes}" data-feather="{escape(name)}"{a11y}></i>')

    if body is None:
        if (icon_set.name, name) not in registry.missing:
            registry.missing.add((icon_set.name, name))
            logger.warning("icon(): the set %r has no icon %r", icon_set.name, name)
        body = ""

    size = _size(size)
    attrs = "".join(
        f' {key}="{escape(value)}"' for key, value in icon_set.attrs.items()
    )
    # classes, attrs and a11y are escaped above, size is a number, and body
    # is the set's own SVG file.
    return Markup(  # splent: allow markup-from-string
        f'<svg xmlns="http://www.w3.org/2000/svg" class="{classes}" '
        f'width="{size}" height="{size}"{attrs}{a11y}>{body}</svg>'
    )
