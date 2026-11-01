# splent_framework/nav/menu_registry.py
#
# Menu registry of the application shell, the signed-in interface. Each
# feature declares the entries it brings to the sidebar and to the user
# menu in init_feature() with register_menu_item() and
# register_user_menu_item(), and the shell draws them from here instead of
# every feature building sidebar markup in a hook. The menu is composed from
# the features the product derived: remove one and its entries go with it.
#
# The registry is data, never markup. menu(), menu_sections(), user_menu()
# and user_menu_sections() answer per request with plain dicts (label, url,
# icon, active, aria_current, badge, external) for the account being
# served, and the theme decides what they look like.
#
# Who sees an entry is decided once, here. The section says who it is for
# (signed-in accounts, anonymous visitors or everyone), the roles narrow it,
# and has_role() consults the access policies of the endpoint, so the menu
# never offers a door that answers 403. An entry that names no roles takes
# the ones its screen asks for through role_required, so a feature that
# forgets them still hides the door.
#
# The product hides or reorders entries by key in its pyproject.toml:
#
#     [tool.splent.layout.menu]
#     hide = ["explore"]
#     order = { team = 30 }
#
# FeatureManager reads that table at boot into app.config["SPLENT_LAYOUT_MENU"].
#
# Like the nav registry, it is cleared per app before the features load
# (FeatureManager calls clear_menus()), populated once at startup and
# read-only while serving. Register from init_feature(), never from a module
# body: a module is imported once per process, so an entry registered at
# import time is gone after the next app is built. Re-registering a key
# replaces the earlier entry, which is how a refiner changes its base's.
# A feature that adds screens under another feature's entry makes that entry
# current on them with register_menu_match(), which keeps working whichever
# feature loads first and however often the entry is registered again.
# Not thread-safe for writes; never register from a request handler.
#
# The registries are process-wide, not per app. Every app the process
# builds clears them and fills them again, so the last app built wins: a
# process that builds two apps (a test session) serves the second one's
# entries in both.

import logging
from dataclasses import dataclass

from flask import current_app, g, has_app_context, has_request_context, request

logger = logging.getLogger(__name__)

#: Who a section is for.
SIGNED_IN = "signed_in"
ANONYMOUS = "anonymous"
EVERYONE = "everyone"
AUDIENCES = (SIGNED_IN, ANONYMOUS, EVERYONE)

#: The sections every product has: (key, label, order, audience). ``site``
#: holds the entries of the site itself (Home, Explore), which visitors and
#: accounts both see, at the top of the sidebar and without a heading.
DEFAULT_SECTIONS = (
    ("site", "", 50, EVERYONE),
    ("main", "Menu", 100, SIGNED_IN),
    ("admin", "Administration", 200, SIGNED_IN),
    ("developer", "Developer", 300, SIGNED_IN),
    ("account", "Account", 400, SIGNED_IN),
    ("anonymous", "Get started", 500, ANONYMOUS),
)

#: The app.config key FeatureManager fills from [tool.splent.layout.menu].
LAYOUT_MENU_CONFIG = "SPLENT_LAYOUT_MENU"
_LAYOUT_MENU_OPTIONS = ("hide", "order")

# Where a request keeps what it resolved, so the shell can ask for each
# section and the badges are evaluated once per page.
_CACHE_ATTR = "_splent_menus"

# Sections already reported as unknown, so a typo is logged once per app
# and not on every page.
_warned_sections: set = set()

# match prefixes already reported for having no dot, once per app as well.
_warned_matches: set = set()

# Keys of entries for visitors who are not signed in whose screen is gated
# by role_required, reported once per app because they are never shown.
_warned_gated: set = set()


@dataclass(frozen=True)
class MenuSection:
    key: str
    label: object
    order: int
    audience: str


@dataclass(frozen=True)
class MenuItem:
    key: str
    label: object
    endpoint: str | None
    href: str | None
    icon: str | None
    section: str
    order: int
    roles: tuple | None
    badge: object
    match: tuple
    external: bool = False


