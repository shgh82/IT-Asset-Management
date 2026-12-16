"""Tests for the additive Phase 02 migration on an existing database.

The test builds a Milestone 01 SQLite database with raw ``sqlite3`` (the
old technology), inserts real rows, and then verifies that
``Database.initialize()`` upgrades it without losing data.
"""

import sqlite3
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from sqlalchemy import inspect, select
from sqlalchemy.exc import IntegrityError

from app.core.database import Database, assignments, maintenance_requests

LEGACY_SCHEMA = """
CREATE TABLE equipment (
    id INTEGER PRIMARY KEY,
    asset_code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    category TEXT NOT NULL,
    brand TEXT,
    model TEXT,
    serial_number TEXT,
    purchase_date TEXT NOT NULL,
    purchase_price REAL,
    warranty_expiry TEXT,
    location TEXT,
    status TEXT NOT NULL DEFAULT 'IN_STOCK',
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE departments (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE
);

CREATE TABLE employees (
    id INTEGER PRIMARY KEY,
    employee_code TEXT NOT NULL UNIQUE,
    full_name TEXT NOT NULL,
    phone TEXT,
    department_id INTEGER NOT NULL REFERENCES departments (id)
);

CREATE TABLE assignments (
    id INTEGER PRIMARY KEY,
    equipment_id INTEGER NOT NULL REFERENCES equipment (id),
    employee_id INTEGER NOT NULL REFERENCES employees (id),
    assigned_at TEXT NOT NULL DEFAULT (datetime('now')),
    returned_at TEXT,
    notes TEXT
);

CREATE UNIQUE INDEX uq_active_assignment_per_equipment
    ON assignments (equipment_id)
    WHERE returned_at IS NULL;
"""


class LegacyDatabaseMigrationTests(unittest.TestCase):
    """A Milestone 01 database must survive the Phase 02 upgrade."""

    def setUp(self):
        self._temp_dir = tempfile.TemporaryDirectory()
        self.database_path = Path(self._temp_dir.name) / "legacy.db"
        self._create_legacy_database()
        self.database = Database("sqlite:///" + self.database_path.as_posix())

    def tearDown(self):
        self.database.dispose()
        self._temp_dir.cleanup()

    def _create_legacy_database(self):
        connection = sqlite3.connect(self.database_path)
        try:
            connection.executescript(LEGACY_SCHEMA)
            connection.execute(
                "INSERT INTO departments (id, name) VALUES (1, 'IT Support')"
            )
            connection.execute(
                "INSERT INTO employees "
                "(id, employee_code, full_name, department_id) "
                "VALUES (1, 'EMP-0001', 'Jane Doe', 1)"
            )
            connection.execute(
                "INSERT INTO equipment "
                "(id, asset_code, name, category, purchase_date, status) "
                "VALUES (1, 'LT-0001', 'Old Laptop', 'LAPTOP', "
                "'2024-01-15', 'IN_STOCK')"
            )
            connection.execute(
                "INSERT INTO assignments "
                "(id, equipment_id, employee_id, assigned_at, returned_at, notes) "
                "VALUES (1, 1, 1, '2025-01-10 09:00:00', "
                "'2025-01-20 10:00:00', 'Legacy note')"
            )
            connection.commit()
        finally:
            connection.close()

    def test_initialize_adds_missing_assignment_columns(self):
        added = self.database.initialize()
        self.assertEqual(
            set(added),
            {
                "expected_return_date",
                "condition_at_delivery",
                "condition_at_return",
                "return_notes",
            },
        )

        with self.database.connect() as connection:
            column_names = {
                column["name"]
                for column in inspect(connection).get_columns("assignments")
            }
        self.assertTrue(
            {
                "expected_return_date",
                "condition_at_delivery",
                "condition_at_return",
                "return_notes",
            }.issubset(column_names)
        )

    def test_existing_history_is_preserved(self):
        self.database.initialize()

        with self.database.connect() as connection:
            row = connection.execute(select(assignments)).mappings().one()

        self.assertEqual(row["id"], 1)
        self.assertEqual(row["notes"], "Legacy note")
        self.assertEqual(row["condition_at_delivery"], "GOOD")
        self.assertIsNone(row["expected_return_date"])
        self.assertIsNone(row["condition_at_return"])
        self.assertIsNone(row["return_notes"])

    def test_migration_is_idempotent(self):
        first = self.database.initialize()
        second = self.database.initialize()
        self.assertTrue(first)
        self.assertEqual(second, [])

    def test_migration_adds_history_indexes(self):
        self.database.initialize()
        with self.database.connect() as connection:
            indexes = {
                index["name"]
                for index in inspect(connection).get_indexes("assignments")
            }
        self.assertIn("idx_assignments_equipment", indexes)
        self.assertIn("idx_assignments_employee", indexes)
        self.assertIn("idx_assignments_expected_return", indexes)
        self.assertIn("uq_active_assignment_per_equipment", indexes)


