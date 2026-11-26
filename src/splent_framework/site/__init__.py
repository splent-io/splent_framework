"""What the site is called, where it lives and what time it is there.

Six features worked out the site's name each their own way (the theme, the
alerts of observability, the publisher of a dataset, the API's title...),
and six wrote ``Europe/Madrid`` by hand for "now". They ask here:

- ``site_name()``: the name the administrator gave the site in the theme's
  Appearance editor, else SITE_NAME, else the product (SPLENT_APP), else
  the app's package.
- ``site_root()``: the address the site answers at (splent_framework.urls).
- ``site_timezone()``: the product's TIMEZONE (UTC unless it says
  otherwise); ``local_now()`` and ``local_today()`` in it.
"""

from __future__ import annotations

import os
from datetime import date, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from flask import current_app, has_app_context

from splent_framework.urls import site_root

__all__ = ["local_now", "local_today", "site_name", "site_root", "site_timezone"]

#: The time zone of a product that names none. UTC rather than the zone of
#: whoever wrote the framework: a product says its own in TIMEZONE.
DEFAULT_TIMEZONE = "UTC"


def _stored_name() -> str:
    try:
        from splent_framework.settings.settings_schema import stored_setting

        return str(stored_setting("site_name") or "").strip()
    except Exception:  # no settings feature, or no database yet
        return ""


def site_name(app=None) -> str:
    """The name the site goes by, never empty."""
    if app is None and has_app_context():
        app = current_app
    stored = _stored_name() if has_app_context() else ""
    configured = str(app.config.get("SITE_NAME") or "").strip() if app else ""
    product = os.getenv("SPLENT_APP", "").strip()
    package = app.import_name.split(".")[0] if app else ""
    return stored or configured or product or package or "Site"


def site_timezone(app=None) -> ZoneInfo:
    """The product's time zone (TIMEZONE). A name the system does not know
    is the default, rather than every "now" failing."""
    if app is None and has_app_context():
        app = current_app
    name = str((app.config.get("TIMEZONE") if app else "") or DEFAULT_TIMEZONE)
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo(DEFAULT_TIMEZONE)


def local_now(naive: bool = False) -> datetime:
    """Now on the site's clock. ``naive`` drops the zone, for the columns
    that keep local time without one."""
    now = datetime.now(site_timezone())
    return now.replace(tzinfo=None) if naive else now


def local_today() -> date:
    """The site's calendar day."""
    return local_now().date()