_sections: dict = {}
_items: dict = {}
_user_items: dict = {}
# Prefixes other features add to an entry's match, by the entry's key, in
# both menus. Kept apart from the entries so they survive the entry being
# registered again, or after them.
_extra_matches: dict = {}
# The features that registered an entry in either menu, for menu_slot().
_owners: set = set()


def _default_sections() -> dict:
    return {
        key: MenuSection(key, label, order, audience)
        for key, label, order, audience in DEFAULT_SECTIONS
    }


_sections.update(_default_sections())


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------


def register_menu_section(
    key: str, label, order: int = 100, *, audience: str = SIGNED_IN
) -> None:
    """Declare a section of the menus, or change one.

    Args:
        key: stable identifier, the ``section`` its entries name.
        label: the heading. A string is translated at render time through
            gettext; a lazy string or a zero-argument callable also works.
            "", None or a lazy string of "" gives a section without a
            heading.
        order: lower sorts first. The defaults use 50 to 500.
        audience: who sees the section, ``"signed_in"`` (the default),
            ``"anonymous"`` (only visitors who are not signed in) or
            ``"everyone"``.

    Raises:
        ValueError: on an empty key or an unknown audience.
    """
    if not isinstance(key, str) or not key.strip():
        raise ValueError("a menu section needs a non-empty key")
    if audience not in AUDIENCES:
        raise ValueError(
            f"menu section {key!r}: audience must be 'signed_in', 'anonymous' "
            f"or 'everyone', not {audience!r}"
        )
    _sections[key] = MenuSection(key, label, order, audience)


def register_menu_item(
    key: str,
    label,
    endpoint: str | None = None,
    href: str | None = None,
    icon: str | None = None,
    section: str = "main",
    order: int = 100,
    roles=None,
    badge=None,
    *,
    match=None,
    external: bool = False,
) -> None:
    """Declare one entry of the application shell's sidebar.

    Args:
        key: stable identifier (e.g. ``"explore"``). The product hides and
            orders entries by it, and registering it again replaces the
            entry.
        label: the text. A string is translated at render time through
            gettext; a lazy string or a zero-argument callable also works.
        endpoint: the endpoint it opens (``"explore.index"``). Its URL is
            built per request, and an endpoint this product does not have
            leaves the entry out.
        href: a URL instead of an endpoint, as written. Give one of the two.
        icon: a feather icon name, drawn by the shell.
        section: the section it belongs to (``site``, ``main``,
            ``admin``, ``developer``, ``account``, ``anonymous``, or one a
            feature registered).
        order: lower sorts first within the section; ties sort by key.
        roles: the roles that see it, the roles its screen asks for. None
            means everyone the section is for, narrowed to the roles of
            role_required when the endpoint's view is gated by it. With an
            endpoint, an access policy covering it decides first, as it
            does for the screen.
        badge: a value to show next to the label (a count), or a
            zero-argument callable that returns it. A callable is asked
            only for an entry the account sees, once per request. None,
            0 and "" show nothing.
        match: the endpoint prefix, or prefixes, that make it the current
            entry. Defaults to the endpoint. A whole blueprint is its name
            and a dot: ``"admin."`` marks the entry current on every screen
            of the admin blueprint, while ``"admin"`` would also match
            ``admin_tools.index``, so a prefix without a dot logs a warning.
            Another feature adds prefixes with :func:`register_menu_match`.
        external: True for an entry that opens in a new tab, such as API
            docs or a tool outside the application. The shell draws its
            link with ``target="_blank"`` and ``rel="noopener"``; the URL
            is the same.

    Raises:
        ValueError: on a malformed declaration (see the docs page).
    """
    _items[key] = _item(
        key, label, endpoint, href, icon, section, order, roles, badge, match, external
    )
    _owners.add(_calling_feature())


def register_user_menu_item(
    key: str,
    label,
    endpoint: str | None = None,
    href: str | None = None,
    icon: str | None = None,
    section: str = "account",
    order: int = 100,
    roles=None,
    badge=None,
    *,
    match=None,
    external: bool = False,
) -> None:
    """Declare one entry of the user menu, the account's dropdown.

    The same arguments as :func:`register_menu_item`. The default section
    is ``account``. Entries for visitors who are not signed in (log in,
    sign up) go in ``anonymous``.
    """
    _user_items[key] = _item(
        key, label, endpoint, href, icon, section, order, roles, badge, match, external
    )
    _owners.add(_calling_feature())


