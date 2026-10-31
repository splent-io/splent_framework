"""Who the panel lets in, named once.

Twenty-four features wrote their own tuple of roles, and the same name
meant two things: PANEL_ROLES was ("admin", "staff") in thirteen and
("admin",) in five. A feature picks one of these by what its screen does:

- ``PANEL_ROLES``: the content of the site (posts, events, the inbox of a
  form, the media library), which the people who run it day to day edit.
- ``ADMIN_ROLES``: the site itself (its appearance, its accounts, its keys
  and settings), which only its administrators change.

    @role_required(*PANEL_ROLES)
"""

ADMIN_ROLES = ("admin",)
PANEL_ROLES = ("admin", "staff")

__all__ = ["ADMIN_ROLES", "PANEL_ROLES"]
