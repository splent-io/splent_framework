"""The template hook registry every product layout is composed through.

Features register hooks at import time, so each test saves and restores the
registry: clearing it alone would leave later tests, which import a feature
only once, with an empty registry.
"""

import pytest
from markupsafe import Markup

from splent_framework.hooks import template_hooks
from splent_framework.hooks.template_hooks import (
    clear_hooks,
    get_template_hooks,
    register_template_hook,
    remove_template_hook,
    render_template_hooks,
    replace_template_hook,
)


@pytest.fixture(autouse=True)
def isolated_hooks():
    saved = {name: list(pairs) for name, pairs in template_hooks._hooks.items()}
    template_hooks._hooks.clear()
    yield
    template_hooks._hooks.clear()
    template_hooks._hooks.update(saved)


def _says(text):
    def hook():
        return text

    hook.__name__ = f"says_{text}"
    return hook


class TestOrder:
    def test_hooks_render_lowest_order_first(self):
        late, early = _says("late"), _says("early")
        register_template_hook("home.section", late, order=200)
        register_template_hook("home.section", early, order=10)
        assert get_template_hooks("home.section") == [early, late]

    def test_ties_keep_registration_order(self):
        first, second, third = _says("1"), _says("2"), _says("3")
        register_template_hook("home.section", first)
        register_template_hook("home.section", second)
        register_template_hook("home.section", third)
        assert get_template_hooks("home.section") == [first, second, third]

    def test_order_then_registration(self):
        a, b, c, d = _says("a"), _says("b"), _says("c"), _says("d")
        register_template_hook("s", a, order=50)
        register_template_hook("s", b, order=10)
        register_template_hook("s", c, order=50)
        register_template_hook("s", d, order=10)
        assert get_template_hooks("s") == [b, d, a, c]

    def test_slots_are_independent(self):
        a, b = _says("a"), _says("b")
        register_template_hook("one", a)
        register_template_hook("two", b)
        assert get_template_hooks("one") == [a]
        assert get_template_hooks("two") == [b]


class TestChangingASlot:
    def test_replace_removes_every_previous_callback(self):
        register_template_hook("layout.footer", _says("a"))
        register_template_hook("layout.footer", _says("b"))
        refined = _says("refined")
        replace_template_hook("layout.footer", refined)
        assert get_template_hooks("layout.footer") == [refined]

    def test_remove_takes_out_only_that_callback(self):
        keep, drop = _says("keep"), _says("drop")
        register_template_hook("s", keep)
        register_template_hook("s", drop)
        remove_template_hook("s", drop)
        assert get_template_hooks("s") == [keep]

    def test_removing_from_an_unknown_slot_does_nothing(self):
        remove_template_hook("nobody.registered", _says("x"))
        assert get_template_hooks("nobody.registered") == []

    def test_clear_empties_every_slot(self):
        register_template_hook("s", _says("x"))
        clear_hooks()
        assert get_template_hooks("s") == []


class TestRendering:
    def test_an_unregistered_slot_renders_empty_markup(self):
        out = render_template_hooks("nobody.registered")
        assert isinstance(out, Markup)
        assert out == ""
        assert not out

    def test_render_joins_as_markup_in_order(self):
        register_template_hook("s", _says("<b>2</b>"), order=20)
        register_template_hook("s", lambda: Markup("<i>1</i>"), order=10)
        out = render_template_hooks("s")
        assert isinstance(out, Markup)
        assert out == "<i>1</i><b>2</b>"

    def test_hooks_that_decline_are_skipped(self):
        register_template_hook("s", lambda: None)
        register_template_hook("s", lambda: "")
        register_template_hook("s", _says("shown"))
        assert render_template_hooks("s") == "shown"

    def test_a_slot_where_every_hook_declines_is_empty(self):
        """Templates keep a built-in fallback on exactly this emptiness."""
        register_template_hook("home.hero", lambda: None)
        register_template_hook("home.hero", lambda: "")
        assert not render_template_hooks("home.hero")

    def test_markup_is_not_escaped_twice(self):
        register_template_hook("s", lambda: Markup("<p>&amp;</p>"))
        assert render_template_hooks("s") == "<p>&amp;</p>"