def _calling_feature() -> str:
    """The feature whose code registers an entry, else the caller's package."""
    from splent_framework.refinement.registry import (
        calling_module,
        get_registry,
        module_owner,
    )

    caller = calling_module()
    return get_registry().feature_of_module(caller) or module_owner(caller)


def menu_slot(name: str):
    """The callbacks of the slot ``name`` whose features register no menu
    entry, for a shell that draws the registry and the menu slots.

    A feature that registers its entries and still fills its slot would show
    each one twice, so only the features that fill the slot alone are drawn:
    one written before the registry, or one that adds a link through the
    slot as the tutorials do.
    """
    from splent_framework.hooks.template_hooks import get_template_hooks

    return get_template_hooks(name, skip_owners=frozenset(_owners))


def register_menu_match(key: str, match) -> None:
    """Make the entry ``key`` current on more screens: another feature's.

    For a feature that adds screens under an entry it does not own, such as
    the pages of a dataset's files under the datasets entry: its
    init_feature names the entry's key and the endpoint prefix, or
    prefixes, of its screens, as ``match`` of register_menu_item takes them
    (``"hubfile."`` for a whole blueprint). The entry keeps its own match,
    and the longest prefix of the whole menu still decides which entry is
    current. It applies to the entry of that key in the sidebar and in the
    user menu, whether that entry registers before or after this call, and
    it stays when the entry is registered again (a refiner's). A key no
    entry has changes nothing.

    Raises:
        ValueError: on an empty key, or a match with no prefix.
    """
    if not isinstance(key, str) or not key.strip():
        raise ValueError("register_menu_match needs the key of an entry")
    prefixes = (match,) if isinstance(match, str) else tuple(match or ())
    prefixes = tuple(prefix for prefix in prefixes if prefix)
    if not prefixes:
        raise ValueError(f"register_menu_match({key!r}): give a prefix to match")
    for prefix in prefixes:
        if "." not in prefix:
            _warn_dotless_match(key, prefix)
    known = _extra_matches.setdefault(key, [])
    known.extend(prefix for prefix in prefixes if prefix not in known)


def _matches(item: MenuItem) -> tuple:
    """The entry's own prefixes and those other features added."""
    return item.match + tuple(_extra_matches.get(item.key, ()))


def _item(
    key, label, endpoint, href, icon, section, order, roles, badge, match, external
):
    if not isinstance(key, str) or not key.strip():
        raise ValueError("a menu item needs a non-empty key")
    if bool(endpoint) == bool(href):
        raise ValueError(
            f"menu item {key!r}: give an endpoint or an href, exactly one of them"
        )
    if isinstance(order, bool) or not isinstance(order, int):
        raise ValueError(f"menu item {key!r}: order must be a whole number")
    if isinstance(roles, str):
        # role_required("admin") reads one role; so does roles="admin".
        roles = (roles,)
    elif roles is not None:
        roles = tuple(roles)
    known = _sections.get(section)
    if roles is not None and known is not None and known.audience == ANONYMOUS:
        raise ValueError(
            f"menu item {key!r}: the {section!r} section is for visitors who "
            "are not signed in, who have no role. Drop roles or move the item."
        )
    if match is None:
        match = (endpoint,) if endpoint else ()
    else:
        match = (match,) if isinstance(match, str) else tuple(match)
        for prefix in match:
            if prefix and "." not in prefix:
                _warn_dotless_match(key, prefix)
    return MenuItem(
        key=key,
        label=label,
        endpoint=endpoint or None,
        href=href or None,
        icon=icon,
        section=section,
        order=order,
        roles=roles,
        badge=badge,
        match=tuple(prefix for prefix in match if prefix),
        external=bool(external),
    )


def get_menu_items() -> list:
    """Every registered sidebar entry, whoever sees it, sorted by (order, key)."""
    return sorted(_items.values(), key=lambda i: (i.order, i.key))


