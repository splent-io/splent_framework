"""
Per-feature autogenerate ownership (feature_env.py).

A feature autogenerates only its own tables, and a base feature never
autogenerates the columns a refiner injected into its models with a mixin:
those belong to the refiner's own migration.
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
                db.Integer, db.ForeignKey("edition.id"), index=True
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


def _create_table_script(feature, tables, metadata, revision_filter=None):
    """Autogenerate on an empty DB and render the upgrade script."""
    from alembic.autogenerate import produce_migrations, render_python_code
    from alembic.operations import ops

    engine = sa.create_engine("sqlite://")
    include = feature_env.build_include_object(feature, tables, metadata)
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


def test_refiner_create_table_keeps_its_own_columns(refined):
    revision_filter = feature_env.build_revision_filter(REFINER, refined.metadata)
    _, code = _create_table_script(
        REFINER, {"edition", "events"}, refined.metadata, revision_filter
    )

    assert "edition_id" in code
    assert "edition.id" in code
