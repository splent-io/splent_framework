# splent_framework/template_hooks.py
#
# NOTE: _hooks is a module-level registry populated once at app startup
# (during feature registration) and read-only during request handling.
# It is NOT thread-safe for concurrent writes; do not call
# register_template_hook() from request handlers or background threads.
"""Named template slots that features fill with callbacks.

Each callback remembers the feature that owns it: the feature whose code
calls ``register_template_hook`` (``splent_io.splent_feature_auth.hooks``
belongs to ``splent_feature_auth``), whatever callable it passes, so a
``functools.partial`` or a wrapper made in another module still belongs to
the feature that registers it. When the call does not come from a feature
(a test, a script, a product module), the owner is the feature of the
callable itself, read after unwrapping partials and ``__wrapped__``, and
otherwise the top-level package of the caller. Such an owner is never a
feature, so no refiner's replacement removes its callbacks.

``register_template_hook`` adds to a slot. ``replace_template_hook`` is how
a refiner takes over the part of a slot its base fills. It removes the
callbacks of the base (and the refiner's own earlier ones), keeps everyone
else's, and adds the new one. The refiner must list the slot in
``[tool.splent.refinement.overrides] hooks``. A replacement requested before
the product's refinement registry is ready, or while the product is still
loading its features, waits until every feature has loaded (see
:func:`resolve_pending_replacements`), so it always finds the callbacks of
its base in the slot.
"""

import functools
import itertools
import logging
from typing import NamedTuple

logger = logging.getLogger(__name__)


class _Callback(NamedTuple):
    order: int
    func: object
    owner: str
    seq: int


class _Request(NamedTuple):
    name: str
    func: object
    order: int
    feature: str
    seq: int


# Each slot holds _Callback entries; get_template_hooks returns the funcs
# sorted by order (lower first), so slots like "home.section" compose
# features in a deterministic order regardless of feature load order. Equal
# orders keep the order of the calls (seq), and a replacement that waited
# keeps the place of the call that asked for it.
_hooks: dict[str, list] = {}
# Replacements asked for before the refinement registry was ready.
_pending: list[_Request] = []
# (feature, slot) pairs a declared refiner has replaced.
_replaced: set[tuple[str, str]] = set()
_sequence = itertools.count()


def register_template_hook(name: str, func, order: int = 100) -> None:
    """Append a callback to a named hook slot (additive).

    order: lower renders first within the slot (default 100).
    """
    owner = _owner(func, _calling_module())
    _hooks.setdefault(name, []).append(_Callback(order, func, owner, next(_sequence)))


def replace_template_hook(name: str, func, order: int = 100) -> None:
    """Take over the callbacks the caller's base puts in a hook slot.

    Used by refinement features to override a base feature's hook content.
    The caller is the feature whose code calls this function, whatever
    callable it passes (when the call comes from outside any feature, the
    feature of ``func`` itself, after unwrapping partials and wrappers). It
    must be a refiner that lists ``name`` in
    ``[tool.splent.refinement.overrides] hooks``; the callbacks of the
    feature it refines, and its own earlier ones, are removed, everyone
    else's stay, and ``func`` is added.

    Before a product's refinement registry is ready (a feature's hooks.py
    imported ahead of the boot), and while the product loads its features,
    the request is recorded and applied once every feature has loaded. A
    call from outside any feature package (a test, a script, a product
    module) replaces every callback of the slot, as it always did. A call
    from a feature the booted product does not list is ignored with a
    warning.

    Raises
    ------
    FeatureError
        When the calling feature did not declare the override.
    """
    from splent_framework.refinement.registry import get_registry

    registry = get_registry()
    caller = _calling_module()
    feature = registry.feature_of_module(caller) or registry.feature_of_module(
        _module(func)
    )
    if feature is None:
        stray = _stray_feature(registry, caller)
        if stray:
            logger.warning(
                "Ignoring the replacement of the hook slot %s by %s, which is "
                "not a feature of this product.",
                name,
                stray,
            )
            return
        _hooks[name] = [_Callback(order, func, _owner(func, caller), next(_sequence))]
        return
    if not registry.ready or registry.loading:
        _pending.append(_Request(name, func, order, feature, next(_sequence)))
        return
    _replace(registry, name, func, order, feature)


def remove_template_hook(name: str, func) -> None:
    """Remove a specific callback from a hook slot."""
    if name in _hooks:
        _hooks[name] = [entry for entry in _hooks[name] if entry[1] is not func]


class _Trusted:
    """A hook answering its HTML as Markup: a hook's output is markup the
    feature's own code drew (an autoescaped template, mostly), so the page
    takes it as such, and ``| safe`` on it changes nothing. A hook that
    answers data rather than HTML (a list, a dict) answers it untouched.
    It stands for the function it wraps: equal to it, with its name."""

    def __init__(self, func):
        self.func = func

    def __call__(self, *args, **kwargs):
        from markupsafe import Markup

        out = self.func(*args, **kwargs)
        if isinstance(out, str) and not isinstance(out, Markup):
            return Markup(out)
        return out

    def __eq__(self, other):
        return self.func == getattr(other, "func", other)

    def __hash__(self):
        return hash(self.func)

    def __getattr__(self, name):
        return getattr(self.func, name)

    def __repr__(self):
        return f"<hook {self.func!r}>"


def get_template_hooks(name: str, skip_owners=frozenset()) -> list:
    """Callbacks for a slot, ordered by their registration `order`, each
    answering its HTML as Markup (_Trusted). Those of the features in
    ``skip_owners`` are left out.

    In a request, the features that own them count as drawn in the page,
    for its Content-Security-Policy (managers/csp.py): the template calls
    every callback it gets.
    """
    entries = sorted(
        (entry for entry in _hooks.get(name, []) if entry.owner not in skip_owners),
        key=_sort_key,
    )
    for entry in entries:
        _painted(entry)
    return [_Trusted(entry[1]) for entry in entries]


