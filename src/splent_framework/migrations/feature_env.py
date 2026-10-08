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
    FEATURE_TABLES = {"user"}                        # table names owned by this feature

    run_feature_migrations(FEATURE_NAME, FEATURE_TABLES)

Design notes:
- Each feature uses a dedicated Alembic version table  ``alembic_<feature_name>``
  so migration tracking never collides between features that share the same DB.
- ``include_object`` restricts autogenerate to only the tables declared in
  ``FEATURE_TABLES``, preventing cross-feature migration interference.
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


def build_include_object(feature_name: str, feature_tables: set[str], metadata=None):
    """Build the alembic ``include_object`` hook for one feature.

    Tables are included only when the feature owns them. Columns injected
    by a refiner (and the indexes, unique constraints and foreign keys
    built on them) are included only in that refiner's own migrations, so
    the base feature's autogenerate neither adds them to an existing table
    nor, once they exist in the database, drops them. Alembic does not ask
    this hook about the columns of a table it creates: see
    ``build_revision_filter``.
    """
    if metadata is None:
        metadata = db.metadata

    def _foreign(column) -> bool:
        refiner = _column_refiner(column, metadata)
        return refiner is not None and refiner != feature_name

    def include_object(obj, name, type_, reflected, compare_to):
        if type_ == "table":
            return name in feature_tables
        if type_ == "column":
            return not _foreign(obj)
        if type_ in _COLUMN_BOUND_TYPES:
            columns = getattr(obj, "columns", None) or ()
            return not any(_foreign(col) for col in columns)
        return True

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


def run_feature_migrations(
    feature_name: str, feature_tables: set[str] | None = None
) -> None:
    """
    Execute Alembic migrations for a single SPLENT feature.

    Args:
        feature_name:   Python-safe feature identifier, e.g. ``"splent_feature_auth"``.
                        Used as the Alembic version table suffix (``alembic_<feature_name>``).
        feature_tables: Set of DB table names exclusively owned by this feature.
                        If empty or None, auto-detects from imported models.
    """
    cfg = context.config

    if cfg.config_file_name is not None:
        fileConfig(cfg.config_file_name)

    # Auto-detect tables if not explicitly declared
    if not feature_tables:
        feature_tables = _auto_detect_tables(feature_name)

    target_metadata = db.metadata
    version_table = alembic_version_table(feature_name)

    include_object = build_include_object(feature_name, feature_tables, target_metadata)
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
