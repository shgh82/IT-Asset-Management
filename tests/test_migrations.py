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

from app.core.database import (
    Database,
    assignments,
    departments,
    employees,
    maintenance_events,
    maintenance_requests,
)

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

    def test_initialize_adds_missing_assignment_and_master_data_columns(self):
        added = self.database.initialize()
        self.assertEqual(
            set(added),
            {
                "expected_return_date",
                "condition_at_delivery",
                "condition_at_return",
                "return_notes",
                # Phase 04 master-data columns.
                "description",
                "status",
                "created_at",
                "updated_at",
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

    def test_legacy_master_data_gets_active_status_and_phase_four_indexes(self):
        self.database.initialize()
        with self.database.connect() as connection:
            department = connection.execute(
                select(departments).where(departments.c.id == 1)
            ).mappings().one()
            employee = connection.execute(
                select(employees).where(employees.c.id == 1)
            ).mappings().one()
            inspector = inspect(connection)
            department_indexes = {
                index["name"]
                for index in inspector.get_indexes("departments")
            }
            employee_indexes = {
                index["name"]
                for index in inspector.get_indexes("employees")
            }
        self.assertEqual(department["status"], "ACTIVE")
        self.assertIsNone(department["description"])
        self.assertIsNone(department["created_at"])
        self.assertIsNone(department["updated_at"])
        self.assertEqual(employee["status"], "ACTIVE")
        self.assertIsNone(employee["created_at"])
        self.assertIsNone(employee["updated_at"])
        self.assertIn("idx_departments_status", department_indexes)
        self.assertIn("idx_employees_department", employee_indexes)
        self.assertIn("idx_employees_status", employee_indexes)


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

    def test_migration_adds_maintenance_and_master_data_columns(self):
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
                # Phase 04 master-data columns.
                "description",
                "status",
                "created_at",
                "updated_at",
            },
        )
        with self.database.connect() as connection:
            inspector = inspect(connection)
            column_names = {
                column["name"]
                for column in inspector.get_columns("maintenance_requests")
            }
            department_columns = {
                column["name"]
                for column in inspector.get_columns("departments")
            }
            employee_columns = {
                column["name"]
                for column in inspector.get_columns("employees")
            }
        maintenance_columns = {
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
        }
        self.assertTrue(maintenance_columns.issubset(column_names))
        self.assertTrue(
            {"description", "status", "created_at", "updated_at"}.issubset(
                department_columns
            )
        )
        self.assertTrue(
            {"status", "created_at", "updated_at"}.issubset(employee_columns)
        )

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


PHASE_THREE_SCHEMA = """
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
    repair_cost REAL,
    category TEXT NOT NULL DEFAULT 'CORRECTIVE',
    requested_by_employee_id INTEGER REFERENCES employees (id),
    assigned_technician_id INTEGER REFERENCES employees (id),
    technician_assigned_at TEXT,
    started_at TEXT,
    completed_at TEXT,
    cancelled_at TEXT,
    diagnosis TEXT,
    work_performed TEXT,
    notes TEXT
);

CREATE TABLE maintenance_events (
    id INTEGER PRIMARY KEY,
    maintenance_request_id INTEGER NOT NULL
        REFERENCES maintenance_requests (id),
    event_type TEXT NOT NULL,
    from_status TEXT,
    to_status TEXT,
    technician_id INTEGER REFERENCES employees (id),
    notes TEXT,
    occurred_at TEXT NOT NULL DEFAULT (datetime('now'))
);
"""


