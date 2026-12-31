"""A table for a spreadsheet, as CSV.

::

    return send_sheet("hours.csv", [_("Name"), _("Hours")], rows)

``as_sheet`` gives the text, to put it in an archive, and ``read_sheet`` reads
one back, as it came out of here or saved again by a spreadsheet::

    for name, hours in read_sheet(request.files["sheet"].read(), most=500)[1:]:
"""

from __future__ import annotations

import csv
import io
from collections.abc import Iterable
from datetime import datetime

from flask import Response
from flask_babel import gettext as _

from splent_framework.archives import safe_name

#: What makes a spreadsheet run a cell as a formula.
FORMULA = ("=", "+", "-", "@", "\t", "\r")
#: What a sheet that comes in may weigh.
MAX_BYTES = 5 * 1024 * 1024


class SheetError(ValueError):
    """The sheet cannot be read. Its text is for the person."""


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


def read_sheet(data: bytes, *, most: int) -> list[list[str]]:
    """The rows of a CSV, the titles and the empty ones included, so that
    their numbers are the ones of the file. ``most`` does not count the
    titles. SheetError if it cannot be read."""
    if len(data) > MAX_BYTES:
        raise SheetError(_("The file is too big."))
    if b"\0" in data:
        raise SheetError(_("Use a CSV."))
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        # What Excel writes on Windows when it saves a CSV.
        text = data.decode("cp1252", errors="replace")
    titles = text.lstrip().partition("\n")[0]
    mark = max(";,\t", key=titles.count)
    try:
        rows = list(csv.reader(io.StringIO(text, newline=""), delimiter=mark))
    except csv.Error as error:
        raise SheetError(_("That file cannot be read as a spreadsheet.")) from error
    if len(rows) > most + 1:
        raise SheetError(_("There are more than %(number)d rows.", number=most))
    return [[_read(cell) for cell in row] for row in rows]


def _read(cell: str) -> str:
    """Without the quote ``_cell`` puts before what would be a formula."""
    return cell[1:] if cell[:1] == "'" and cell[1:2] in FORMULA else cell


def _cell(value):
    if value is None:
        return ""
    if isinstance(value, datetime):
        from splent_framework.dates import to_field

        return to_field(value).replace("T", " ")
    if isinstance(value, (int, float)) or type(value).__name__ == "Decimal":
        return value
    text = str(value)
    return f"'{text}" if text[:1] in FORMULA else text
