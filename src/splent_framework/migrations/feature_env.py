"""
Reusable Alembic env.py logic for per-feature migrations in SPLENT.

Each feature that owns database tables should have:

    migrations/
    ├── alembic.ini     ← minimal config (no sqlalchemy.url needed)
    ├── env.py          ← calls run_feature_migrations() from here
    └── versions/       ← Alembic-generated migration scripts

Usage — in your feature's migrations/env.py:

    from splent_io.my_feature import models          # registers tables  # noqa
    from splent_framework.migrations.feature_env import run_feature_migrations

    FEATURE_NAME   = "splent_feature_auth"
    FEATURE_TABLES = set()                           # extra tables, usually none

    run_feature_migrations(FEATURE_NAME, FEATURE_TABLES)

Design notes:
- Each feature uses a dedicated Alembic version table  ``alembic_<feature_name>``
  so migration tracking never collides between features that share the same DB.
- ``include_object`` restricts autogenerate to the feature's scope (see
  ``feature_scope``): the tables of its own models, plus any listed in
  ``FEATURE_TABLES``, and, for a refiner, the columns its mixins inject into
  another feature's table. That table is compared only for those columns
  and what is built on them: the refiner never creates or drops it, nor
  touches its other columns, so the base has to be migrated first.
- Columns a refiner injects into a base model with a mixin carry
  ``info["splent_refiner"]`` (see ``apply_model_mixin``). They, and the
  indexes and constraints built on them, are left to the refiner's own
  migration: the base feature's autogenerate never adds or drops them.
  ``include_object`` covers tables that already exist; alembic does not
  consult it for the columns of a table it creates, so
  ``build_revision_filter`` removes them from ``create_table`` as well.
- The DB connection is always taken from the running Flask app's engine, so
  ``sqlalchemy.url`` does not need to be set in alembic.ini.
"""

from logging.config import fileConfig

import sqlalchemy as sa
from flask import current_app
from alembic import context
from alembic.operations import ops as alembic_ops

from splent_framework.db import db
from splent_framework.managers.migration_manager import alembic_version_table
from splent_framework.refinement.model_extender import REFINER_INFO_KEY

# Schema objects alembic compares that are built on one or more columns.
_COLUMN_BOUND_TYPES = ("index", "unique_constraint", "foreign_key_constraint")


def _auto_detect_tables(feature_name: str) -> set[str]:
    """Auto-detect tables owned by this feature from imported models.

    Scans db.Model subclasses whose module lives in the feature's package
    (``<org>.<feature_name>`` or below, e.g. splent_io.splent_feature_notes).
    The package component is compared exactly, so splent_feature_notes does
    not claim the tables of splent_feature_notes_tags.
    """
    tables = set()
    for mapper in db.Model.registry.mappers:
        cls = mapper.class_
        module = getattr(cls, "__module__", "") or ""
        if module.split(".")[1:2] == [feature_name]:
            tablename = getattr(cls, "__tablename__", None)
            if tablename:
                tables.add(tablename)
    return tables


def _column_refiner(column, metadata) -> str | None:
    """Return the refiner that injected ``column``, or None for a plain column.

    Metadata columns carry the tag directly. A reflected column (read from
    the database) has no info, so its counterpart in ``metadata`` is looked
    up by table and column name.
    """
    info = getattr(column, "info", None) or {}
    refiner = info.get(REFINER_INFO_KEY)
    if refiner or metadata is None:
        return refiner
    table = getattr(column, "table", None)
    name = getattr(column, "name", None)
    if table is None or name is None:
        return None
    counterpart_table = metadata.tables.get(table.key)
    if counterpart_table is None:
        counterpart_table = metadata.tables.get(table.name)
    if counterpart_table is None:
        return None
    counterpart = counterpart_table.c.get(name)
    if counterpart is None or counterpart is column:
        return None
    return (counterpart.info or {}).get(REFINER_INFO_KEY)


