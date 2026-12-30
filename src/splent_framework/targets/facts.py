"""What is worth saying about a thing in a few words, whoever knows it.

The feature that hangs something from things says it, and the one that shows
them in short, as in a certificate, asks. Neither knows the other::

    register_fact(lambda item: "2 hours" if ... else None)

    " · ".join(facts_of(event))
"""

from collections.abc import Callable

_facts: list[Callable] = []


def register_fact(fact: Callable) -> None:
    """``fact(item)`` gives the words, or None. It is asked about things of
    every kind."""
    if fact not in _facts:
        _facts.append(fact)


def facts_of(item) -> list[str]:
    said = (fact(item) for fact in _facts)
    return [str(words) for words in said if words]


def clear_facts() -> None:
    """Forget them. For tests and process re-initialisation."""
    _facts.clear()