def get_user_menu_items() -> list:
    """Every registered user menu entry, sorted by (order, key)."""
    return sorted(_user_items.values(), key=lambda i: (i.order, i.key))


def get_menu_sections() -> list:
    """Every registered section, sorted by (order, key)."""
    return sorted(_sections.values(), key=lambda s: (s.order, s.key))


def clear_menus() -> None:
    """Drop every entry and restore the default sections.

    Called per app before the features load. Intended for test teardown too.
    """
    _items.clear()
    _user_items.clear()
    _extra_matches.clear()
    _owners.clear()
    _sections.clear()
    _sections.update(_default_sections())
    _warned_sections.clear()
    _warned_matches.clear()
    _warned_gated.clear()


# ---------------------------------------------------------------------------
# The product's [tool.splent.layout.menu]
# ---------------------------------------------------------------------------


def parse_layout_menu(raw) -> dict:
    """``{"hide": [...], "order": {...}}`` from ``[tool.splent.layout.menu]``.

    ``hide`` is a list of keys, ``order`` a table of key to whole number.
    Both are optional.

    Raises:
        ValueError: naming what is wrong, for anything else.
    """
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ValueError("it must be a table with hide and order")
    unknown = sorted(set(raw) - set(_LAYOUT_MENU_OPTIONS))
    if unknown:
        raise ValueError(
            f"unknown option {', '.join(map(repr, unknown))}; the table takes "
            "hide (a list of keys) and order (a table of key = number)"
        )
    hide = raw.get("hide", [])
    if not isinstance(hide, list) or not all(
        isinstance(key, str) and key.strip() for key in hide
    ):
        raise ValueError('hide must be a list of menu keys, like hide = ["explore"]')
    order = raw.get("order", {})
    if not isinstance(order, dict) or not all(
        isinstance(n, int) and not isinstance(n, bool) for n in order.values()
    ):
        raise ValueError(
            "order must be a table of menu key = whole number, like "
            "order = { explore = 10 }"
        )
    return {
        "hide": [key.strip() for key in hide],
        "order": {key.strip(): n for key, n in order.items()},
    }


def layout_menu(app=None) -> dict:
    """The product's hide and order, normalized, or empty ones.

    Read from ``app.config["SPLENT_LAYOUT_MENU"]`` (the current app by
    default). A value that does not parse counts as empty here; the boot
    already refused it when it came from the pyproject.
    """
    app = app or current_app
    try:
        return parse_layout_menu(app.config.get(LAYOUT_MENU_CONFIG))
    except ValueError:
        return {"hide": [], "order": {}}


def unknown_menu_keys(app=None, layout=None) -> list:
    """The keys the product's hide and order name that no entry has.

    Checked against both menus, so call it on a built app, once every
    feature has loaded: the entries exist only after their init_feature
    ran. ``layout`` is a parsed table; without it the app's config is read.
    """
    if layout is None:
        layout = layout_menu(app)
    named = set(layout.get("hide", [])) | set(layout.get("order", {}))
    known = set(_items) | set(_user_items)
    return sorted(named - known)


# ---------------------------------------------------------------------------
# Resolution, per request
# ---------------------------------------------------------------------------


def menu(section: str = "main") -> list:
    """The sidebar entries of ``section`` the current account sees.

    Each is a dict with ``key``, ``label``, ``url``, ``icon``, ``active``,
    ``aria_current`` (``"page"`` on the current entry, else None),
    ``badge``, ``section`` and ``external`` (True for a link the shell
    opens in a new tab). At most one entry of the whole sidebar is current:
    the one whose prefix is the longest start of the request's endpoint.

    Outside a request nobody is signed in and nothing is current, and an
    entry whose URL cannot be built there (no ``SERVER_NAME``) is left
    out. Outside any app context the answer is empty.
    """
    for resolved in menu_sections():
        if resolved["key"] == section:
            return resolved["entries"]
    return []


def menu_sections() -> list:
    """The sidebar's sections the account sees, each with its entries.

    ``[{"key", "label", "entries": [...]}]`` in section order, leaving out
    the sections with nothing to show. The key is ``entries`` and not
    ``items`` because a template reads ``section.items`` as the dict's
    ``items`` method.
    """
    return _resolved("main", _items)


