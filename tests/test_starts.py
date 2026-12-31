"""One thing started from another, neither knowing the other."""

from types import SimpleNamespace

import pytest
from werkzeug.datastructures import MultiDict

from splent_framework import starts

ANA = SimpleNamespace(id=1)


@pytest.fixture(autouse=True)
def things(monkeypatch):
    for name, empty in (("_starts", {}), ("_sources", {}), ("_takers", [])):
        monkeypatch.setattr(starts, name, empty)
    there = {
        (key, id): SimpleNamespace(key=key, id=id, item=f"{key} {id}")
        for key, id in (("task", 1), ("task", 2), ("note", 1))
    }
    monkeypatch.setattr(starts, "resolve_target", lambda key, id: there.get((key, id)))
    monkeypatch.setattr(starts, "target_of", lambda item: item)
    return there


def _from(*pairs):
    return MultiDict([("from", pair) for pair in pairs])


def test_the_links_say_what_it_starts_from(things):
    starts.register_start("report", "New report", lambda: "/reports/new")
    starts.register_start("bill", "New bill", lambda: "/b", may=lambda user: False)
    [alone] = starts.start_links(ANA)
    assert (alone.label, alone.url) == ("New report", "/reports/new")
    [link] = starts.start_links(ANA, things["task", 1], things["task", 2])
    assert link.page == "/reports/new"
    assert link.url == "/reports/new?from=task:1&from=task:2"


def test_what_comes_along(things):
    used, taken = [], []
    starts.register_start_source(
        "task",
        lambda items, user: {"title": " and ".join(items)} if user is ANA else None,
        lambda items, made, user: used.append((items, made)),
    )
    starts.register_start_taker(lambda made, values, user: taken.append(made))
    args = _from("task:1", "task:2", "task:1")
    start = starts.started_from(args, ANA)
    assert start.values == {"title": "task 1 and task 2"}
    start.finish("report", "version")
    assert used == [(["task 1", "task 2"], "report")]
    assert taken == ["report", "version"]
    assert starts.asks_to_start(args)
    assert starts.started_from(args, SimpleNamespace(id=2)) is None


@pytest.mark.parametrize(
    "pairs",
    [
        (),
        ("task:9",),
        ("task:1", "note:1"),
        ("note:1",),
        ("task",),
        ("task:-1",),
        ("task:²",),
        ("task:99999999999999",),
        tuple(f"task:{n}" for n in range(60)),
    ],
)
def test_nothing_comes_from_what_cannot_be(pairs):
    starts.register_start_source("task", lambda items, user: {})
    assert starts.started_from(_from(*pairs), ANA) is None
