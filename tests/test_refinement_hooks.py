"""Hook replacement by refiners (hooks/template_hooks.py).

Regression tests for the refinement study (refine_study/):

  e4_hooks, exp2_runtime
      replace_template_hook wiped every callback of the slot, the base's and
      everyone else's, and with two replacements the last one won in silence.
  exp3_hooks
      Whether signup's "Sign up" link survived auth_2fa's replacement of
      layout.navbar.anonymous depended on the load order.
  vF_cross_base_hook
      Two refiners of different bases replacing one global slot.

Callbacks now remember the feature that owns them (the feature whose code
registers them, else the feature of the callable, through partials). A refiner's replacement removes only its base's callbacks and its
own earlier ones, and must be declared in overrides.hooks. A request made
before the product's registry is ready waits until every feature is loaded.
Calls from outside any feature package behave as before.
"""

import pytest

from splent_framework.hooks import template_hooks
from splent_framework.hooks.template_hooks import (
    get_template_hooks,
    register_template_hook,
    render_template_hooks,
    replace_template_hook,
    resolve_pending_replacements,
    unreplaced_hook_overrides,
)
from splent_framework.managers.feature_loader import FeatureError
from splent_framework.refinement.registry import (
    RefinementEntry,
    clear_registry,
    get_registry,
)

AUTH = "splent_feature_auth"
TWOFA = "splent_feature_auth_2fa"
SIGNUP = "splent_feature_signup"
EDITIONS = "splent_feature_editions"
EDITIONS_X = "splent_feature_editions_x"
SLOT = "layout.navbar.anonymous"


@pytest.fixture(autouse=True)
def isolated():
    saved = (
        {name: list(pairs) for name, pairs in template_hooks._hooks.items()},
        list(template_hooks._pending),
        set(template_hooks._replaced),
    )
    template_hooks.clear_hooks()
    clear_registry()
    yield get_registry()
    template_hooks.clear_hooks()
    clear_registry()
    template_hooks._hooks.update(saved[0])
    template_hooks._pending.extend(saved[1])
    template_hooks._replaced.update(saved[2])


def says(feature, text):
    """A hook callback defined in ``splent_io.<feature>.hooks``."""

    def hook():
        return text

    hook.__module__ = f"splent_io.{feature}.hooks"
    hook.__name__ = f"says_{text}"
    return hook


def product(registry, *refiners, ready=True, also=()):
    """A product with AUTH and SIGNUP, plus refiners given as
    (name, base, declared hooks)."""
    features = {AUTH, SIGNUP, EDITIONS, *also}
    for name, base, hooks in refiners:
        features.add(name)
        registry.register_refiner(name, base)
        for hook in hooks:
            registry.register(
                RefinementEntry(
                    refiner=name,
                    base=base,
                    category="hook",
                    target=hook,
                    action="replace",
                )
            )
    registry.set_features({f: f"splent_io.{f}" for f in features})
    if ready:
        registry.mark_ready()


def rendered(slot=SLOT):
    return str(render_template_hooks(slot))


