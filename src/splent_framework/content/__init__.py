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
"""

from __future__ import annotations

from collections.abc import Callable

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