class LegacyPhaseThreeMasterDataMigrationTests(unittest.TestCase):
    """A Phase 03 database gains Phase 04 employee/department fields."""

    def setUp(self):
        self._temp_dir = tempfile.TemporaryDirectory()
        self.database_path = Path(self._temp_dir.name) / "phase03.db"
        self._create_legacy_database()
        self.database = Database("sqlite:///" + self.database_path.as_posix())

    def tearDown(self):
        self.database.dispose()
        self._temp_dir.cleanup()

    def _create_legacy_database(self):
        connection = sqlite3.connect(self.database_path)
        try:
            connection.executescript(PHASE_THREE_SCHEMA)
            connection.execute(
                "INSERT INTO departments (id, name) VALUES (1, 'IT Support')"
            )
            connection.execute(
                "INSERT INTO employees "
                "(id, employee_code, full_name, phone, department_id) "
                "VALUES (1, 'EMP-0001', 'Jane Doe', '+1 555 0100', 1)"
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
                "(id, equipment_id, description, category, priority, status, "
                "reported_at, requested_by_employee_id, notes) "
                "VALUES (1, 1, 'Old screen flicker', 'CORRECTIVE', 'HIGH', "
                "'OPEN', '2025-01-10 09:00:00', 1, 'Legacy request')"
            )
            connection.execute(
                "INSERT INTO maintenance_events "
                "(id, maintenance_request_id, event_type, to_status, "
                "occurred_at, notes) "
                "VALUES (1, 1, 'CREATED', 'OPEN', "
                "'2025-01-10 09:00:00', 'Created')"
            )
            connection.commit()
        finally:
            connection.close()

    def test_migration_adds_employee_and_department_columns(self):
        added = self.database.initialize()
        self.assertEqual(
            set(added),
            {
                "description",
                "status",
                "created_at",
                "updated_at",
            },
        )
        # Both tables lacked ``status``, so both received a column; timestamps
        # were added to each table as well.
        self.assertEqual(added.count("status"), 2)
        self.assertEqual(added.count("created_at"), 2)
        self.assertEqual(added.count("updated_at"), 2)
        with self.database.connect() as connection:
            inspector = inspect(connection)
            employee_columns = {
                column["name"]
                for column in inspector.get_columns("employees")
            }
            department_columns = {
                column["name"]
                for column in inspector.get_columns("departments")
            }
        self.assertTrue(
            {"status", "created_at", "updated_at"}.issubset(employee_columns)
        )
        self.assertTrue(
            {"description", "status", "created_at", "updated_at"}.issubset(
                department_columns
            )
        )

    def test_legacy_rows_and_history_are_preserved(self):
        self.database.initialize()
        with self.database.connect() as connection:
            department = connection.execute(
                select(departments).where(departments.c.id == 1)
            ).mappings().one()
            employee = connection.execute(
                select(employees).where(employees.c.id == 1)
            ).mappings().one()
            assignment = connection.execute(
                select(assignments).where(assignments.c.id == 1)
            ).mappings().one()
            request = connection.execute(
                select(maintenance_requests).where(
                    maintenance_requests.c.id == 1
                )
            ).mappings().one()
            event_count = connection.execute(
                select(maintenance_events)
            ).mappings().all()

        self.assertEqual(department["name"], "IT Support")
        self.assertEqual(department["status"], "ACTIVE")
        self.assertIsNone(department["description"])
        self.assertIsNone(department["created_at"])
        self.assertIsNone(department["updated_at"])

        self.assertEqual(employee["employee_code"], "EMP-0001")
        self.assertEqual(employee["full_name"], "Jane Doe")
        self.assertEqual(employee["phone"], "+1 555 0100")
        self.assertEqual(employee["status"], "ACTIVE")
        self.assertIsNone(employee["created_at"])

        self.assertEqual(assignment["notes"], "Legacy note")
        self.assertEqual(request["description"], "Old screen flicker")
        self.assertEqual(request["requested_by_employee_id"], 1)
        self.assertEqual(len(event_count), 1)

    def test_migration_adds_phase_four_indexes(self):
        self.database.initialize()
        with self.database.connect() as connection:
            inspector = inspect(connection)
            department_indexes = {
                index["name"]
                for index in inspector.get_indexes("departments")
            }
            employee_indexes = {
                index["name"]
                for index in inspector.get_indexes("employees")
            }
        self.assertIn("idx_departments_status", department_indexes)
        self.assertIn("idx_employees_department", employee_indexes)
        self.assertIn("idx_employees_status", employee_indexes)

    def test_phase_four_migration_is_idempotent(self):
        first = self.database.initialize()
        second = self.database.initialize()
        self.assertTrue(first)
        self.assertEqual(second, [])


if __name__ == "__main__":
    unittest.main()
