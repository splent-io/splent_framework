"""
Per-feature autogenerate ownership (feature_env.py).

A feature autogenerates only its own tables, and a base feature never
autogenerates the columns a refiner injected into its models with a mixin:
those belong to the refiner's own migration. A refiner, in turn, sees only
those columns on the base table: it never creates, drops or alters the
base table's own columns.
"""

import pytest
import sqlalchemy as sa
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from flask_sqlalchemy import SQLAlchemy

import splent_framework.migrations.feature_env as feature_env
import splent_framework.refinement.model_extender as model_extender


@pytest.fixture
def fresh_db(monkeypatch):
    """An isolated SQLAlchemy instance, so test models never leak."""
    db = SQLAlchemy()
    # The mapper registry holds classes weakly: keep the test models alive.
    db.test_models = []
    monkeypatch.setattr(feature_env, "db", db)
    monkeypatch.setattr(model_extender, "db", db)
    return db


def _model(db, name, module, tablename, **columns):
    attrs = {"__module__": module, "__tablename__": tablename}
    attrs["id"] = db.Column(db.Integer, primary_key=True)
    attrs.update(columns)
    model = type(name, (db.Model,), attrs)
    db.test_models.append(model)
    return model


# ---------------------------------------------------------------------------
# P16-02: table auto-detection matches the package component exactly
# ---------------------------------------------------------------------------


def test_auto_detect_does_not_claim_prefixed_feature_tables(fresh_db):
    _model(fresh_db, "User", "splent_io.splent_feature_auth.models", "user")
    _model(
        fresh_db,
        "TotpDevice",
        "splent_io.splent_feature_auth_2fa.models",
        "totp_device",
    )

    assert feature_env._auto_detect_tables("splent_feature_auth") == {"user"}
    assert feature_env._auto_detect_tables("splent_feature_auth_2fa") == {"totp_device"}


def test_auto_detect_works_for_any_org(fresh_db):
    _model(fresh_db, "Note", "acme_org.splent_feature_notes.models", "notes")
    _model(fresh_db, "Other", "acme_org.splent_feature_other.models", "other")

    assert feature_env._auto_detect_tables("splent_feature_notes") == {"notes"}


# ---------------------------------------------------------------------------
# P16-03: the base feature ignores columns a refiner injected
# ---------------------------------------------------------------------------

BASE = "splent_feature_events"
REFINER = "splent_feature_editions"


@pytest.fixture
def refined(fresh_db):
    """events (base) refined by editions with an indexed FK column."""
    db = fresh_db
    _model(
        db,
        "Events",
        f"splent_io.{BASE}.models",
        "events",
        title=db.Column(db.String(50)),
    )
    _model(db, "Edition", f"splent_io.{REFINER}.models", "edition")

    mixin = type(
        "EventEditionMixin",
        (),
        {
            "__module__": f"splent_io.{REFINER}.models",
            "edition_id": db.Column(
                db.Integer,
                db.ForeignKey("edition.id", ondelete="SET NULL"),
                index=True,
            ),
        },
    )
    assert model_extender.apply_model_mixin("Events", mixin) is True
    return db


def _db_without_refiner_column():
    """A database where only the base's own migration has run."""
    engine = sa.create_engine("sqlite://")
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "CREATE TABLE events (id INTEGER NOT NULL PRIMARY KEY, title VARCHAR(50))"
        )
        conn.exec_driver_sql("CREATE TABLE edition (id INTEGER NOT NULL PRIMARY KEY)")
    return engine


def _diff(engine, metadata, include_object):
    with engine.connect() as conn:
        ctx = MigrationContext.configure(conn, opts={"include_object": include_object})
        return compare_metadata(ctx, metadata)


def test_injected_column_is_tagged_with_its_refiner(refined):
    col = refined.metadata.tables["events"].c.edition_id
    assert col.info["splent_refiner"] == REFINER


def test_base_autogenerate_ignores_refiner_columns(refined):
    include = feature_env.build_include_object(BASE, {"events"}, refined.metadata)
    diffs = _diff(_db_without_refiner_column(), refined.metadata, include)
    assert diffs == []


def test_base_autogenerate_still_sees_its_own_new_columns(refined):
    table = refined.metadata.tables["events"]
    table.append_column(sa.Column("location", sa.String(80)))

    include = feature_env.build_include_object(BASE, {"events"}, refined.metadata)
    diffs = _diff(_db_without_refiner_column(), refined.metadata, include)

    assert [(d[0], d[3].name) for d in diffs] == [("add_column", "location")]


