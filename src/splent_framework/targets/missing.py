"""What a thing still needs before its owner lets it go on.

The feature that hangs something says when it is missing, and the owner asks
before it sends, publishes or closes the thing. Neither knows the other::

    register_missing(lambda item: _("Add a file.") if no_files(item) else None)

    problems = what_is_missing(version)
"""

from collections.abc import Callable

_checks: list[Callable] = []


def register_missing(check: Callable) -> None:
    """``check(item)`` gives what is missing, in words for its author, or
    None. It is asked about things of every kind."""
    if check not in _checks:
        _checks.append(check)


def what_is_missing(item) -> list[str]:
    said = (check(item) for check in _checks)
    return [str(problem) for problem in said if problem]


def clear_missing() -> None:
    """Forget them. For tests and process re-initialisation."""
    _checks.clear()