def user_menu() -> list:
    """The user menu entries the current account sees, in section order."""
    return [entry for section in user_menu_sections() for entry in section["entries"]]


def user_menu_sections() -> list:
    """The user menu grouped by section, for a dropdown with dividers."""
    return _resolved("user", _user_items)


def _resolved(name: str, registry: dict) -> list:
    if not has_app_context():
        # Nothing to read the product's table or build a URL with.
        return []
    if not has_request_context():
        return _resolve(registry)
    cache = g.get(_CACHE_ATTR)
    if cache is None or cache[0] is not request._get_current_object():
        # Keyed by the request as well as kept in g, because a test that
        # holds one app context open serves several requests in one g.
        cache = (request._get_current_object(), {})
        setattr(g, _CACHE_ATTR, cache)
    if name not in cache[1]:
        cache[1][name] = _resolve(registry)
    return cache[1][name]


def _resolve(registry: dict) -> list:
    layout = layout_menu()
    hidden = set(layout["hide"])
    order = layout["order"]
    signed_in = _signed_in()

    grouped: dict = {}
    for item in registry.values():
        if item.key in hidden:
            continue
        section = _sections.get(item.section)
        if section is None:
            _warn_unknown_section(item)
            continue
        if section.audience == ANONYMOUS:
            # Whoever is served, so a developer who is signed in hears it.
            _warn_gated_anonymous_entry(item)
        if not _audience_admits(section.audience, signed_in):
            continue
        # The URL first: an endpoint this product does not have is left out
        # before any access policy is asked about it.
        url = _url(item)
        if url is None:
            continue
        if not _visible(item, signed_in):
            continue
        grouped.setdefault(section.key, []).append((item, url))

    shown = []
    for section in get_menu_sections():
        entries = grouped.get(section.key)
        if entries:
            entries.sort(
                key=lambda pair: (order.get(pair[0].key, pair[0].order), pair[0].key)
            )
            shown.append((section, entries))

    # One current entry for the whole menu, not one per section: the admin
    # entry matches every admin.* screen and a more precise entry elsewhere
    # must win on its own screen. Ties go to the first entry drawn.
    current = _current_key([item for _, entries in shown for item, _ in entries])
    return [
        {
            "key": section.key,
            "label": _text(section.label),
            "entries": [
                _as_dict(item, url, item.key == current) for item, url in entries
            ],
        }
        for section, entries in shown
    ]


def _as_dict(item: MenuItem, url: str, active: bool) -> dict:
    return {
        "key": item.key,
        "label": _text(item.label),
        "url": url,
        "icon": item.icon,
        "active": active,
        "aria_current": "page" if active else None,
        "badge": _badge(item),
        "section": item.section,
        "external": item.external,
    }


def _signed_in() -> bool:
    from flask_login import current_user

    # getattr with a default, as has_role does: an app without Flask-Login
    # raises AttributeError from the proxy, and that is nobody signed in.
    return bool(getattr(current_user, "is_authenticated", False))


def _audience_admits(audience: str, signed_in: bool) -> bool:
    if audience == EVERYONE:
        return True
    if audience == ANONYMOUS:
        return not signed_in
    return signed_in


def _visible(item: MenuItem, signed_in: bool) -> bool:
    """Whether the account sees ``item``, once its section admits it."""
    from splent_framework.decorators.decorators import has_role

    roles = item.roles
    if roles is None and item.endpoint:
        # No roles named: the screen's own, when role_required gates it, so
        # the entry is never a door that answers 403.
        roles = _screen_roles(item.endpoint)
    if roles is not None:
        return has_role(*roles, endpoint=item.endpoint)
    if not (signed_in and item.endpoint and _active_account()):
        # Everyone the section is for. Policies are only asked about a
        # signed-in, active account, as role_required asks them.
        return True
    # has_role cannot answer this one: with no roles it says no whenever no
    # policy says yes, and an entry without roles is for everyone unless a
    # policy covering its screen refuses.
    from splent_framework.decorators.decorators import _policy_decision

    return _policy_decision(item.endpoint, None) is not False