def render_template_hooks(name: str):
    """Call every callback of a slot and join what they return.

    Returns Markup so it drops straight into an autoescaped template. An
    empty string means nobody rendered anything for the slot, whether no
    feature registered or every registered feature declined (a hook that
    returns "" or None on pages it does not apply to). Templates use that
    emptiness to keep a built-in fallback: ``{% set hero =
    render_template_hooks("home.hero") %}{% if hero %}{{ hero }}{% else %}…``.
    """
    from markupsafe import Markup

    parts = []
    for entry in sorted(_hooks.get(name, []), key=_sort_key):
        out = entry[1]()
        if out:
            # Only a callback that drew something counts as drawn in the page.
            _painted(entry)
            parts.append(str(out))
    return Markup("".join(parts))


def clear_hooks() -> None:
    """Remove all registered hooks. Intended for use in test teardown."""
    _hooks.clear()
    _pending.clear()
    _replaced.clear()


def resolve_pending_replacements() -> None:
    """Apply the replacements asked for before the registry was ready.

    Called by the FeatureManager once every feature has loaded. A request
    from a feature outside the booted product is dropped. Nothing happens
    while no product has made the registry ready, nor while it is loading.

    Raises
    ------
    FeatureError
        Listing every request whose feature did not declare the override.
    """
    from splent_framework.refinement.registry import get_registry

    registry = get_registry()
    if not registry.ready or registry.loading or not _pending:
        return
    FeatureError = _feature_error()
    requests = list(_pending)
    _pending.clear()
    problems = []
    for request in requests:
        if not registry.is_product_feature(request.feature):
            logger.debug(
                "Dropping the replacement of %s by %s, which is not a feature "
                "of this product.",
                request.name,
                request.feature,
            )
            continue
        try:
            _replace(
                registry,
                request.name,
                request.func,
                request.order,
                request.feature,
                before=request.seq,
            )
        except FeatureError as e:
            problems.append(str(e))
    if problems:
        raise FeatureError(
            "Some hook replacements cannot be applied."
            + "".join(f"\n  - {p}" for p in problems)
        )


def unreplaced_hook_overrides(registry) -> list:
    """Declared hook overrides whose refiner never called replace_template_hook."""
    return [
        entry
        for entry in registry.all_entries()
        if entry.category == "hook" and (entry.refiner, entry.target) not in _replaced
    ]


# ---------------------------------------------------------------------------


def _replace(registry, name, func, order, feature, before=None) -> None:
    base = registry.refines_of(feature)
    if registry.declared(feature, "hook", name) is None:
        raise _feature_error()(_undeclared_message(feature, name, base))
    kept = [
        entry
        for entry in _hooks.get(name, [])
        if not _taken_over(entry, base, feature, before)
    ]
    seq = next(_sequence) if before is None else before
    _hooks[name] = kept + [_Callback(order, func, feature, seq)]
    _replaced.add((feature, name))


def _sort_key(entry) -> tuple[int, int]:
    return entry[0], (entry[3] if len(entry) > 3 else -1)


def _taken_over(entry, base, feature, before) -> bool:
    owner = entry[2] if len(entry) > 2 else ""
    if base and owner == base:
        return True
    if owner != feature:
        return False
    seq = entry[3] if len(entry) > 3 else -1
    return before is None or seq < before


def _undeclared_message(feature: str, name: str, base: str | None) -> str:
    if base:
        return (
            f"{feature} replaces the hook slot {name} without declaring it. Add "
            f'{{ target = "{name}" }} to [tool.splent.refinement.overrides] '
            "hooks in its pyproject.toml, or add to the slot with "
            "register_template_hook instead."
        )
    return (
        f"{feature} replaces the hook slot {name}, but it declares no "
        "refinement. Only a refiner may replace a slot, and only the callbacks "
        "of the feature it refines go. Add to the slot with "
        "register_template_hook instead, or declare the refinement in "
        "[tool.splent.refinement] of its pyproject.toml."
    )


def _painted(entry) -> None:
    owner = entry[2] if len(entry) > 2 else ""
    if owner.startswith("splent_feature_"):
        from splent_framework.assets.feature_assets import mark_painted

        mark_painted(owner)


def _module(func) -> str:
    """The module of a callable, through partials and ``__wrapped__``."""
    for _ in range(32):  # a bound on wrapper chains, never reached in practice
        if isinstance(func, functools.partial):
            func = func.func
        elif getattr(func, "__wrapped__", None) is not None:
            func = func.__wrapped__
        else:
            break
    module = getattr(func, "__module__", None)
    return module if isinstance(module, str) else ""


def _owner(func, caller: str) -> str:
    """Who a callback belongs to: the calling feature, else the feature of
    the callable, else the caller's (or the callable's) top-level package."""
    from splent_framework.refinement.registry import get_registry, module_owner

    registry = get_registry()
    module = _module(func)
    feature = registry.feature_of_module(caller) or registry.feature_of_module(module)
    return feature or module_owner(caller or module)


def _stray_feature(registry, module: str) -> str | None:
    """A feature package the booted product does not list, if ``module`` is
    one of it."""
    from splent_framework.refinement.registry import FEATURE_PREFIX, module_owner

    if not registry.ready:
        return None
    owner = module_owner(module)
    return owner if owner.startswith(FEATURE_PREFIX) else None


def _calling_module() -> str:
    from splent_framework.refinement.registry import calling_module

    return calling_module()


def _feature_error():
    from splent_framework.managers.feature_loader import FeatureError

    return FeatureError
