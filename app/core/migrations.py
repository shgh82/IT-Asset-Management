"""Small, additive schema migrations for existing databases.

The project started in Milestone 01 with an ``init_database`` helper that
created the schema directly. Phase 02 added four columns to ``assignments``,
Phase 03 added the maintenance workflow columns to ``maintenance_requests``
(plus history/lookup indexes), and Phase 04 adds the employee/department
status, description and timestamp columns. Instead of rebuilding the
database (which would destroy history), this module checks each existing
table and adds only the missing columns and indexes.

Design rules:

- **Additive only.** No row is deleted, no column is dropped, no table is
  recreated.
- **Idempotent.** Running the migration twice does nothing the second
  time.
- **Portable.** The used DDL (``ALTER TABLE ... ADD COLUMN`` and
  ``CREATE INDEX IF NOT EXISTS``) is supported by SQLite and PostgreSQL.
- **Fresh databases need nothing.** ``metadata.create_all`` already
  creates the complete current schema (including the new
  ``maintenance_events`` table); the column checks then find everything
  present.

Alembic was considered but not introduced: the existing project has no
migration framework, and these additive upgrades are easier to audit and
explain. The completion reports document this decision and the rollback
procedure.
"""

from sqlalchemy import inspect
from sqlalchemy.engine import Engine

#: Columns added in Phase 04 to the existing ``departments`` table.
#: ``description`` and the timestamps are nullable so the additive
#: migration works on SQLite (which cannot add a column with a
#: ``CURRENT_TIMESTAMP`` default) and so legacy rows keep honest "unknown"
#: timestamps instead of a fabricated migration time.
DEPARTMENT_MIGRATION_COLUMNS = {
    "description": "TEXT",
    "status": "VARCHAR(20) NOT NULL DEFAULT 'ACTIVE'",
    "created_at": "TIMESTAMP",
    "updated_at": "TIMESTAMP",
}

#: Columns added in Phase 04 to the existing ``employees`` table.
EMPLOYEE_MIGRATION_COLUMNS = {
    "status": "VARCHAR(20) NOT NULL DEFAULT 'ACTIVE'",
    "created_at": "TIMESTAMP",
    "updated_at": "TIMESTAMP",
}

#: Indexes for employee/department lookup paths. The names match
#: ``app/core/database.py``.
DEPARTMENT_MIGRATION_INDEXES = (
    (
        "CREATE INDEX IF NOT EXISTS idx_departments_status "
        "ON departments (status)"
    ),
)

EMPLOYEE_MIGRATION_INDEXES = (
    (
        "CREATE INDEX IF NOT EXISTS idx_employees_department "
        "ON employees (department_id)"
    ),
    (
        "CREATE INDEX IF NOT EXISTS idx_employees_status "
        "ON employees (status)"
    ),
)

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

#: Columns added in Phase 03 to the existing ``maintenance_requests``
#: table. ``repair_date``, ``repair_result`` and ``repair_cost`` already
#: existed in the Phase 01 schema.
MAINTENANCE_MIGRATION_COLUMNS = {
    "category": "VARCHAR(20) NOT NULL DEFAULT 'CORRECTIVE'",
    "requested_by_employee_id": (
        "INTEGER REFERENCES employees (id) ON DELETE RESTRICT"
    ),
    "assigned_technician_id": (
        "INTEGER REFERENCES employees (id) ON DELETE RESTRICT"
    ),
    "technician_assigned_at": "TIMESTAMP",
    "started_at": "TIMESTAMP",
    "completed_at": "TIMESTAMP",
    "cancelled_at": "TIMESTAMP",
    "diagnosis": "TEXT",
    "work_performed": "TEXT",
    "notes": "TEXT",
}

