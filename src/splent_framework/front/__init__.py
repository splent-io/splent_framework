"""What a view needs of the server in front of the app, said by the view.

nginx cuts a request after two minutes, and publishing a dataset takes
longer. It used to be nginx's configuration that named dataset's addresses,
so dataset could not change one without nginx knowing, and a product
without dataset carried them anyway. Here the view says what it needs, in
words no feature owns, and whatever stands in front reads them::

    @dataset_bp.route("/datasets/<int:dataset_id>/publish", methods=["POST"])
    @long_request
    def sync_dataset(dataset_id): ...

- ``long_request``: it may take minutes to answer.
- ``guarded_form``: it takes guesses (a password, a code, an address), so a
  caller that insists is slowed down before reaching the app. The feature
  keeps its own count too (``splent_framework.ratelimit``).

Neither changes the view: they return it as it came, with a mark on it that
survives a decorator written with ``functools.wraps``, so the order among
the decorators does not matter.

``front_needs(app)`` is what the whole app asks for, by need, each address
as a regular expression without its first slash.
"""

from __future__ import annotations

import re

#: The attribute that carries a view's marks.
NEEDS_ATTR = "splent_front_needs"

LONG_REQUEST = "long_request"
GUARDED_FORM = "guarded_form"
#: Every need a view may say.
NEEDS = (LONG_REQUEST, GUARDED_FORM)

_ARGUMENT = re.compile(r"<(?:(?P<converter>[A-Za-z_]\w*)(?:\([^<>]*\))?:)?\w+>")
#: What each of Werkzeug's converters takes. One a product registers itself
#: is read as a segment, which is what a converter takes unless it says so.
_CONVERTERS = {"int": r"\d+", "float": r"\d+\.\d+", "path": ".+"}
_SEGMENT = "[^/]+"


def _mark(view, need: str):
    marks = getattr(view, NEEDS_ATTR, frozenset())
    setattr(view, NEEDS_ATTR, marks | {need})
    return view


def long_request(view):
    """Say that ``view`` may take minutes to answer."""
    return _mark(view, LONG_REQUEST)


def guarded_form(view):
    """Say that ``view`` takes guesses, so whoever insists is slowed down."""
    return _mark(view, GUARDED_FORM)


def needs_of(view) -> frozenset:
    """The needs ``view`` says, none for a view without marks."""
    return getattr(view, NEEDS_ATTR, frozenset())


def path_pattern(rule: str) -> str:
    """The addresses of a Flask rule, as a regular expression without the
    first slash: ``/datasets/<int:id>/publish`` is ``datasets/\\d+/publish``.

    A last slash is left out, since the reader takes the address with it and
    without it.
    """
    out, position = [], 0
    for argument in _ARGUMENT.finditer(rule):
        out.append(re.escape(rule[position : argument.start()]))
        out.append(_CONVERTERS.get(argument["converter"], _SEGMENT))
        position = argument.end()
    out.append(re.escape(rule[position:]))
    # re.escape protects the dash, which means nothing outside a class.
    return "".join(out).replace(r"\-", "-").strip("/")


def front_needs(app) -> dict[str, list[str]]:
    """What the views of ``app`` need, each need with its addresses, sorted
    and without repeats. A need nobody has keeps an empty list."""
    found = {need: set() for need in NEEDS}
    for rule in app.url_map.iter_rules():
        for need in needs_of(app.view_functions.get(rule.endpoint)):
            found[need].add(path_pattern(rule.rule))
    return {need: sorted(paths) for need, paths in found.items()}


__all__ = [
    "GUARDED_FORM",
    "LONG_REQUEST",
    "NEEDS",
    "front_needs",
    "guarded_form",
    "long_request",
    "needs_of",
    "path_pattern",
]