PHASE_TWO_SCHEMA = """
CREATE TABLE equipment (
    id INTEGER PRIMARY KEY,
    asset_code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    category TEXT NOT NULL,
    brand TEXT,
    model TEXT,
    serial_number TEXT,
    purchase_date TEXT NOT NULL,
    purchase_price REAL,
    warranty_expiry TEXT,
    location TEXT,
    status TEXT NOT NULL DEFAULT 'IN_STOCK',
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE departments (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE
);

CREATE TABLE employees (
    id INTEGER PRIMARY KEY,
    employee_code TEXT NOT NULL UNIQUE,
    full_name TEXT NOT NULL,
    phone TEXT,
    department_id INTEGER NOT NULL REFERENCES departments (id)
);

CREATE TABLE assignments (
    id INTEGER PRIMARY KEY,
    equipment_id INTEGER NOT NULL REFERENCES equipment (id),
    employee_id INTEGER NOT NULL REFERENCES employees (id),
    assigned_at TEXT NOT NULL DEFAULT (datetime('now')),
    returned_at TEXT,
    condition_at_delivery TEXT NOT NULL DEFAULT 'GOOD',
    condition_at_return TEXT,
    notes TEXT,
    expected_return_date TEXT,
    return_notes TEXT
);

CREATE TABLE maintenance_requests (
    id INTEGER PRIMARY KEY,
    equipment_id INTEGER NOT NULL REFERENCES equipment (id),
    description TEXT NOT NULL,
    priority TEXT NOT NULL DEFAULT 'MEDIUM',
    status TEXT NOT NULL DEFAULT 'OPEN',
    reported_at TEXT NOT NULL DEFAULT (datetime('now')),
    repair_date TEXT,
    repair_result TEXT,
    repair_cost REAL
);
"""


