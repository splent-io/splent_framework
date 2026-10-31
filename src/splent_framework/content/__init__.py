"""What every feature of content (a post, an event, a team member, a page)
does the same way.

``unique_slug`` is the address word of a new or renamed item: its title
made a slug, and ``-2``, ``-3``... while another item has it. Ten copies of
the same loop lived in eight features::

    post.slug = unique_slug(Post, form["title"], exclude_id=post.id)

``exclude_id`` is the item being renamed, which may keep its own slug.
Keyword arguments narrow where it must be unique (``course_id=course.id``
for a page that is unique within its course). A feature that asks a
repository instead passes ``taken``, a function that says whether a slug is
in use.

``public_or_preview`` is the public page of an item that may be a draft: a
404 for a visitor, and for an account that manages the items in the panel
the page with a notice that nobody else sees it. Four features wrote it::

    public_or_preview(
        event, event and event.published,
        endpoint="events.admin_index", view_args={"slug": slug},
        notice=_("This event is a draft and is not visible to the public."),
    )

``endpoint`` and ``view_args`` are the panel screen the account must be let
into, so an access policy another feature registers for it counts.
"""

from __future__ import annotations

from collections.abc import Callable

from flask import abort, flash

from splent_framework.roles import PANEL_ROLES
from splent_framework.utils.text import slugify


def unique_slug(
    model=None,
    value: str | None = "",
    exclude_id=None,
    *,
    field: str = "slug",
    fallback: str = "item",
    taken: Callable[[str], bool] | None = None,
    **scope,
) -> str:
    """A slug of ``value`` no other row of ``model`` has (see the module)."""
    base = slugify(value) or fallback

    def in_use(slug: str) -> bool:
        if taken is not None:
            return taken(slug)
        query = model.query.filter_by(**{field: slug}, **scope)
        if exclude_id is not None:
            query = query.filter(model.id != exclude_id)
        return query.first() is not None

    slug, number = base, 2
    while in_use(slug):
        slug, number = f"{base}-{number}", number + 1
    return slug


def public_or_preview(
    item,
    published: bool,
    *,
    endpoint: str,
    notice: str,
    view_args: dict | None = None,
    roles=PANEL_ROLES,
):
    """``item`` for its public page, or a 404 (see the module)."""
    from splent_framework.decorators.decorators import has_role

    if item is None:
        abort(404)
    if published:
        return item
    if not has_role(*roles, endpoint=endpoint, view_args=view_args or {}):
        abort(404)
    flash(notice, "warning")
    return item