def _table_owners() -> dict[str, str]:
    """Map each mapped table to the feature whose package defines its model."""
    owners = {}
    for mapper in db.Model.registry.mappers:
        module = getattr(mapper.class_, "__module__", "") or ""
        parts = module.split(".")
        table = getattr(mapper, "local_table", None)
        name = getattr(table, "name", None)
        if len(parts) > 1 and name:
            owners.setdefault(name, parts[1])
    return owners


def _refined_tables(feature_name: str, metadata) -> set[str]:
    """Tables holding a column that ``feature_name`` injected with a mixin."""
    return {
        table.name
        for table in metadata.tables.values()
        if any(
            (col.info or {}).get(REFINER_INFO_KEY) == feature_name
            for col in table.columns
        )
    }


def feature_scope(
    feature_name: str, feature_tables: set[str] | None, metadata=None
) -> tuple[set[str], set[str]]:
    """Return ``(own, refined)``: the tables a feature autogenerates.

    ``own`` holds the tables of the feature's models plus those listed in
    ``feature_tables`` that no other feature's model defines: an explicit
    set adds to auto-detection, it does not replace it. ``refined`` holds
    the other features' tables this feature injects columns into, or lists
    explicitly; only its own columns on them are autogenerated.
    """
    if metadata is None:
        metadata = db.metadata
    owners = _table_owners()
    detected = _auto_detect_tables(feature_name)
    tagged = _refined_tables(feature_name, metadata)
    explicit = set(feature_tables or ())
    own = detected | {
        t for t in explicit if owners.get(t, feature_name) == feature_name
    }
    own -= tagged - detected
    foreign = {t for t in explicit if owners.get(t, feature_name) != feature_name}
    return own, (tagged | foreign) - own


def build_include_object(
    feature_name: str,
    feature_tables: set[str],
    metadata=None,
    *,
    refined_tables: set[str] | None = None,
):
    """Build the alembic ``include_object`` hook for one feature.

    ``feature_tables`` are the tables the feature owns and
    ``refined_tables`` the other features' tables it injects columns into
    (by default, those holding a column tagged with ``feature_name``; see
    ``feature_scope``). A refined table is compared only when it exists
    both in the models and in the database, so it is never created or
    dropped, and on it only the feature's own columns, with the indexes and
    constraints built on them, are considered.

    Columns injected by a refiner (and the indexes, unique constraints and
    foreign keys built on them) are included only in that refiner's own
    migrations, so the base feature's autogenerate neither adds them to an
    existing table nor, once they exist in the database, drops them.
    Alembic does not ask this hook about the columns of a table it creates:
    see ``build_revision_filter``.
    """
    if metadata is None:
        metadata = db.metadata
    if refined_tables is None:
        refined = _refined_tables(feature_name, metadata)
        own = set(feature_tables or ()) - refined
    else:
        own = set(feature_tables or ())
        refined = set(refined_tables) - own

    def _foreign(column) -> bool:
        refiner = _column_refiner(column, metadata)
        return refiner is not None and refiner != feature_name

    def _mine(column) -> bool:
        return _column_refiner(column, metadata) == feature_name

    def include_object(obj, name, type_, reflected, compare_to):
        if type_ == "table":
            if name in own:
                return True
            return name in refined and not reflected and compare_to is not None
        on_refined = getattr(getattr(obj, "table", None), "name", None) in refined
        if type_ == "column":
            return _mine(obj) if on_refined else not _foreign(obj)
        if type_ in _COLUMN_BOUND_TYPES:
            columns = list(getattr(obj, "columns", None) or ())
            if any(_foreign(col) for col in columns):
                return False
            return not on_refined or any(_mine(col) for col in columns)
        return not on_refined

    return include_object


def _strip_foreign_columns(create_op, is_foreign) -> None:
    """Drop foreign refiner columns, and what is built on them, from a create_table."""
    kept = []
    for item in create_op.columns:
        if isinstance(item, sa.Column):
            if is_foreign(item):
                continue
        else:
            columns = getattr(item, "columns", None) or ()
            if any(isinstance(c, sa.Column) and is_foreign(c) for c in columns):
                continue
        kept.append(item)
    create_op.columns = kept


