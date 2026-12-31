"""Hand something in to whoever decides, without knowing who.

The feature that reviews registers itself. The one that has something to
review offers it, and says what to do with the answer::

    register_target("essay", Essay, ..., offers={"review": {"decided": essay_decided}})

    def essay_decided(essay, approved, by, note): ...

    hand_in(essay, current_user)

It may also say whose it is besides whoever hands it in, since nobody
decides on their own: ``"authors": lambda essay: [ids]``. And its rule for
``view`` lets in whoever decides, with ``may_review(essay, user)``.

Nothing here commits, so the answer and what it does go together.
"""

from __future__ import annotations

from collections.abc import Callable

from flask import current_app

from splent_framework.targets import target_of

#: What a thing offers to be handed in.
REVIEW = "review"
_KEY = "splent_reviewer"
_MAY = "splent_may_review"
_MOVED = "splent_review_moved"


def register_reviewer(
    take: Callable,
    app=None,
    may: Callable | None = None,
    moved: Callable | None = None,
) -> None:
    """``take(item, by)`` receives what is handed in. One per app: a second
    call replaces the first. It may answer at once.

    ``may(item, user)`` says whether ``user`` decides on something that was
    handed in. It must not ask the item who sees it, which asks this.

    ``moved(item, by)`` hears that something that waits is somewhere else, so
    others may decide on it."""
    extensions = (app or current_app).extensions
    extensions[_KEY], extensions[_MAY], extensions[_MOVED] = take, may, moved


def may_review(item, user) -> bool:
    """Whether ``user`` decides on ``item``, or did, and so has to see it."""
    may = current_app.extensions.get(_MAY)
    return bool(may and getattr(user, "id", None) and may(item, user))


def authors_of(item) -> set[int]:
    """The ids of those its owner says it is of, for whoever reviews."""
    authors = target_of(item).terms(REVIEW).get("authors")
    return set(authors(item)) if authors else set()


def has_reviewer() -> bool:
    return _KEY in current_app.extensions


def hand_in(item, by) -> bool:
    """Leave ``item`` for its review. False when the product reviews
    nothing, and then nothing waits."""
    _answer_of(item)
    take = current_app.extensions.get(_KEY)
    if take is None:
        return False
    take(item, by)
    return True


def hand_over(item, by) -> None:
    """Say that ``item``, which waits, was moved to where it is now. Its review
    starts over there."""
    moved = current_app.extensions.get(_MOVED)
    if moved:
        moved(item, by)


def answer(item, approved: bool, by=None, note: str | None = None) -> None:
    """Tell the owner of ``item`` what was decided. ``by`` is None when there
    was nobody to decide."""
    _answer_of(item)(item, approved, by, note)


def _answer_of(item) -> Callable:
    decided = target_of(item).terms(REVIEW).get("decided")
    if not callable(decided):
        raise ValueError(f"What is done with a decision is not said: {item!r}")
    return decided
