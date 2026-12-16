"""Tests for the additive Phase 02 migration on an existing database.

The test builds a Milestone 01 SQLite database with raw ``sqlite3`` (the
old technology), inserts real rows, and then verifies that
``Database.initialize()`` upgrades it without losing data.
"""

import sqlite3
import tempfile
import unittest
from pathlib import Path

from sqlalchemy import inspect

from app.core.database import Database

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

        from sqlalchemy import select

        from app.core.database import assignments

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


if __name__ == "__main__":
    unittest.main()