def _screen_roles(endpoint: str) -> tuple | None:
    """The roles role_required asks for on ``endpoint``'s view, or None."""
    from splent_framework.decorators.decorators import required_roles

    return required_roles(current_app.view_functions.get(endpoint))


def _active_account() -> bool:
    from flask_login import current_user

    return bool(getattr(current_user, "active", False))


def _url(item: MenuItem) -> str | None:
    if item.href:
        return item.href
    from flask import url_for
    from werkzeug.routing import BuildError

    try:
        return url_for(item.endpoint)
    except BuildError:
        # The feature that serves it is not in this product, or the
        # endpoint needs arguments. The entry is left out, like an asset
        # whose route cannot be built.
        logger.debug("menu item %r: cannot build %r", item.key, item.endpoint)
        return None
    except RuntimeError:
        # Outside a request, without SERVER_NAME, Flask builds no URL at
        # all (an email rendered from a command).
        logger.debug("menu item %r: no URL outside a request", item.key)
        return None


def _current_key(items: list) -> str | None:
    """The key of the entry whose prefix is the longest start of the endpoint.

    ``items`` come in the order they are drawn, which settles a tie.
    """
    endpoint = request.endpoint if has_request_context() else None
    if not endpoint:
        return None
    best, best_length = None, 0
    for item in items:
        for prefix in _matches(item):
            if endpoint.startswith(prefix) and len(prefix) > best_length:
                best, best_length = item.key, len(prefix)
    return best


def _badge(item: MenuItem):
    value = item.badge
    if callable(value):
        try:
            value = value()
        except Exception as exc:
            # A count that cannot be read must not take the page down.
            logger.warning("badge of menu item %r failed: %s", item.key, exc)
            return None
    if value is None or value == "" or value == 0:
        return None
    return value


def _text(value) -> str:
    """A label as the reader sees it, translated when it is plain text.

    None and "" are no label, a section drawn without a heading, and so is
    a lazy string of "". None of them reaches gettext, which answers ""
    with the header of the catalog.
    """
    if callable(value):
        value = value()
    # A lazy string keeps the text as written, its msgid, as its first
    # argument. Comparing the lazy string itself would translate it.
    args = getattr(value, "_args", None)
    written = args[0] if type(value) is not str and args else value
    if written is None or (type(written) is str and not written):
        return ""
    if "babel" not in current_app.extensions:
        # A bare app without Flask-Babel (a unit test): the text as written.
        return str(written)
    if type(value) is str:
        from flask_babel import gettext

        return gettext(value)
    return str(value)


def _warn_dotless_match(key: str, prefix: str) -> None:
    if prefix in _warned_matches:
        return
    _warned_matches.add(prefix)
    logger.warning(
        "menu item %r matches %r, which has no dot, so it is also current on "
        "the screens of every blueprint whose name starts with it. A whole "
        "blueprint is its name and a dot, like %r.",
        key,
        prefix,
        f"{prefix}.",
    )


def _warn_gated_anonymous_entry(item: MenuItem) -> None:
    """Say once that an entry for visitors points at a screen gated by role.

    A visitor who is not signed in has no role, so the entry takes the
    screen's roles and is never shown. Registration cannot refuse it the
    way it refuses roles on such an entry, because a feature may declare
    its entries before the screen's view is registered.
    """
    if item.roles is not None or not item.endpoint or item.key in _warned_gated:
        return
    roles = _screen_roles(item.endpoint)
    if roles is None:
        return
    _warned_gated.add(item.key)
    logger.warning(
        "menu item %r is in the %r section, for visitors who are not signed "
        "in, and opens %r, which role_required gates, so it is never shown. "
        "Point it at a screen visitors can open, or move it to a section for "
        "signed-in accounts.",
        item.key,
        item.section,
        item.endpoint,
    )


def _warn_unknown_section(item: MenuItem) -> None:
    if item.section in _warned_sections:
        return
    _warned_sections.add(item.section)
    logger.warning(
        "menu item %r names the section %r, which nobody registered; it is "
        "not shown. Register the section with register_menu_section().",
        item.key,
        item.section,
    )