def test_include_object_rejects_refiner_column_index_and_fk(refined):
    include = feature_env.build_include_object(BASE, {"events"}, refined.metadata)
    table = refined.metadata.tables["events"]
    col = table.c.edition_id
    (index,) = [i for i in table.indexes if "edition_id" in i.columns]
    (fk,) = list(table.foreign_key_constraints)

    assert include(col, "edition_id", "column", False, None) is False
    assert include(index, index.name, "index", False, None) is False
    assert include(fk, fk.name, "foreign_key_constraint", False, None) is False
    assert include(table.c.title, "title", "column", False, None) is True
    assert include(table, "events", "table", False, None) is True


def test_reflected_refiner_column_does_not_become_a_drop(refined):
    """A refiner column already in the DB is resolved against the metadata."""
    engine = sa.create_engine("sqlite://")
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE edition (id INTEGER NOT NULL PRIMARY KEY)")
        conn.exec_driver_sql(
            "CREATE TABLE events (id INTEGER NOT NULL PRIMARY KEY, title VARCHAR(50), "
            "edition_id INTEGER REFERENCES edition(id))"
        )
        conn.exec_driver_sql("CREATE INDEX ix_events_edition_id ON events (edition_id)")
    reflected = sa.MetaData()
    reflected.reflect(engine)
    col = reflected.tables["events"].c.edition_id
    (index,) = reflected.tables["events"].indexes
    assert not col.info

    include = feature_env.build_include_object(BASE, {"events"}, refined.metadata)
    assert include(col, "edition_id", "column", True, None) is False
    assert include(index, index.name, "index", True, None) is False


def test_refiner_may_autogenerate_its_own_columns(refined):
    include = feature_env.build_include_object(
        REFINER, {"edition", "events"}, refined.metadata
    )
    col = refined.metadata.tables["events"].c.edition_id
    assert include(col, "edition_id", "column", False, None) is True


def test_another_refiner_columns_are_excluded_for_a_refiner(refined):
    include = feature_env.build_include_object(
        "splent_feature_other", {"events"}, refined.metadata
    )
    col = refined.metadata.tables["events"].c.edition_id
    assert include(col, "edition_id", "column", False, None) is False


def _create_table_script(feature, tables, metadata, revision_filter=None, engine=None):
    """Autogenerate (on an empty DB by default) and render the upgrade script.

    The scope is the one run_feature_migrations uses.
    """
    from alembic.autogenerate import produce_migrations, render_python_code
    from alembic.operations import ops

    if engine is None:
        engine = sa.create_engine("sqlite://")
    own, refined_tables = feature_env.feature_scope(feature, tables, metadata)
    include = feature_env.build_include_object(
        feature, own, metadata, refined_tables=refined_tables
    )
    with engine.connect() as conn:
        ctx = MigrationContext.configure(
            conn, opts={"include_object": include, "target_metadata": metadata}
        )
        script = produce_migrations(ctx, metadata)
    if revision_filter is not None:
        revision_filter(None, None, [script])
    create_ops = [o for o in script.upgrade_ops.ops if isinstance(o, ops.CreateTableOp)]
    return create_ops, render_python_code(script.upgrade_ops)


def test_base_create_table_leaves_out_refiner_columns(refined):
    """On a fresh DB the base's create_table must not carry the refiner's
    column or its FK (alembic does not consult include_object there)."""
    revision_filter = feature_env.build_revision_filter(BASE, refined.metadata)
    create_ops, code = _create_table_script(
        BASE, {"events"}, refined.metadata, revision_filter
    )

    assert [o.table_name for o in create_ops] == ["events"]
    assert "edition_id" not in code
    assert "edition.id" not in code
    assert "'title'" in code
    # The model itself is untouched: only the generated op is filtered.
    assert "edition_id" in refined.metadata.tables["events"].c


@pytest.mark.parametrize("tables", [set(), {"edition", "events"}])
def test_refiner_never_creates_the_base_table(refined, tables):
    """On an empty DB the refiner creates its own table, never the base's."""
    revision_filter = feature_env.build_revision_filter(REFINER, refined.metadata)
    create_ops, code = _create_table_script(
        REFINER, tables, refined.metadata, revision_filter
    )

    assert [o.table_name for o in create_ops] == ["edition"]
    assert "'events'" not in code
    assert "'title'" not in code


# ---------------------------------------------------------------------------
# Refiner scope: own tables plus the columns its mixins inject
# ---------------------------------------------------------------------------