class TestReplacementScope:
    def test_a_replacement_removes_only_the_base_callbacks(self, isolated):
        """e4 'r1 adds, then r2 replaces': it used to wipe base AND r1."""
        product(isolated, (TWOFA, AUTH, [SLOT]))
        register_template_hook(SLOT, says(AUTH, "[auth: Log in]"))
        register_template_hook(SLOT, says(SIGNUP, "[signup: Sign up]"))
        replace_template_hook(SLOT, says(TWOFA, "[2fa: Log in with 2FA]"))

        assert rendered() == "[signup: Sign up][2fa: Log in with 2FA]"

    @pytest.mark.parametrize("signup_first", [True, False])
    def test_the_result_no_longer_depends_on_load_order(self, isolated, signup_first):
        """exp3: signup's link vanished when it loaded before auth_2fa."""
        product(isolated, (TWOFA, AUTH, [SLOT]))
        register_template_hook(SLOT, says(AUTH, "[login]"))
        steps = [
            lambda: register_template_hook(SLOT, says(SIGNUP, "[signup]")),
            lambda: replace_template_hook(SLOT, says(TWOFA, "[2fa]")),
        ]
        for step in steps if signup_first else reversed(steps):
            step()

        assert sorted(f() for f in get_template_hooks(SLOT)) == ["[2fa]", "[signup]"]

    def test_a_later_addition_survives(self, isolated):
        product(isolated, (TWOFA, AUTH, [SLOT]))
        register_template_hook(SLOT, says(AUTH, "[base]"))
        replace_template_hook(SLOT, says(TWOFA, "[2fa]"))
        register_template_hook(SLOT, says(SIGNUP, "[signup]"))
        assert rendered() == "[2fa][signup]"

    def test_the_callers_own_earlier_callbacks_go_too(self, isolated):
        product(isolated, (TWOFA, AUTH, [SLOT]))
        register_template_hook(SLOT, says(TWOFA, "[2fa-old]"))
        replace_template_hook(SLOT, says(TWOFA, "[2fa-new]"))
        register_template_hook(SLOT, says(TWOFA, "[2fa-later]"))
        assert rendered() == "[2fa-new][2fa-later]"

    def test_refiners_of_different_bases_compose_on_a_global_slot(self, isolated):
        """vF: auth_2fa and a refiner of editions both replace the sidebar."""
        sidebar = "layout.authenticated_sidebar"
        product(
            isolated,
            (TWOFA, AUTH, [sidebar]),
            (EDITIONS_X, EDITIONS, [sidebar]),
        )
        register_template_hook(sidebar, says(AUTH, "[auth]"))
        register_template_hook(sidebar, says(EDITIONS, "[editions]"))
        register_template_hook(sidebar, says(SIGNUP, "[signup]"))
        replace_template_hook(sidebar, says(TWOFA, "[2fa]"))
        replace_template_hook(sidebar, says(EDITIONS_X, "[editions-x]"))

        assert rendered(sidebar) == "[signup][2fa][editions-x]"

    def test_the_replacement_keeps_its_order(self, isolated):
        product(isolated, (TWOFA, AUTH, [SLOT]))
        register_template_hook(SLOT, says(SIGNUP, "[signup]"), order=50)
        replace_template_hook(SLOT, says(TWOFA, "[2fa]"), order=10)
        assert rendered() == "[2fa][signup]"


class TestDeclarations:
    def test_an_undeclared_replacement_is_refused(self, isolated):
        product(isolated, (TWOFA, AUTH, []))
        register_template_hook(SLOT, says(AUTH, "[base]"))
        with pytest.raises(FeatureError) as raised:
            replace_template_hook(SLOT, says(TWOFA, "[2fa]"))
        assert str(raised.value) == (
            "splent_feature_auth_2fa replaces the hook slot "
            "layout.navbar.anonymous without declaring it. Add "
            '{ target = "layout.navbar.anonymous" } to '
            "[tool.splent.refinement.overrides] hooks in its pyproject.toml, or "
            "add to the slot with register_template_hook instead."
        )
        assert rendered() == "[base]"

    def test_a_feature_that_refines_nothing_cannot_replace(self, isolated):
        product(isolated)
        with pytest.raises(FeatureError) as raised:
            replace_template_hook(SLOT, says(SIGNUP, "[signup]"))
        message = str(raised.value)
        assert message.startswith(
            "splent_feature_signup replaces the hook slot layout.navbar.anonymous, "
            "but it declares no refinement."
        )
        assert "register_template_hook" in message

    def test_outside_any_feature_the_slot_is_replaced_whole(self, isolated):
        product(isolated, (TWOFA, AUTH, [SLOT]))
        register_template_hook(SLOT, says(AUTH, "[base]"))
        register_template_hook(SLOT, says(SIGNUP, "[signup]"))

        def from_a_script():
            return "[script]"

        replace_template_hook(SLOT, from_a_script)
        assert rendered() == "[script]"


class TestBeforeTheRegistryIsReady:
    def test_a_feature_request_waits_for_the_product(self, isolated):
        register_template_hook(SLOT, says(TWOFA, "[2fa-early]"))
        register_template_hook(SLOT, says(AUTH, "[base]"))
        replace_template_hook(SLOT, says(TWOFA, "[2fa]"))
        register_template_hook(SLOT, says(TWOFA, "[2fa-after]"))
        register_template_hook(SLOT, says(SIGNUP, "[signup]"))

        # Nothing happens while no product has booted.
        assert rendered() == "[2fa-early][base][2fa-after][signup]"

        product(isolated, (TWOFA, AUTH, [SLOT]))
        resolve_pending_replacements()

        # The replacement keeps the place of the call that asked for it.
        assert rendered() == "[2fa][2fa-after][signup]"
        assert template_hooks._pending == []

    def test_an_undeclared_pending_request_fails_the_start(self, isolated):
        replace_template_hook(SLOT, says(TWOFA, "[2fa]"))
        product(isolated, (TWOFA, AUTH, []))
        with pytest.raises(FeatureError, match="without declaring it"):
            resolve_pending_replacements()

    def test_a_request_from_a_feature_outside_the_product_is_dropped(self, isolated):
        register_template_hook(SLOT, says(AUTH, "[base]"))
        replace_template_hook(SLOT, says("splent_feature_elsewhere", "[x]"))
        product(isolated)
        resolve_pending_replacements()
        assert rendered() == "[base]"
        assert template_hooks._pending == []

    def test_requests_wait_while_the_registry_is_not_ready(self, isolated):
        replace_template_hook(SLOT, says(TWOFA, "[2fa]"))
        resolve_pending_replacements()
        assert len(template_hooks._pending) == 1


