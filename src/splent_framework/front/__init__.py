"""What a view needs of the server in front of the app, said by the view.

nginx cuts a request after two minutes, and publishing a dataset takes
longer. It used to be nginx's configuration that named dataset's addresses,
so dataset could not change one without nginx knowing, and a product
without dataset carried them anyway. Here the view says what it needs, in
words no feature owns::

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

The CLI reads the marks from the source, keeps the addresses in the
feature's contract and gives them to the feature that runs the server, to
the setting whose schema has the same word in ``front``
(``splent_framework.params.schema``). Neither feature names the other.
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


__all__ = [
    "GUARDED_FORM",
    "LONG_REQUEST",
    "NEEDS",
    "guarded_form",
    "long_request",
    "needs_of",
    "path_pattern",
]
