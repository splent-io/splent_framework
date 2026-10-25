# splent_framework/layout/shells.py
#
# A product renders through two shells. The application shell is the
# signed-in interface every product has, and its layout is
# base_template.html. The public shell is the website, and its layout is
# public_base.html, which a feature of the product ships (its theme).
#
# A page that writes the file name of its layout in {% extends %} ties
# itself to that file. shell("app") names the layout instead of the file,
# so the template that provides a shell can move (a theme feature takes
# the application shell over from the product's copy) or a product can
# point a shell at its own layout, and no page that extends it changes.
#
# AUTH_LOGIN_LAYOUT came first and does the same for the sign-in pages:
# a product with a public website puts its front door in it. It keeps
# working, and shell("login") reads it.

import os

from flask import current_app

#: The layout each shell resolves to when the product names none.
SHELL_TEMPLATES = {
    "app": "base_template.html",
    "public": "public_base.html",
}

#: The setting that points a shell at another layout.
SHELL_SETTINGS = {
    "app": "SPLENT_SHELL_APP",
    "public": "SPLENT_SHELL_PUBLIC",
}

# The sign-in pages: AUTH_LOGIN_LAYOUT, which the feature that signs people
# in reads, else the application shell, which is where they rendered before
# AUTH_LOGIN_LAYOUT existed.
LOGIN = "login"
LOGIN_SETTING = "AUTH_LOGIN_LAYOUT"


def shell(name: str = "app") -> str:
    """The template a page of shell ``name`` extends.

    ``name`` is ``"app"``, ``"public"`` or ``"login"``. Each shell resolves
    to the layout its setting names (``SPLENT_SHELL_APP``,
    ``SPLENT_SHELL_PUBLIC``), read from the app config and then from the
    environment, and to :data:`SHELL_TEMPLATES` when the setting is empty.
    ``"login"`` resolves to ``AUTH_LOGIN_LAYOUT`` when it is set, else to
    the application shell.

    Raises ValueError for any other name, because a page that extends a
    misspelt shell must fail where it is written rather than render in
    whatever layout a fallback picked.
    """
    if name == LOGIN:
        return _setting(LOGIN_SETTING) or shell("app")
    if name not in SHELL_TEMPLATES:
        raise ValueError(
            f"Unknown shell {name!r}. The shells are 'app', 'public' and 'login'."
        )
    return _setting(SHELL_SETTINGS[name]) or SHELL_TEMPLATES[name]


def _setting(key: str) -> str:
    """A template name from the app config, then the environment, or "".

    The config first, so a product's config.py can fix it, and the
    environment second, which is where [tool.splent.config] lands.
    """
    value = current_app.config.get(key)
    if value is None:
        value = os.getenv(key)
    if not value:
        return ""
    return str(value).strip()