class TestNeverReplaced:
    def test_declared_overrides_never_replaced_are_listed(self, isolated):
        product(
            isolated,
            (TWOFA, AUTH, [SLOT, "layout.footer"]),
        )
        replace_template_hook(SLOT, says(TWOFA, "[2fa]"))
        missing = unreplaced_hook_overrides(isolated)
        assert [(e.refiner, e.target) for e in missing] == [(TWOFA, "layout.footer")]

    def test_clear_hooks_forgets_everything(self, isolated):
        replace_template_hook(SLOT, says(TWOFA, "[2fa]"))
        template_hooks.clear_hooks()
        assert template_hooks._pending == []
        assert template_hooks._replaced == set()
        assert get_template_hooks(SLOT) == []


def run_as(module, source, **names):
    """Run ``source`` as if it were the body of ``module`` (a hooks.py)."""
    scope = {"__name__": module, **names}
    exec(compile(source, f"<{module}>", "exec"), scope)
    return scope


class TestWhoCalls:
    """The owner of a callback, and the feature asking for a replacement, is
    the module whose code makes the call. The callable's own module is only a
    fallback, read after unwrapping partials and wrappers."""

    def test_a_partial_registered_by_a_feature_belongs_to_it(self, isolated):
        import functools

        def label(text):
            return text

        run_as(
            f"splent_io.{AUTH}.hooks",
            "register_template_hook(SLOT, functools.partial(label, '[base]'))",
            register_template_hook=register_template_hook,
            functools=functools,
            label=label,
            SLOT=SLOT,
        )
        product(isolated, (TWOFA, AUTH, [SLOT]))
        replace_template_hook(SLOT, says(TWOFA, "[2fa]"))
        assert rendered() == "[2fa]"

    def test_a_partial_of_a_feature_function_belongs_to_that_feature(self, isolated):
        import functools

        def base(text):
            return text

        base.__module__ = f"splent_io.{AUTH}.hooks"
        register_template_hook(SLOT, functools.partial(base, "[base]"))
        product(isolated, (TWOFA, AUTH, [SLOT]))
        replace_template_hook(SLOT, says(TWOFA, "[2fa]"))
        assert rendered() == "[2fa]"

    def test_a_feature_replacing_with_a_partial_is_checked(self, isolated):
        import functools

        def cb(text):
            return text

        register_template_hook(SLOT, says(AUTH, "[base]"))
        product(isolated)
        with pytest.raises(FeatureError, match="declares no refinement"):
            run_as(
                f"splent_io.{SIGNUP}.hooks",
                "replace_template_hook(SLOT, functools.partial(cb, '[x]'))",
                replace_template_hook=replace_template_hook,
                functools=functools,
                cb=cb,
                SLOT=SLOT,
            )
        assert rendered() == "[base]"

    def test_replacements_wait_while_the_product_is_loading(self, isolated):
        """The boot imports some features early, for its checks. A
        replacement asked for then waits until every feature has loaded."""
        product(isolated, (TWOFA, AUTH, [SLOT]))
        isolated.begin_loading()
        replace_template_hook(SLOT, says(TWOFA, "[2fa]"))
        register_template_hook(SLOT, says(AUTH, "[base]"))
        assert rendered() == "[base]"

        isolated.end_loading()
        resolve_pending_replacements()
        assert rendered() == "[2fa]"


class TestModuleOwner:
    def test_owners(self):
        from splent_framework.refinement.registry import module_owner

        assert module_owner(f"splent_io.{AUTH}.hooks") == AUTH
        assert module_owner(f"splent_io.{AUTH}") == AUTH
        assert module_owner("innosoft_app.hooks") == "innosoft_app"
        assert module_owner("innosoft_app") == "innosoft_app"
        assert module_owner("functools") == "functools"
        assert module_owner("") == ""
