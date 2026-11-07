"""
Database connection management and the complete initial schema.

This module has two small jobs:

1. ``create_connection`` opens a SQLite connection that is safe to use:
   foreign keys are switched ON and rows can be read by column name.
2. ``SCHEMA_SQL`` + ``init_database`` create all five tables exactly once.

Important SQLite detail: ``PRAGMA foreign_keys = ON`` is a *connection*
setting, not a permanent database setting. That is why every connection
must be created through ``create_connection`` — a plain ``sqlite3.connect``
elsewhere would silently allow orphan records.
"""

import sqlite3
from pathlib import Path

# The schema needs the fixed domain values (statuses, categories). They are
# imported from the models package so the allowed values are defined in
# exactly one place. This is the only place where a lower layer reads from
# the models layer, and it is done on purpose: building the CHECK
# constraints from the same enums prevents the schema and the validators
# from drifting apart.
from app.models.equipment import (
    DEFAULT_EQUIPMENT_STATUS,
    EquipmentCategory,
    EquipmentStatus,
)
from app.models.maintenance import (
    DEFAULT_MAINTENANCE_PRIORITY,
    DEFAULT_MAINTENANCE_STATUS,
    MaintenancePriority,
    MaintenanceStatus,
)


def _check_clause(column_name: str, allowed_values: list[str]) -> str:
    """Build a SQL ``CHECK (column IN (...))`` fragment for fixed values.

    The values come from our own enums (never from user input), so writing
    them into the SQL string here is safe.
    """
    value_list = ", ".join(f"'{value}'" for value in allowed_values)
    return f"CHECK ({column_name} IN ({value_list}))"


# --- CHECK fragments, assembled once from the domain enums ---------------
equipment_status_check = _check_clause(
    "status", [status.value for status in EquipmentStatus]
)
equipment_category_check = _check_clause(
    "category", [category.value for category in EquipmentCategory]
)
maintenance_status_check = _check_clause(
    "status", [status.value for status in MaintenanceStatus]
)
maintenance_priority_check = _check_clause(
    "priority", [priority.value for priority in MaintenancePriority]
)

#: The complete database definition. ``CREATE TABLE IF NOT EXISTS`` makes
#: running this script repeatedly harmless (important for the automatic
#: initialization in ``app.main``).
SCHEMA_SQL = f"""
-- ------------------------------------------------------------------
-- equipment: every registered IT asset.
-- created_at / updated_at default to UTC time of the insert; the
-- repository's UPDATE statement refreshes updated_at explicitly.
-- ------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS equipment (
    id              INTEGER PRIMARY KEY,
    asset_code      TEXT    NOT NULL UNIQUE,
    name            TEXT    NOT NULL,
    category        TEXT    NOT NULL {equipment_category_check},
    brand           TEXT,
    model           TEXT,
    serial_number   TEXT,
    purchase_date   TEXT    NOT NULL,
    purchase_price  REAL,
    warranty_expiry TEXT,
    location        TEXT,
    status          TEXT    NOT NULL DEFAULT '{DEFAULT_EQUIPMENT_STATUS}' {equipment_status_check},
    created_at      TEXT    NOT NULL DEFAULT (datetime('now')),
    updated_at      TEXT    NOT NULL DEFAULT (datetime('now')),
    -- The price may be unknown (NULL) but must never be negative.
    CHECK (purchase_price IS NULL OR purchase_price >= 0)
);

-- ------------------------------------------------------------------
-- departments: organisational units. The name is unique because two
-- departments with the same name would be misleading in reports.
-- ------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS departments (
    id   INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE
);

-- ------------------------------------------------------------------
-- employees: people who can receive equipment. Each employee belongs
-- to exactly one mandatory department.
-- ------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS employees (
    employee_code TEXT NOT NULL UNIQUE,
    id            INTEGER PRIMARY KEY,
    full_name     TEXT NOT NULL,
    phone         TEXT,
    department_id INTEGER NOT NULL
        REFERENCES departments (id) ON DELETE RESTRICT
);

-- ------------------------------------------------------------------
-- assignments: history of "who used which device and when".
-- updated_at is intentionally NOT used here: an assignment row is
-- historical and must never change silently.
-- ------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS assignments (
    id           INTEGER PRIMARY KEY,
    equipment_id INTEGER NOT NULL
        REFERENCES equipment (id) ON DELETE RESTRICT,
    employee_id  INTEGER NOT NULL
        REFERENCES employees (id) ON DELETE RESTRICT,
    assigned_at  TEXT NOT NULL DEFAULT (datetime('now')),
    returned_at  TEXT,
    notes        TEXT
);

-- An equipment item may appear in only ONE assignment that has not been
-- returned yet. Rows with returned_at filled in (history) are ignored by
-- this rule, which is why it lives in a partial unique index instead of
-- the table definition.
CREATE UNIQUE INDEX IF NOT EXISTS uq_active_assignment_per_equipment
    ON assignments (equipment_id)
    WHERE returned_at IS NULL;

-- ------------------------------------------------------------------
-- maintenance_requests: repair tickets for equipment. An item can have
-- many requests over its lifetime; the same device can even be
-- registered again in a new ticket.
-- ------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS maintenance_requests (
    id            INTEGER PRIMARY KEY,
    equipment_id  INTEGER NOT NULL
        REFERENCES equipment (id) ON DELETE RESTRICT,
    description   TEXT    NOT NULL,
    priority      TEXT    NOT NULL DEFAULT '{DEFAULT_MAINTENANCE_PRIORITY}' {maintenance_priority_check},
    status        TEXT    NOT NULL DEFAULT '{DEFAULT_MAINTENANCE_STATUS}' {maintenance_status_check},
    reported_at   TEXT    NOT NULL DEFAULT (datetime('now')),
    repair_date   TEXT,
    repair_result TEXT,
    repair_cost   REAL,
    CHECK (repair_cost IS NULL OR repair_cost >= 0)
);

-- ------------------------------------------------------------------
-- Indexes for the columns that are most often searched or joined on.
-- A UNIQUE constraint already creates an index for asset_code,
-- employee_code and department name, so no extra index is needed there.
-- ------------------------------------------------------------------
CREATE INDEX IF NOT EXISTS idx_equipment_status   ON equipment (status);
CREATE INDEX IF NOT EXISTS idx_equipment_category ON equipment (category);
CREATE INDEX IF NOT EXISTS idx_assignments_equipment
    ON assignments (equipment_id);
CREATE INDEX IF NOT EXISTS idx_maintenance_equipment
    ON maintenance_requests (equipment_id);
"""


def create_connection(database_path: Path) -> sqlite3.Connection:
    """Open a SQLite connection that follows the project rules.

    Every connection created for this application must go through this
    function so that the two important settings are always applied:

    - ``PRAGMA foreign_keys = ON`` → SQLite enforces all foreign keys.
    - ``row_factory = sqlite3.Row`` → rows can be read by column name
      (``row["asset_code"]``), which makes the repository code readable.

    The caller owns the connection and is responsible for closing it.
    """
    connection = sqlite3.connect(database_path)
    connection.row_factory = sqlite3.Row
    # By default SQLite does NOT enforce foreign keys, so we switch the
    # rule on for this connection explicitly.
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def init_database(database_path: Path) -> None:
    """Create the database file and all tables if they do not exist yet.

    The function may be called any number of times: existing tables are
    left untouched (``IF NOT EXISTS``). This is what makes the automatic
    initialization in ``app.main`` and in the tests safe.
    """
    connection = create_connection(database_path)
    try:
        connection.executescript(SCHEMA_SQL)
        connection.commit()
    finally:
        connection.close()
