"""
Small, additive schema migrations for existing databases.

The project started in Milestone 01 with an ``init_database`` helper that
created the schema directly. Phase 02 adds four columns to ``assignments``.
Instead of rebuilding the database (which would destroy history), this
module checks the existing table and adds only the missing columns.

Design rules:

- **Additive only.** No row is deleted, no column is dropped, no table is
  recreated.
- **Idempotent.** Running the migration twice does nothing the second
  time.
- **Portable.** The used DDL (``ALTER TABLE ... ADD COLUMN`` and
  ``CREATE INDEX IF NOT EXISTS``) is supported by SQLite and PostgreSQL.
- **Fresh databases need nothing.** ``metadata.create_all`` already
  creates the complete Phase 02 schema; the column check then finds
  everything present.

Alembic was considered but not introduced: the existing project has no
migration framework, and a single additive upgrade is easier to audit and
explain. The completion report documents this decision and the rollback
procedure.
"""

from sqlalchemy import inspect
from sqlalchemy.engine import Engine

#: Columns added in Phase 02, in the order they are applied.
#: The SQL types are portable between SQLite and PostgreSQL.
ASSIGNMENT_MIGRATION_COLUMNS = {
    "expected_return_date": "VARCHAR(10)",
    "condition_at_delivery": "VARCHAR(20) NOT NULL DEFAULT 'GOOD'",
    "condition_at_return": "VARCHAR(20)",
    "return_notes": "TEXT",
}

#: Extra indexes for the assignment history queries. The names match the
#: index objects declared in ``app/core/database.py``.
ASSIGNMENT_MIGRATION_INDEXES = (
    (
        "CREATE INDEX IF NOT EXISTS idx_assignments_equipment "
        "ON assignments (equipment_id)"
    ),
    (
        "CREATE INDEX IF NOT EXISTS idx_assignments_employee "
        "ON assignments (employee_id)"
    ),
    (
        "CREATE INDEX IF NOT EXISTS idx_assignments_expected_return "
        "ON assignments (expected_return_date)"
    ),
    (
        "CREATE UNIQUE INDEX IF NOT EXISTS "
        "uq_active_assignment_per_equipment "
        "ON assignments (equipment_id) WHERE returned_at IS NULL"
    ),
)


def migrate_schema(engine: Engine) -> list[str]:
    """Upgrade an existing database to the Phase 02 assignment schema.

    Returns the list of column names that were actually added. An empty
    list means the database was already up to date.

    The function only inspects and alters the ``assignments`` table. If
    the table does not exist at all, ``Database.initialize`` has already
    created it with the complete schema, so there is nothing to do.
    """
    applied_columns: list[str] = []

    # Inspect and alter through one explicitly opened connection. This
    # also makes sure the connection is closed before the caller (tests
    # on Windows, for example) tries to remove the database file.
    with engine.begin() as connection:
        inspector = inspect(connection)
        table_names = inspector.get_table_names()
        if "assignments" not in table_names:
            return applied_columns

        existing_columns = {
            column["name"]
            for column in inspector.get_columns("assignments")
        }
        missing_columns = [
            name
            for name in ASSIGNMENT_MIGRATION_COLUMNS
            if name not in existing_columns
        ]

        for column_name in missing_columns:
            column_definition = ASSIGNMENT_MIGRATION_COLUMNS[column_name]
            # The column names/definitions are constants from this module,
            # never user input, so building this DDL string is safe.
            connection.exec_driver_sql(
                f"ALTER TABLE assignments "
                f"ADD COLUMN {column_name} {column_definition}"
            )
            applied_columns.append(column_name)

        for index_sql in ASSIGNMENT_MIGRATION_INDEXES:
            connection.exec_driver_sql(index_sql)

    return applied_columns