def _walk_ops(container):
    for op in getattr(container, "ops", None) or ():
        yield op
        yield from _walk_ops(op)


def build_revision_filter(feature_name: str, metadata=None):
    """Build the alembic ``process_revision_directives`` hook for one feature.

    Alembic does not pass the columns of a table it creates through
    ``include_object``. When the base table is not in the database yet,
    its ``create_table`` would carry the columns a refiner injected, with
    their foreign keys and unique constraints. This hook removes them from
    every ``create_table`` of the generated script unless ``feature_name``
    is the refiner that owns them. Their ``create_index`` is a separate
    operation, which ``include_object`` already leaves out.
    """
    if metadata is None:
        metadata = db.metadata

    def _foreign(column) -> bool:
        refiner = _column_refiner(column, metadata)
        return refiner is not None and refiner != feature_name

    def process_revision_directives(context, revision, directives):
        for script in directives:
            if hasattr(script, "upgrade_ops_list"):
                containers = list(script.upgrade_ops_list)
                containers += list(script.downgrade_ops_list)
            else:
                containers = [script]
            for container in containers:
                for op in _walk_ops(container):
                    if isinstance(op, alembic_ops.CreateTableOp):
                        _strip_foreign_columns(op, _foreign)
                    elif isinstance(op, alembic_ops.DropTableOp) and isinstance(
                        getattr(op, "_reverse", None), alembic_ops.CreateTableOp
                    ):
                        _strip_foreign_columns(op._reverse, _foreign)

    return process_revision_directives


def configure_migration_logging(config_file_name: str | None) -> None:
    """Apply alembic.ini's logging without silencing the loggers that exist.

    fileConfig disables every existing logger by default. One of them is
    flask_migrate's, which is where a migration's RuntimeError is reported,
    so splent db:upgrade could only say that the migration failed.
    """
    if config_file_name is not None:
        fileConfig(config_file_name, disable_existing_loggers=False)


def run_feature_migrations(
    feature_name: str, feature_tables: set[str] | None = None
) -> None:
    """
    Execute Alembic migrations for a single SPLENT feature.

    Args:
        feature_name:   Python-safe feature identifier, e.g. ``"splent_feature_auth"``.
                        Used as the Alembic version table suffix (``alembic_<feature_name>``).
        feature_tables: Extra DB table names owned by this feature. They are
                        added to the tables of the feature's imported models,
                        which are always detected. For a refiner, the columns
                        its mixins inject into a base table are in scope too;
                        the base table itself is never created, dropped or
                        altered by the refiner. See ``feature_scope``.
    """
    cfg = context.config

    configure_migration_logging(cfg.config_file_name)

    target_metadata = db.metadata
    version_table = alembic_version_table(feature_name)

    own, refined = feature_scope(feature_name, feature_tables, target_metadata)
    include_object = build_include_object(
        feature_name, own, target_metadata, refined_tables=refined
    )
    revision_filter = build_revision_filter(feature_name, target_metadata)

    def run_offline() -> None:
        # Offline mode: read URL from the Flask app config
        url = current_app.config.get("SQLALCHEMY_DATABASE_URI")
        context.configure(
            url=url,
            target_metadata=target_metadata,
            literal_binds=True,
            dialect_opts={"paramstyle": "named"},
            version_table=version_table,
            include_object=include_object,
            process_revision_directives=revision_filter,
        )
        with context.begin_transaction():
            context.run_migrations()

    def run_online() -> None:
        # Online mode: reuse the Flask-SQLAlchemy engine directly
        connectable = current_app.extensions["migrate"].db.engine

        with connectable.connect() as connection:
            context.configure(
                connection=connection,
                target_metadata=target_metadata,
                version_table=version_table,
                include_object=include_object,
                process_revision_directives=revision_filter,
            )
            with context.begin_transaction():
                context.run_migrations()

    if context.is_offline_mode():
        run_offline()
    else:
        run_online()