#: Indexes for maintenance search/join paths. The names match
#: ``app/core/database.py``.
MAINTENANCE_MIGRATION_INDEXES = (
    (
        "CREATE INDEX IF NOT EXISTS idx_maintenance_equipment "
        "ON maintenance_requests (equipment_id)"
    ),
    (
        "CREATE INDEX IF NOT EXISTS idx_maintenance_status "
        "ON maintenance_requests (status)"
    ),
    (
        "CREATE INDEX IF NOT EXISTS idx_maintenance_priority "
        "ON maintenance_requests (priority)"
    ),
    (
        "CREATE INDEX IF NOT EXISTS idx_maintenance_category "
        "ON maintenance_requests (category)"
    ),
    (
        "CREATE INDEX IF NOT EXISTS idx_maintenance_technician "
        "ON maintenance_requests (assigned_technician_id)"
    ),
    (
        "CREATE INDEX IF NOT EXISTS idx_maintenance_requested_by "
        "ON maintenance_requests (requested_by_employee_id)"
    ),
    (
        "CREATE INDEX IF NOT EXISTS idx_maintenance_reported_at "
        "ON maintenance_requests (reported_at)"
    ),
    (
        "CREATE UNIQUE INDEX IF NOT EXISTS "
        "uq_active_maintenance_per_equipment "
        "ON maintenance_requests (equipment_id) "
        "WHERE status IN ('OPEN', 'IN_PROGRESS')"
    ),
)

#: Indexes for the append-only maintenance history table. On upgraded
#: databases ``create_all`` has just created that table; these statements
#: make the migration guarantee the complete index set as well.
MAINTENANCE_EVENT_INDEXES = (
    (
        "CREATE INDEX IF NOT EXISTS idx_maintenance_events_request "
        "ON maintenance_events (maintenance_request_id)"
    ),
    (
        "CREATE INDEX IF NOT EXISTS idx_maintenance_events_technician "
        "ON maintenance_events (technician_id)"
    ),
    (
        "CREATE INDEX IF NOT EXISTS idx_maintenance_events_occurred_at "
        "ON maintenance_events (occurred_at)"
    ),
)


def _add_missing_columns(
    connection,
    table_name: str,
    column_definitions: dict[str, str],
    applied_columns: list[str],
) -> None:
    """Add any missing columns of one existing table in place."""
    inspector = inspect(connection)
    existing_columns = {
        column["name"]
        for column in inspector.get_columns(table_name)
    }

    for column_name, column_definition in column_definitions.items():
        if column_name in existing_columns:
            continue
        # The column names/definitions are constants from this module,
        # never user input, so building this DDL string is safe.
        connection.exec_driver_sql(
            f"ALTER TABLE {table_name} "
            f"ADD COLUMN {column_name} {column_definition}"
        )
        applied_columns.append(column_name)


def migrate_schema(engine: Engine) -> list[str]:
    """Upgrade an existing database to the current Phase 04 schema.

    Returns the list of column names that were actually added. An empty
    list means the database was already up to date.

    The function only inspects and alters existing tables. If a table does
    not exist at all, ``Database.initialize`` has already created it with
    the complete schema, so there is nothing to add for that table.
    """
    applied_columns: list[str] = []

    # Inspect and alter through one explicitly opened connection. This
    # also makes sure the connection is closed before the caller (tests
    # on Windows, for example) tries to remove the database file.
    with engine.begin() as connection:
        table_names = set(inspect(connection).get_table_names())

        if "departments" in table_names:
            _add_missing_columns(
                connection,
                "departments",
                DEPARTMENT_MIGRATION_COLUMNS,
                applied_columns,
            )
            for index_sql in DEPARTMENT_MIGRATION_INDEXES:
                connection.exec_driver_sql(index_sql)

        if "employees" in table_names:
            _add_missing_columns(
                connection,
                "employees",
                EMPLOYEE_MIGRATION_COLUMNS,
                applied_columns,
            )
            for index_sql in EMPLOYEE_MIGRATION_INDEXES:
                connection.exec_driver_sql(index_sql)

        if "assignments" in table_names:
            _add_missing_columns(
                connection,
                "assignments",
                ASSIGNMENT_MIGRATION_COLUMNS,
                applied_columns,
            )
            for index_sql in ASSIGNMENT_MIGRATION_INDEXES:
                connection.exec_driver_sql(index_sql)

        if "maintenance_requests" in table_names:
            _add_missing_columns(
                connection,
                "maintenance_requests",
                MAINTENANCE_MIGRATION_COLUMNS,
                applied_columns,
            )
            for index_sql in MAINTENANCE_MIGRATION_INDEXES:
                connection.exec_driver_sql(index_sql)

        if "maintenance_events" in table_names:
            for index_sql in MAINTENANCE_EVENT_INDEXES:
                connection.exec_driver_sql(index_sql)

    return applied_columns