class LegacyPhaseTwoMaintenanceMigrationTests(unittest.TestCase):
    """A Phase 02 database keeps its data and gains Phase 03 maintenance."""

    def setUp(self):
        self._temp_dir = tempfile.TemporaryDirectory()
        self.database_path = Path(self._temp_dir.name) / "phase02.db"
        self._create_legacy_database()
        self.database = Database("sqlite:///" + self.database_path.as_posix())

    def tearDown(self):
        self.database.dispose()
        self._temp_dir.cleanup()

    def _create_legacy_database(self):
        connection = sqlite3.connect(self.database_path)
        try:
            connection.executescript(PHASE_TWO_SCHEMA)
            connection.execute(
                "INSERT INTO departments (id, name) VALUES (1, 'IT Support')"
            )
            connection.execute(
                "INSERT INTO employees "
                "(id, employee_code, full_name, department_id) "
                "VALUES (1, 'EMP-0001', 'Jane Doe', 1)"
            )
            connection.execute(
                "INSERT INTO equipment "
                "(id, asset_code, name, category, purchase_date, status) "
                "VALUES (1, 'LT-0001', 'Old Laptop', 'LAPTOP', "
                "'2024-01-15', 'IN_STOCK')"
            )
            connection.execute(
                "INSERT INTO assignments "
                "(id, equipment_id, employee_id, assigned_at, returned_at, "
                "condition_at_delivery, notes) "
                "VALUES (1, 1, 1, '2025-01-10 09:00:00', "
                "'2025-01-20 10:00:00', 'GOOD', 'Legacy note')"
            )
            connection.execute(
                "INSERT INTO maintenance_requests "
                "(id, equipment_id, description, priority, status, "
                "reported_at, repair_date, repair_result, repair_cost) "
                "VALUES (1, 1, 'Old screen flicker', 'HIGH', 'OPEN', "
                "'2025-01-10 09:00:00', '2025-01-11', 'Working', 25.0)"
            )
            connection.commit()
        finally:
            connection.close()

    def test_migration_adds_maintenance_columns(self):
        added = self.database.initialize()
        self.assertEqual(
            set(added),
            {
                "category",
                "requested_by_employee_id",
                "assigned_technician_id",
                "technician_assigned_at",
                "started_at",
                "completed_at",
                "cancelled_at",
                "diagnosis",
                "work_performed",
                "notes",
            },
        )
        with self.database.connect() as connection:
            column_names = {
                column["name"]
                for column in inspect(connection).get_columns(
                    "maintenance_requests"
                )
            }
        self.assertTrue(set(added).issubset(column_names))

    def test_existing_maintenance_row_and_assignment_are_preserved(self):
        self.database.initialize()
        with self.database.connect() as connection:
            row = connection.execute(
                select(maintenance_requests).where(
                    maintenance_requests.c.id == 1
                )
            ).mappings().one()
        self.assertEqual(row["description"], "Old screen flicker")
        self.assertEqual(row["priority"], "HIGH")
        self.assertEqual(row["status"], "OPEN")
        self.assertEqual(row["reported_at"], datetime(2025, 1, 10, 9, 0))
        self.assertEqual(row["repair_result"], "Working")
        self.assertEqual(row["repair_cost"], 25.0)
        # New columns are added with safe defaults/None.
        self.assertEqual(row["category"], "CORRECTIVE")
        self.assertIsNone(row["requested_by_employee_id"])
        self.assertIsNone(row["assigned_technician_id"])
        self.assertIsNone(row["started_at"])
        self.assertIsNone(row["diagnosis"])

        with self.database.connect() as connection:
            legacy_note = connection.execute(
                select(assignments.c.notes).where(assignments.c.id == 1)
            ).scalar_one()
        self.assertEqual(legacy_note, "Legacy note")

    def test_migration_creates_events_table_and_indexes(self):
        self.database.initialize()
        with self.database.connect() as connection:
            inspector = inspect(connection)
            tables = set(inspector.get_table_names())
            request_indexes = {
                index["name"]
                for index in inspector.get_indexes("maintenance_requests")
            }
            event_indexes = {
                index["name"]
                for index in inspector.get_indexes("maintenance_events")
            }
        self.assertIn("maintenance_events", tables)
        self.assertEqual(
            request_indexes,
            {
                "idx_maintenance_equipment",
                "idx_maintenance_status",
                "idx_maintenance_priority",
                "idx_maintenance_category",
                "idx_maintenance_technician",
                "idx_maintenance_requested_by",
                "idx_maintenance_reported_at",
                "uq_active_maintenance_per_equipment",
            },
        )
        self.assertTrue(
            {
                "idx_maintenance_events_request",
                "idx_maintenance_events_technician",
                "idx_maintenance_events_occurred_at",
            }.issubset(event_indexes)
        )

    def test_migrated_database_enforces_active_maintenance_uniqueness(self):
        self.database.initialize()
        # The legacy OPEN request is still active, so a second active
        # request for the same equipment is rejected by the new index.
        with self.assertRaises(IntegrityError):
            with self.database.transaction() as connection:
                connection.execute(
                    maintenance_requests.insert().values(
                        equipment_id=1,
                        description="Duplicate active request",
                        priority="LOW",
                        status="OPEN",
                        reported_at=datetime(2025, 2, 1, 9, 0),
                    )
                )

    def test_phase_three_migration_is_idempotent(self):
        first = self.database.initialize()
        second = self.database.initialize()
        self.assertTrue(first)
        self.assertEqual(second, [])


if __name__ == "__main__":
    unittest.main()
