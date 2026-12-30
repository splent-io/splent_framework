"""Rows that point at anything: what the owner answers, and what goes with it."""

from types import SimpleNamespace

import pytest
import sqlalchemy as sa

from splent_framework.db import db
from splent_framework.targets import (
    TargetMixin,
    carry_targets,
    changing,
    clear_targets,
    fingerprints,
    forget_targets,
    get_target_kinds,
    register_target,
    resolve_target,
    resolve_targets,
    target_of,
)


class TgNote(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(50))
    owner = db.Column(db.String(50))
    pages = db.relationship("TgPage", cascade="all, delete-orphan")


class TgPage(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    note_id = db.Column(db.Integer, db.ForeignKey("tg_note.id"))


class TgComment(TargetMixin, db.Model):
    target_offer = "comments"
    id = db.Column(db.Integer, primary_key=True)
    text = db.Column(db.String(50))

    def carried_to(self, item):
        return TgComment(text=self.text).point_at(item) if self.text else None

    def fingerprint(self):
        return self.text


class TgVisit(TargetMixin, db.Model):
    target_outlived = True
    id = db.Column(db.Integer, primary_key=True)


class TgNamed(db.Model):
    code = db.Column(db.String(10), primary_key=True)


@pytest.fixture
def kinds(flask_app):
    clear_targets()
    register_target(
        "note",
        TgNote,
        label="Note",
        title=lambda n: n.title,
        url=lambda n: f"/notes/{n.id}",
        allows={"view": lambda n, user: n.owner == user, "break": lambda n, u: 1 / 0},
        offers={"comments"},
    )
    register_target("page", TgPage, label="Page", title=str, offers={"comments"})
    # A comment may be answered: it is pointed at as well.
    register_target(
        "comment", TgComment, label="Comment", title=str, offers={"comments"}
    )
    yield
    clear_targets()


def _add(*rows):
    db.session.add_all(rows)
    db.session.commit()
    return rows[0]


def _count(model):
    return db.session.scalar(sa.select(sa.func.count()).select_from(model))


def test_the_owner_answers_for_what_a_row_points_at(kinds):
    note = _add(TgNote(title="Minutes", owner="ana"))
    target = _add(TgComment().point_at(note)).target
    assert (target.key, target.id, target.label) == ("note", note.id, "Note")
    assert (target.title, target.url) == ("Minutes", f"/notes/{note.id}")
    assert target.allows("view", "ana") and not target.allows("view", "eve")


def test_what_the_owner_does_not_say_is_refused(kinds):
    target = target_of(_add(TgNote(owner="ana")))
    assert not target.allows("edit", "ana")
    assert not target.allows("break", "ana")


def test_an_account_that_is_not_active_may_do_nothing(kinds):
    register_target(
        "note", TgNote, label="Note", title=str, allows={"view": lambda n, u: True}
    )
    target = target_of(_add(TgNote()))
    assert target.allows("view", None)
    assert target.allows("view", SimpleNamespace(active=True))
    assert not target.allows("view", SimpleNamespace(active=False))


def test_a_query_finds_the_rows_about_one(kinds):
    note, other = TgNote(), TgNote()
    page = TgPage()
    _add(note, other, page)
    assert note.id == page.id  # The same id, and another kind.
    mine = _add(TgComment().point_at(note))
    _add(TgComment().point_at(other), TgComment().point_at(page))
    assert TgComment.query.filter(TgComment.about(note)).all() == [mine]


def test_what_is_not_offered_is_not_taken(kinds):
    register_target("note", TgNote, label="Note", title=str)
    with pytest.raises(ValueError, match="does not offer comments"):
        TgComment().point_at(_add(TgNote()))
    assert [k.key for k in get_target_kinds("comments")] == ["comment", "page"]


def test_the_owner_sets_the_terms_of_what_it_takes(flask_app):
    clear_targets()
    register_target(
        "note",
        TgNote,
        label="Note",
        title=str,
        offers={
            "comments": None,
            "files": lambda n: {"max_files": len(n.title)},
            "review": {"levels": 2},
        },
    )
    note = target_of(TgNote(title="abc"))
    assert note.terms("files") == {"max_files": 3}
    assert note.terms("review") == {"levels": 2}
    assert note.terms("comments") == {}
    with pytest.raises(LookupError, match="does not offer credits"):
        note.terms("credits")
    assert [k.key for k in get_target_kinds("files")] == ["note"]
    clear_targets()


def test_a_row_without_id_and_an_unknown_model_are_said(kinds):
    with pytest.raises(ValueError, match="flush it first"):
        TgComment().point_at(TgNote())
    with pytest.raises(LookupError, match="TgVisit is not a target"):
        target_of(TgVisit())


def test_many_are_resolved_with_a_query_per_kind(kinds):
    notes = [TgNote(title=str(n)) for n in range(3)]
    _add(*notes, TgPage())
    pairs = [("note", n.id) for n in notes] + [("page", 1), ("note", 99), ("gone", 1)]
    asked = []
    sa.event.listen(db.engine, "before_cursor_execute", lambda *a: asked.append(a[2]))
    db.session.commit()
    found = resolve_targets(pairs)
    assert len(asked) == 2
    assert set(found) == set(pairs[:4])
    assert resolve_target("note", 99) is None


def test_what_points_goes_with_it_and_what_outlives_it_stays(kinds):
    note, other = TgNote(), TgNote()
    _add(note, other)
    _add(
        TgComment().point_at(note),
        TgComment().point_at(other),
        TgVisit().point_at(note),
    )
    db.session.delete(note)
    db.session.commit()
    assert [c.target.item for c in TgComment.query] == [other]
    assert TgVisit.query.one().target is None


def test_it_goes_down_the_chain_and_through_a_cascade(kinds):
    note = _add(TgNote(pages=[TgPage()]))
    comment = _add(TgComment().point_at(note.pages[0]))
    _add(TgComment().point_at(comment))
    db.session.delete(note)
    db.session.commit()
    assert (_count(TgPage), _count(TgComment)) == (0, 0)


def test_an_orphan_takes_its_own_too(kinds):
    note = _add(TgNote(pages=[TgPage()]))
    _add(TgComment().point_at(note.pages[0]))
    note.pages.clear()
    db.session.commit()
    assert _count(TgComment) == 0


def test_a_rollback_keeps_both(kinds):
    note = _add(TgNote())
    _add(TgComment().point_at(note))
    db.session.delete(note)
    db.session.flush()
    db.session.rollback()
    db.session.commit()
    assert (_count(TgNote), _count(TgComment)) == (1, 1)


def test_a_bulk_delete_says_what_went(kinds):
    note = _add(TgNote())
    _add(TgComment().point_at(note))
    ids = [note.id]
    TgNote.query.delete()
    forget_targets("note", ids)
    db.session.commit()
    assert _count(TgComment) == 0


@pytest.mark.parametrize(
    "key, model, extra, said",
    [
        ("My note", TgNote, {}, "not the key"),
        ("named", TgNamed, {}, "integer primary key"),
        ("memo", TgNote, {}, "'note' already"),
        ("note", TgNote, {"offers": "comments"}, "set of words"),
        ("note", TgNote, {"offers": {"files": 5}}, "are a dict"),
    ],
)
def test_a_wrong_declaration_stops_the_start(kinds, key, model, extra, said):
    with pytest.raises(ValueError, match=said):
        register_target(key, model, label="x", title=str, **extra)


def test_registering_again_does_not_delete_twice(kinds):
    register_target("note", TgNote, label="Memo", title=str, offers={"comments"})
    note = _add(TgNote())
    _add(TgComment().point_at(note))
    db.session.delete(note)
    db.session.commit()
    assert _count(TgComment) == 0


def test_a_new_version_takes_what_can_be_carried(kinds):
    old, new = _add(TgNote()), _add(TgNote())
    _add(
        TgComment(text="b").point_at(old),
        TgComment(text="a").point_at(old),
        TgComment().point_at(old),
        TgVisit().point_at(old),
    )
    assert fingerprints(old) == ["tg_comment:a", "tg_comment:b"]
    assert fingerprints(new) == []
    carry_targets(old, new)
    db.session.commit()
    assert fingerprints(new) == fingerprints(old)
    assert _count(TgComment) == 5 and _count(TgVisit) == 1


def test_changing_gives_it_as_it_is_now(kinds):
    note = _add(TgNote(title="a"))
    with changing("note", note.id) as target:
        assert target.item is note
    with changing("note", 999) as target:
        assert target is None


def test_everything_of_some_kinds():
    from splent_framework.targets import every_target

    with pytest.raises(LookupError, match="nothing"):
        every_target(["nothing"])
    assert every_target([]) == []
