"""What a feature lets other programs read.

Each one offers its lists and says who reads what in them; the feature that
serves them knows none::

    register_records(
        app,
        "meetings",
        _l("Meetings"),
        query=lambda user, period_id: MeetingsService.seen_by(user),
        rows=meeting_rows,
        key=Meeting.id,
        fields={"id": "integer", "title": "string", "starts_at": "date-time"},
    )

``query(user, period_id)`` is the query of what that account may read, the
same its screens show, or None when it reads nothing of it. ``rows(items,
period_id)`` gives a dict for each item of a page, where a date is a datetime
in UTC and an amount a Decimal. Only what is in ``fields`` goes out, whatever ``rows`` gives, so a column added to a table is not
published by accident.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal

__all__ = ["RecordList", "get_records", "on_records", "register_records"]

_KEY = "splent_records"
_NAME = re.compile(r"[a-z][a-z0-9_]*")
_TYPES = {"integer", "number", "string", "boolean", "date-time"}


@dataclass(frozen=True)
class RecordList:
    name: str
    label: object
    query: Callable
    rows: Callable
    #: A column that is unique and never null: the pages go by it.
    key: object
    fields: dict = field(default_factory=dict)

    def schema(self) -> dict:
        """The JSON Schema of a row."""
        properties = {name: _schema(kind) for name, kind in self.fields.items()}
        return {"type": "object", "properties": properties}

    def read(self, items, period_id) -> list[dict]:
        return [
            {name: _plain(row.get(name)) for name in self.fields}
            for row in self.rows(items, period_id)
        ]


def register_records(app, name, label, *, query, rows, key, fields) -> None:
    """Another one with the same ``name`` takes its place."""
    if not _NAME.fullmatch(name):
        raise ValueError(f"{name!r} is not a name for a list: small letters.")
    for kind in fields.values():
        if isinstance(kind, str) and kind not in _TYPES:
            raise ValueError(f"{kind!r} of {name} is none of {sorted(_TYPES)}.")
    kept, told = _of(app)
    kept[name] = RecordList(name, label, query, rows, key, dict(fields))
    for tell in told:
        tell(kept[name])


def get_records(app) -> list[RecordList]:
    return sorted(_of(app)[0].values(), key=lambda one: one.name)


def on_records(app, tell: Callable) -> None:
    """``tell(record_list)`` for each there is and for those still to come:
    the features start in any order."""
    kept, told = _of(app)
    told.append(tell)
    for one in list(kept.values()):
        tell(one)


def _of(app) -> tuple[dict, list]:
    return app.extensions.setdefault(_KEY, ({}, []))


def _plain(value):
    if isinstance(value, datetime):
        return f"{value:%Y-%m-%dT%H:%M:%SZ}"
    return float(value) if isinstance(value, Decimal) else value


def _schema(kind) -> dict:
    if isinstance(kind, dict):
        return kind
    if kind == "date-time":
        return {"type": ["string", "null"], "format": "date-time"}
    return {"type": [kind, "null"]}
