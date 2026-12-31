"""A table for a spreadsheet, as CSV.

::

    return send_sheet("hours.csv", [_("Name"), _("Hours")], rows)

``as_sheet`` gives the text, to put it in an archive.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Iterable
from datetime import datetime

from flask import Response

from splent_framework.archives import safe_name


def as_sheet(header: Iterable, rows: Iterable[Iterable]) -> str:
    """With ``;`` and a mark, or a spreadsheet reads it in one column and the
    accents wrong. What people wrote is never run as a formula."""
    out = io.StringIO()
    writer = csv.writer(out, delimiter=";")
    writer.writerow([_cell(value) for value in header])
    writer.writerows([_cell(value) for value in row] for row in rows)
    return "\ufeff" + out.getvalue()


def send_sheet(name: str, header: Iterable, rows: Iterable[Iterable]) -> Response:
    answer = Response(as_sheet(header, rows), mimetype="text/csv")
    answer.headers.set("Content-Disposition", "attachment", filename=safe_name(name))
    answer.headers["Cache-Control"] = "private, no-store"
    return answer


def _cell(value):
    if value is None:
        return ""
    if isinstance(value, datetime):
        from splent_framework.dates import to_field

        return to_field(value).replace("T", " ")
    if isinstance(value, (int, float)) or type(value).__name__ == "Decimal":
        return value
    text = str(value)
    return f"'{text}" if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text
