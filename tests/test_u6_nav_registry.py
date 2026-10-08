"""The public main navigation, composed from the features a product selects.

These pin what feature-nav.md promises: registration is idempotent by key,
entries sort by (order, label), and resolve_children never raises, whatever
a feature's children callable does.
"""

import pytest

from splent_framework.nav import nav_registry
from splent_framework.nav.nav_registry import (
    get_nav_items,
    register_nav_item,
    resolve_children,
)


@pytest.fixture(autouse=True)
def isolated_registry():
    """Features register their entries at import time, so the registry is
    saved and restored rather than only cleared: emptying it would leave
    later tests without the entries their features registered once."""
    saved = dict(nav_registry._nav_items)
    nav_registry._nav_items.clear()
    yield
    nav_registry._nav_items.clear()
    nav_registry._nav_items.update(saved)


class TestRegistering:
    def test_the_same_key_registered_twice_keeps_the_last(self):
        register_nav_item("news", "News", "/news")
        register_nav_item("news", "Blog", "/blog")

        (item,) = get_nav_items()
        assert item["label"] == "Blog"
        assert item["href"] == "/blog"

    def test_items_sort_by_order_then_label(self):
        register_nav_item("c", "Zeta", "/z", order=10)
        register_nav_item("b", "Beta", "/b", order=20)
        register_nav_item("a", "Alpha", "/a", order=20)

        assert [i["key"] for i in get_nav_items()] == ["c", "a", "b"]

    def test_the_default_order_is_100(self):
        register_nav_item("late", "Late", "/late")
        register_nav_item("early", "Early", "/early", order=99)
        assert [i["key"] for i in get_nav_items()] == ["early", "late"]


class TestChildren:
    def test_no_children_is_a_plain_link(self):
        assert resolve_children({"children": None}) == []
        assert resolve_children({}) == []

    def test_a_static_list_is_returned(self):
        item = {"children": [{"label": "2026", "href": "/e/2026"}]}
        assert resolve_children(item) == [
            {"label": "2026", "href": "/e/2026", "current": False}
        ]

    def test_a_callable_is_resolved_on_every_call(self):
        calls = []

        def children():
            calls.append(1)
            return [{"label": "x", "href": "/x"}]

        resolve_children({"children": children})
        resolve_children({"children": children})
        assert len(calls) == 2

    def test_a_generator_is_accepted(self):
        def children():
            yield {"label": "x", "href": "/x"}

        assert resolve_children({"children": children}) == [
            {"label": "x", "href": "/x", "current": False}
        ]

    def test_a_callable_children_that_raises_renders_a_plain_link(self):
        def explode():
            raise RuntimeError("no table yet")

        assert resolve_children({"children": explode}) == []

    @pytest.mark.parametrize("value", [5, 3.2, object(), True])
    def test_children_that_are_not_a_list_render_a_plain_link(self, value):
        assert resolve_children({"children": lambda: value}) == []
        assert resolve_children({"children": value}) == []

    def test_an_iteration_that_fails_part_way_renders_a_plain_link(self):
        def children():
            yield {"label": "x", "href": "/x"}
            raise RuntimeError("the cursor closed")

        assert resolve_children({"children": children}) == []

    def test_only_well_formed_children_survive(self):
        item = {
            "children": [
                {"label": "ok", "href": "/ok"},
                {"label": "no href"},
                {"href": "/no-label"},
                {"label": "", "href": "/empty"},
                "a string",
                None,
                ("label", "href"),
            ]
        }
        assert resolve_children(item) == [
            {"label": "ok", "href": "/ok", "current": False}
        ]

    def test_current_is_a_bool(self):
        item = {
            "children": [
                {"label": "a", "href": "/a", "current": "yes"},
                {"label": "b", "href": "/b", "current": 0},
                {"label": "c", "href": "/c"},
            ]
        }
        assert [c["current"] for c in resolve_children(item)] == [True, False, False]
