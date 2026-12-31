"""Point at anything of the product, without knowing what it is.

A file, a comment or a review belongs to something: a dataset, a post, a
submission. With a foreign key the feature that keeps it works for one of
them only. Here it keeps a type and an id, and the feature that owns the
thing answers for it: what it is called, where its page is and who may do
what. Neither imports the other.

The owner declares it, from its ``init_feature``::

    register_target(
        "note",
        Note,
        label=_l("Note"),
        title=lambda note: note.title,
        url=lambda note: url_for("notes.show", note_id=note.id),
        allows={"view": can_read, "edit": can_edit},
        offers={"comments"},
    )

``offers`` may say on what terms, ``{"files": {"extensions": ["pdf"]}}``.

The other feature keeps rows about it::

    class Comment(TargetMixin, db.Model):
        target_offer = "comments"
        ...

    comment = Comment(text=text).point_at(note)
    Comment.query.filter(Comment.about(note))
    comment.target.title, comment.target.allows("view", current_user)

There is no foreign key, so the framework does what one would: a row goes
with what it points at, in the same transaction.
"""

from splent_framework.targets.contents import (
    clear_contents,
    contents_of,
    register_content,
)
from splent_framework.targets.facts import clear_facts, facts_of, register_fact
from splent_framework.targets.missing import (
    clear_missing,
    register_missing,
    what_is_missing,
)
from splent_framework.targets.mixin import (
    TargetMixin,
    carry_targets,
    changing,
    fingerprints,
    forget_targets,
)
from splent_framework.targets.registry import (
    Target,
    TargetKind,
    clear_targets,
    every_target,
    get_target_kind,
    get_target_kinds,
    register_target,
    resolve_target,
    resolve_targets,
    target_of,
)

__all__ = [
    "Target",
    "TargetKind",
    "TargetMixin",
    "carry_targets",
    "changing",
    "clear_contents",
    "clear_facts",
    "clear_missing",
    "clear_targets",
    "contents_of",
    "every_target",
    "facts_of",
    "fingerprints",
    "forget_targets",
    "get_target_kind",
    "get_target_kinds",
    "register_content",
    "register_fact",
    "register_missing",
    "register_target",
    "resolve_target",
    "resolve_targets",
    "target_of",
    "what_is_missing",
]
