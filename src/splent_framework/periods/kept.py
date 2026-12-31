"""What a period leaves: some figures to compare it with others, and its files
to take away.

Each feature says its own, and whoever keeps the periods asks them all::

    register_period_figure("essays", _l("Essays"), count_essays)
    register_period_content("essays", _l("Essays"), essays_of)

``count_essays(period_id)`` gives a number, None when there is none to give.
``essays_of(period_id)`` gives pairs of a name and what it holds, as
``splent_framework.archives`` takes them. They go in a folder with its label.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass


@dataclass(frozen=True)
class _Kept:
    key: str
    label: object
    of: Callable
    order: int


_figures: dict[str, _Kept] = {}
_contents: dict[str, _Kept] = {}


def register_period_figure(
    key: str, label, value: Callable, *, order: int = 100
) -> None:
    """Another one with the same ``key`` takes its place."""
    _figures[key] = _Kept(key, label, value, order)


def register_period_content(
    key: str, label, entries: Callable, *, order: int = 100
) -> None:
    """Another one with the same ``key`` takes its place."""
    _contents[key] = _Kept(key, label, entries, order)


def period_figures(period_ids) -> list[tuple[str, list]]:
    """Each figure as its label and its value in each period, without the
    ones that none of them has."""
    rows = [
        (str(figure.label), [figure.of(id) for id in period_ids])
        for figure in _sorted(_figures)
    ]
    return [(label, values) for label, values in rows if any(v for v in values)]


def period_contents(period_id: int) -> Iterator[tuple]:
    """Everything of a period, for ``send_archive``. Whoever asks has checked
    that the person may see it all."""
    for content in _sorted(_contents):
        folder = str(content.label).replace("/", "_")
        for name, held in content.of(period_id):
            yield f"{folder}/{name}", held


def clear_period_kept() -> None:
    """Forget it all. For tests and process re-initialisation."""
    _figures.clear()
    _contents.clear()


def _sorted(kept: dict[str, _Kept]) -> list[_Kept]:
    return sorted(kept.values(), key=lambda k: (k.order, k.key))