def _scoped_diff(engine, metadata, feature, tables):
    own, refined_tables = feature_env.feature_scope(feature, tables, metadata)
    include = feature_env.build_include_object(
        feature, own, metadata, refined_tables=refined_tables
    )
    with engine.connect() as conn:
        ctx = MigrationContext.configure(
            conn, opts={"include_object": include, "compare_type": True}
        )
        return compare_metadata(ctx, metadata)


def _summary(diffs):
    """(kind, name) for every diff, flattening modify_* groups."""
    out = []
    for d in diffs:
        if isinstance(d, list):
            out += [(m[0], m[3]) for m in d]
        elif d[0] in ("add_column", "remove_column"):
            out.append((d[0], d[3].name))
        elif d[0] in ("add_table", "remove_table"):
            out.append((d[0], d[1].name))
        elif d[0] in ("add_fk", "remove_fk"):
            out.append((d[0], d[1].referred_table.name))
        else:
            out.append((d[0], d[1].name))
    return out


def _migrated_db(extra_events_columns=""):
    """A database where the base and the refiner have both migrated."""
    engine = sa.create_engine("sqlite://")
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE edition (id INTEGER NOT NULL PRIMARY KEY)")
        # A table-level FOREIGN KEY, as alembic writes it: SQLite does not
        # reflect the ON DELETE of an inline REFERENCES.
        conn.exec_driver_sql(
            "CREATE TABLE events (id INTEGER NOT NULL PRIMARY KEY, title VARCHAR(50), "
            f"edition_id INTEGER{extra_events_columns}, "
            "FOREIGN KEY(edition_id) REFERENCES edition (id) ON DELETE SET NULL)"
        )
        conn.exec_driver_sql("CREATE INDEX ix_events_edition_id ON events (edition_id)")
    return engine


def _base_only_db():
    """A database where only the base's own migration has run."""
    engine = sa.create_engine("sqlite://")
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "CREATE TABLE events (id INTEGER NOT NULL PRIMARY KEY, title VARCHAR(50))"
        )
    return engine


@pytest.mark.parametrize("tables", [set(), {"events"}, {"edition", "events"}])
def test_feature_scope_splits_own_and_refined_tables(refined, tables):
    scope = feature_env.feature_scope(REFINER, tables, refined.metadata)
    assert scope == ({"edition"}, {"events"})


def test_feature_scope_of_the_base_has_no_refined_tables(refined):
    assert feature_env.feature_scope(BASE, set(), refined.metadata) == (
        {"events"},
        set(),
    )
    assert feature_env.feature_scope(BASE, {"events"}, refined.metadata) == (
        {"events"},
        set(),
    )


def test_feature_scope_keeps_an_unmapped_explicit_table_as_own(refined):
    own, refined_tables = feature_env.feature_scope(
        REFINER, {"legacy_link"}, refined.metadata
    )
    assert own == {"edition", "legacy_link"}
    assert refined_tables == {"events"}


def test_explicit_feature_tables_no_longer_disable_auto_detect(refined):
    """{"events"} is what feature:refine wrote up to CLI 1.26: the refiner's
    own tables, even one added to models.py later, stay in scope."""
    _model(refined, "EditionPhoto", f"splent_io.{REFINER}.models", "edition_photo")

    own, refined_tables = feature_env.feature_scope(
        REFINER, {"events"}, refined.metadata
    )
    assert own == {"edition", "edition_photo"}
    assert refined_tables == {"events"}


@pytest.mark.parametrize("tables", [set(), {"events"}, {"edition", "events"}])
def test_refiner_autogenerates_its_injected_column(refined, tables):
    """With only the base migrated, the refiner adds its own table and the
    column it injects, with the index and the foreign key, and nothing else."""
    revision_filter = feature_env.build_revision_filter(REFINER, refined.metadata)
    create_ops, code = _create_table_script(
        REFINER, tables, refined.metadata, revision_filter, engine=_base_only_db()
    )

    assert [o.table_name for o in create_ops] == ["edition"]
    assert "op.add_column('events', sa.Column('edition_id'" in code
    assert "op.create_index(op.f('ix_events_edition_id'), 'events'" in code
    assert (
        "op.create_foreign_key(None, 'events', 'edition', ['edition_id'], ['id'], "
        "ondelete='SET NULL')" in code
    )
    assert "'title'" not in code


@pytest.mark.parametrize("tables", [set(), {"events"}])
def test_migrated_db_gives_an_empty_diff_for_base_and_refiner(refined, tables):
    for feature in (BASE, REFINER):
        assert _scoped_diff(_migrated_db(), refined.metadata, feature, tables) == []


