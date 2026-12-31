"""One way to page a list of a page (an admin table, a public listing).

Seven features drew their own table of everything there was (users,
messages, applications, comments, media, answers, the curation queue) and
eight paged by hand, each its own way. A view pages its query::

    page = page_of(ContactMessage.query.order_by(ContactMessage.created_at.desc()))
    return render_template("contact/admin/list.html", page=page)

and the template draws the rows and the pager under them::

    {% for message in page.items %} ... {% endfor %}
    {{ pager(page) }}

- ``page`` and ``per_page`` come from the request, read leniently: a page
  that is not a number is the first, one past the end is the last, and
  ``per_page`` stays within 1 and ``most``.
- The order must be total (it ends in a unique column) or rows can move
  between pages.
- ``pager()`` draws Bootstrap's pagination, in the page's language, with
  the request's other arguments kept (a filter, a search); nothing for a
  list of one page.

The API's lists page by cursor instead (splent_framework.api.paginate).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from urllib.parse import urlencode

from flask import has_request_context, request
from markupsafe import Markup, escape

DEFAULT_PER_PAGE = 25
MOST_PER_PAGE = 100


def _number(raw, default: int) -> int:
    try:
        return int(raw)
    except (TypeError, ValueError):
        return default


@dataclass
class PageOf:
    items: list
    page: int
    per_page: int
    total: int

    @property
    def pages(self) -> int:
        return max(1, math.ceil(self.total / self.per_page))

    @property
    def has_prev(self) -> bool:
        return self.page > 1

    @property
    def has_next(self) -> bool:
        return self.page < self.pages

    @property
    def first(self) -> int:
        """The position of the first row shown, from 1 (0 when none)."""
        return (self.page - 1) * self.per_page + 1 if self.total else 0

    @property
    def last(self) -> int:
        return min(self.page * self.per_page, self.total)

    def url(self, page: int) -> str:
        """This address on ``page``, with the request's other arguments."""
        args = request.args.to_dict(flat=False) if has_request_context() else {}
        args["page"] = [str(page)]
        path = request.script_root + request.path if has_request_context() else ""
        return f"{path}?{urlencode(args, doseq=True)}"


def page_of(
    query,
    per_page: int | None = None,
    page: int | None = None,
    most: int = MOST_PER_PAGE,
) -> PageOf:
    """The page of ``query`` the request asks for."""
    args = request.args if has_request_context() else {}
    size = per_page or _number(args.get("per_page"), DEFAULT_PER_PAGE)
    size = min(max(size, 1), most)
    total = query.order_by(None).count()
    pages = max(1, math.ceil(total / size))
    number = page or _number(args.get("page"), 1)
    number = min(max(number, 1), pages)
    items = query.limit(size).offset((number - 1) * size).all()
    return PageOf(items=items, page=number, per_page=size, total=total)


def _text(text: str, **values) -> str:
    try:
        from flask_babel import gettext

        return gettext(text, **values)
    except Exception:  # no Babel in this app
        return text % values if values else text


def _window(page: int, pages: int, around: int = 2) -> list[int | None]:
    """The page numbers shown, None for a gap: the first, the last and
    ``around`` on each side of the current one."""
    shown = {1, pages, *range(page - around, page + around + 1)}
    numbers = sorted(n for n in shown if 1 <= n <= pages)
    window: list[int | None] = []
    for number in numbers:
        if window and number - window[-1] > 1:
            window.append(None)
        window.append(number)
    return window


def pager(page: PageOf, label: str | None = None) -> Markup:
    """The pagination under a list, or nothing for one page."""
    if page.pages <= 1:
        return Markup("")
    name = label or _text("Pages")
    parts = [
        f'<nav class="splent-pager d-flex flex-wrap align-items-center '
        f'justify-content-between gap-2 mt-3" aria-label="{escape(name)}">',
        '<p class="text-muted small mb-0">'
        + escape(
            _text(
                "%(first)s to %(last)s of %(total)s",
                first=page.first,
                last=page.last,
                total=page.total,
            )
        )
        + "</p>",
        '<ul class="pagination pagination-sm mb-0">',
    ]

    def item(number, text, disabled=False, current=False, rel=None, aria=None):
        classes = (
            "page-item"
            + (" disabled" if disabled else "")
            + (" active" if current else "")
        )
        if disabled or current:
            extra = ' aria-current="page"' if current else ' aria-disabled="true"'
            return (
                f'<li class="{classes}"><span class="page-link"{extra}>'
                f"{escape(text)}</span></li>"
            )
        attrs = f' rel="{rel}"' if rel else ""
        attrs += f' aria-label="{escape(aria)}"' if aria else ""
        return (
            f'<li class="{classes}"><a class="page-link" '
            f'href="{escape(page.url(number))}"{attrs}>{escape(text)}</a></li>'
        )

    parts.append(
        item(
            page.page - 1,
            _text("Previous"),
            disabled=not page.has_prev,
            rel="prev",
        )
    )
    for number in _window(page.page, page.pages):
        if number is None:
            parts.append(
                '<li class="page-item disabled"><span class="page-link">…</span></li>'
            )
        else:
            parts.append(
                item(
                    number,
                    str(number),
                    current=number == page.page,
                    aria=_text("Page %(number)s", number=number),
                )
            )
    parts.append(
        item(page.page + 1, _text("Next"), disabled=not page.has_next, rel="next")
    )
    parts.append("</ul></nav>")
    return Markup("".join(parts))
