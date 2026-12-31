"""What a thing holds, for whoever takes it away.

The feature that keeps something of things says what, and the one that
offers the download asks. Neither knows the other::

    register_content(lambda item: [("report.pdf", Path(...))])

    for name, content in contents_of(essay): ...

A content is a ``Path``, or the bytes or the text itself. Whoever asks has
checked that the person may see the thing.
"""

from collections.abc import Callable, Iterable
from pathlib import Path

Content = tuple[str, Path | bytes | str]

_contents: list[Callable] = []


def register_content(content: Callable) -> None:
    """``content(item)`` gives pairs of a name and what it holds. It is asked
    about things of every kind."""
    if content not in _contents:
        _contents.append(content)


def contents_of(item) -> list[Content]:
    held: list[Iterable] = [content(item) or () for content in _contents]
    return [pair for pairs in held for pair in pairs]


def clear_contents() -> None:
    """Forget them. For tests and process re-initialisation."""
    _contents.clear()
