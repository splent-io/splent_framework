"""Who the panel lets in, named once.

Twenty-four features wrote their own tuple of roles, and the same name
meant two things: PANEL_ROLES was ("admin", "staff") in thirteen and
("admin",) in five. A feature picks one of these by what its screen does:

- ``PANEL_ROLES``: the content of the site (posts, events, the inbox of a
  form, the media library), which the people who run it day to day edit.
- ``ADMIN_ROLES``: the site itself (its appearance, its accounts, its keys
  and settings), which only its administrators change.

    @role_required(*PANEL_ROLES)

Those are roles in the whole site. One that somebody has in a group or an
edition only is in ``scoped``: ``who_has("coordinator", task)``.
"""

from splent_framework.roles.labels import role_label
from splent_framework.roles.scoped import (
    clear_role_holders,
    has_role_over,
    register_role_holders,
    role_pairs,
    roles_anywhere,
    roles_over,
    who_has,
)

ADMIN_ROLES = ("admin",)
PANEL_ROLES = ("admin", "staff")

__all__ = [
    "ADMIN_ROLES",
    "PANEL_ROLES",
    "clear_role_holders",
    "has_role_over",
    "register_role_holders",
    "role_label",
    "role_pairs",
    "roles_anywhere",
    "roles_over",
    "who_has",
]
