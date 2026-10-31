"""What keeps a page from running what a visitor sent, without asking each
template to remember.

- **Escaping everywhere.** Flask escapes what an ``.html`` template prints.
  Here every template escapes, whatever its extension, except a plain text
  one (``.txt``, a mail body), where an entity would show as written.
- **``| safe`` trusts only markup.** Markup the code built on purpose
  (``Markup``, a template hook's output, ``tojson``, a form field) passes as
  it is. Any other string, a stored value most likely, is cleaned with the
  rich text rules (splent_framework.rich_text): its formatting stays, a
  script, an event handler or a ``javascript:`` link goes. A feature that
  needs raw HTML of its own builds it as Markup in Python, where the
  escaping of every value it puts in is visible.

SQL is the database layer's: the ORM and ``text()`` with bound parameters
send values apart from the statement, and the CLI's checks refuse a
statement built from a variable string (product:validate, feature:release).
Two things a request often chooses get a helper, so nobody builds SQL for
them:

- ``sort_by(query, requested, allowed)``: an order the request names
  (``?sort=-published_at``), taken only from the columns ``allowed`` maps,
  anything else the default.
- ``contains(column, text)``: a search inside a column, with the request's
  ``%`` and ``_`` searched for as themselves, not as wildcards.
"""

from __future__ import annotations

from markupsafe import Markup


def escapes(template_name: str | None) -> bool:
    """Whether the template ``template_name`` escapes what it prints: every
    one but a plain text template, and every template from a string."""
    if not template_name:
        return True
    return not template_name.lower().endswith(".txt")


def trusted_or_clean(value) -> Markup:
    """``| safe``: markup as it is, any other string cleaned as rich text."""
    if value is None:
        return Markup("")
    if hasattr(value, "__html__"):
        return Markup(value.__html__())
    from splent_framework.rich_text import sanitize_html

    return Markup(sanitize_html(str(value)))


def sort_by(query, requested: str | None, allowed: dict, default: str | None = None):
    """``query`` ordered as ``requested`` says, when it names a key of
    ``allowed`` (``{"title": Dataset.title, ...}``), a leading ``-`` for
    descending; else as ``default`` says, else as it was. A request never
    reaches the SQL: only the columns of ``allowed`` do."""
    for wanted in (requested, default):
        key = (wanted or "").strip()
        descending = key.startswith("-")
        column = allowed.get(key.lstrip("-")) if key else None
        if column is not None:
            return query.order_by(column.desc() if descending else column.asc())
    return query


def like_escaped(text: str, escape: str = "\\") -> str:
    """``text`` with LIKE's wildcards (``%``, ``_``) and the escape itself
    escaped, to be searched for as written."""
    return (
        str(text)
        .replace(escape, escape + escape)
        .replace("%", escape + "%")
        .replace("_", escape + "_")
    )


def contains(column, text: str):
    """The condition "``column`` contains ``text``", case as the column's
    collation says, with ``text`` taken literally."""
    return column.like(f"%{like_escaped(text)}%", escape="\\")