def test_refiner_does_not_capture_base_pending_columns(refined):
    refined.metadata.tables["events"].append_column(
        sa.Column("location", sa.String(80))
    )

    for tables in (set(), {"events"}, {"edition", "events"}):
        assert _scoped_diff(_migrated_db(), refined.metadata, REFINER, tables) == []
    assert _summary(_scoped_diff(_migrated_db(), refined.metadata, BASE, set())) == [
        ("add_column", "location")
    ]


def test_refiner_does_not_drop_unknown_columns_of_the_base_table(refined):
    engine = _migrated_db(", legacy_flag BOOLEAN")
    for tables in (set(), {"events"}, {"edition", "events"}):
        assert _scoped_diff(engine, refined.metadata, REFINER, tables) == []


def test_refiner_column_type_change_is_detected(refined):
    refined.metadata.tables["events"].c.edition_id.type = sa.BigInteger()

    diffs = _scoped_diff(_migrated_db(), refined.metadata, REFINER, set())
    assert _summary(diffs) == [("modify_type", "edition_id")]
    assert _scoped_diff(_migrated_db(), refined.metadata, BASE, set()) == []


STAFF = "splent_feature_edition_staff"


@pytest.fixture
def two_refiners(refined):
    """editions and edition_staff both inject a column into events."""
    db = refined
    _model(db, "StaffMember", f"splent_io.{STAFF}.models", "staff_member")
    mixin = type(
        "EventStaffMixin",
        (),
        {
            "__module__": f"splent_io.{STAFF}.models",
            "staff_id": db.Column(
                db.Integer, db.ForeignKey("staff_member.id"), index=True
            ),
        },
    )
    assert model_extender.apply_model_mixin("Events", mixin) is True
    return db


def _two_refiners_db(with_staff=True):
    engine = _migrated_db(
        ", staff_id INTEGER REFERENCES staff_member(id)" if with_staff else ""
    )
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "CREATE TABLE staff_member (id INTEGER NOT NULL PRIMARY KEY)"
        )
        if with_staff:
            conn.exec_driver_sql("CREATE INDEX ix_events_staff_id ON events (staff_id)")
    return engine


def test_two_refiners_on_one_table_stay_apart(two_refiners):
    metadata = two_refiners.metadata
    for feature in (BASE, REFINER, STAFF):
        assert _scoped_diff(_two_refiners_db(), metadata, feature, set()) == []

    engine = _two_refiners_db(with_staff=False)
    assert _scoped_diff(engine, metadata, BASE, set()) == []
    assert _scoped_diff(engine, metadata, REFINER, set()) == []
    assert sorted(_summary(_scoped_diff(engine, metadata, STAFF, set()))) == [
        ("add_column", "staff_id"),
        ("add_fk", "staff_member"),
        ("add_index", "ix_events_staff_id"),
    ]


def test_include_object_derives_refined_tables_from_the_tags(refined):
    """A direct caller passing a flat set still gets the refined-table rules."""
    include = feature_env.build_include_object(
        REFINER, {"edition", "events"}, refined.metadata
    )
    table = refined.metadata.tables["events"]

    assert include(table, "events", "table", False, None) is False
    assert include(table, "events", "table", False, table) is True
    assert include(table, "events", "table", True, None) is False
    assert include(table.c.title, "title", "column", False, None) is False
    assert include(table.c.edition_id, "edition_id", "column", False, None) is True
    edition = refined.metadata.tables["edition"]
    assert include(edition, "edition", "table", False, None) is True


def test_run_feature_migrations_uses_the_feature_scope(refined, monkeypatch):
    """run_feature_migrations hands alembic the scope of feature_scope."""
    from flask import Flask

    configured = {}

    class _Config:
        config_file_name = None

    class _Context:
        config = _Config()

        @staticmethod
        def is_offline_mode():
            return True

        @staticmethod
        def configure(**kwargs):
            configured.update(kwargs)

        @staticmethod
        def begin_transaction():
            import contextlib

            return contextlib.nullcontext()

        @staticmethod
        def run_migrations():
            pass

    monkeypatch.setattr(feature_env, "context", _Context)
    app = Flask(__name__)
    app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite://"
    with app.app_context():
        feature_env.run_feature_migrations(REFINER, {"events"})

    include = configured["include_object"]
    table = refined.metadata.tables["events"]
    edition = refined.metadata.tables["edition"]
    assert include(edition, "edition", "table", False, None) is True
    assert include(table, "events", "table", False, None) is False
    assert include(table.c.title, "title", "column", False, table.c.title) is False
    assert include(table.c.edition_id, "edition_id", "column", False, None) is True
