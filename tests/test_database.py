"""
Tests for the database layer: schema creation and integrity rules.

Every test builds a fresh SQLite database in a temporary directory, so the
real application database in ``data/`` is never touched.
"""

import sqlite3
import tempfile
import unittest
from pathlib import Path

from app.core.database import create_connection, init_database
from app.models.department import Department
from app.repositories.department_repository import DepartmentRepository


def insert_row(connection: sqlite3.Connection, table_name: str, values: dict):
    """Insert one row with the given column values. Returns the rowid.

    The table and column names come from the test code itself (never from
    a user), so building this INSERT as a string is safe. The *values*
    still travel as parameters.
    """
    columns = ", ".join(values)
    placeholders = ", ".join("?" for _ in values)
    sql = f"INSERT INTO {table_name} ({columns}) VALUES ({placeholders})"
    cursor = connection.execute(sql, tuple(values.values()))
    return cursor.lastrowid


def equipment_values(**overrides) -> dict:
    """A minimal, valid equipment row that tests can tweak."""
    values = {
        "asset_code": "LT-0001",
        "name": "Demo Laptop",
        "category": "LAPTOP",
        "purchase_date": "2024-01-15",
    }
    values.update(overrides)
    return values


class DatabaseTestCaseBase(unittest.TestCase):
    """Common setup/teardown: fresh temporary database for every test."""

    def setUp(self):
        # A TemporaryDirectory gives every test an isolated database that
        # is deleted automatically afterwards.
        self._temp_dir = tempfile.TemporaryDirectory()
        self.database_path = Path(self._temp_dir.name) / "test_database.db"
        init_database(self.database_path)
        self.connection = create_connection(self.database_path)

    def tearDown(self):
        self.connection.close()
        self._temp_dir.cleanup()


class DatabaseInitializationTests(DatabaseTestCaseBase):
    """Tests for init_database and create_connection."""

    def test_init_database_creates_all_five_tables(self):
        """After initialization exactly the five planned tables exist."""
        rows = self.connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' "
            "ORDER BY name"
        ).fetchall()
        table_names = {row["name"] for row in rows}
        expected_tables = {
            "equipment",
            "departments",
            "employees",
            "assignments",
            "maintenance_requests",
        }
        self.assertEqual(table_names, expected_tables)

    def test_init_database_can_run_again_without_damage(self):
        """Calling init_database twice must not report errors or changes."""
        init_database(self.database_path)  # second call; should do nothing
        equipment_count = self.connection.execute(
            "SELECT COUNT(*) AS total FROM equipment"
        ).fetchone()["total"]
        self.assertEqual(equipment_count, 0)

    def test_create_connection_enforces_foreign_keys(self):
        """Connections opened by our helper always activate foreign keys."""
        pragma_row = self.connection.execute(
            "PRAGMA foreign_keys"
        ).fetchone()
        self.assertEqual(pragma_row[0], 1)

    def test_create_connection_allows_reading_rows_by_name(self):
        """Rows use sqlite3.Row so tests and code can read named columns."""
        insert_row(self.connection, "equipment", equipment_values())
        row = self.connection.execute(
            "SELECT asset_code, name FROM equipment WHERE id = ?",
            (1,),
        ).fetchone()
        self.assertEqual(row["asset_code"], "LT-0001")
        self.assertEqual(row["name"], "Demo Laptop")


class EquipmentTableRuleTests(DatabaseTestCaseBase):
    """Integrity rules of the equipment table itself."""

    def test_missing_required_name_is_rejected(self):
        """A row without a name must violate the NOT NULL constraint."""
        values = equipment_values()
        del values["name"]
        with self.assertRaises(sqlite3.IntegrityError):
            insert_row(self.connection, "equipment", values)

    def test_duplicate_asset_code_is_rejected(self):
        """Two rows cannot use the same asset code."""
        insert_row(self.connection, "equipment", equipment_values())
        with self.assertRaises(sqlite3.IntegrityError):
            insert_row(
                self.connection,
                "equipment",
                equipment_values(asset_code="LT-0001", name="Twin Laptop"),
            )

    def test_unknown_status_is_rejected(self):
        """Only the four fixed status values may be stored."""
        with self.assertRaises(sqlite3.IntegrityError):
            insert_row(
                self.connection,
                "equipment",
                equipment_values(status="BROKEN"),
            )

    def test_unknown_category_is_rejected(self):
        """Only the fixed category values may be stored."""
        with self.assertRaises(sqlite3.IntegrityError):
            insert_row(
                self.connection,
                "equipment",
                equipment_values(category="SPACESHIP"),
            )

    def test_missing_status_becomes_in_stock(self):
        """The status column defaults to IN_STOCK."""
        insert_row(self.connection, "equipment", equipment_values())
        row = self.connection.execute(
            "SELECT status FROM equipment WHERE id = 1"
        ).fetchone()
        self.assertEqual(row["status"], "IN_STOCK")

    def test_negative_purchase_price_is_rejected(self):
        """A negative price violates the CHECK constraint."""
        with self.assertRaises(sqlite3.IntegrityError):
            insert_row(
                self.connection,
                "equipment",
                equipment_values(purchase_price=-1.0),
            )

    def test_new_rows_get_created_and_updated_timestamps(self):
        """created_at and updated_at are filled in automatically."""
        insert_row(self.connection, "equipment", equipment_values())
        row = self.connection.execute(
            "SELECT created_at, updated_at FROM equipment WHERE id = 1"
        ).fetchone()
        self.assertTrue(row["created_at"])
        self.assertTrue(row["updated_at"])


class DepartmentTableRuleTests(DatabaseTestCaseBase):
    """Integrity rules of the departments table."""

    def test_duplicate_department_name_is_rejected(self):
        insert_row(self.connection, "departments", {"name": "IT Support"})
        with self.assertRaises(sqlite3.IntegrityError):
            insert_row(self.connection, "departments", {"name": "IT Support"})


class EmployeeForeignKeyTests(DatabaseTestCaseBase):
    """Foreign key rules between departments and employees."""

    def test_employee_requires_an_existing_department(self):
        """A missing department_id cannot produce an orphan employee."""
        with self.assertRaises(sqlite3.IntegrityError):
            insert_row(
                self.connection,
                "employees",
                {
                    "employee_code": "EMP-0001",
                    "full_name": "Jane Doe",
                    "department_id": 999,  # department does not exist
                },
            )

    def test_employee_code_must_be_unique(self):
        department_id = insert_row(
            self.connection, "departments", {"name": "IT Support"}
        )
        employee = {
            "employee_code": "EMP-0001",
            "full_name": "Jane Doe",
            "department_id": department_id,
        }
        insert_row(self.connection, "employees", employee)
        with self.assertRaises(sqlite3.IntegrityError):
            insert_row(
                self.connection, "employees", dict(employee)
            )  # same code again

    def test_department_with_employees_cannot_be_deleted(self):
        """The RESTRICT rule protects employees from a dead department."""
        department_repository = DepartmentRepository(self.connection)
        saved = department_repository.add(Department(name="IT Support"))
        insert_row(
            self.connection,
            "employees",
            {
                "employee_code": "EMP-0001",
                "full_name": "Jane Doe",
                "department_id": saved.id,
            },
        )
        with self.assertRaises(sqlite3.IntegrityError):
            self.connection.execute(
                "DELETE FROM departments WHERE id = ?", (saved.id,)
            )


class AssignmentHistoryTests(DatabaseTestCaseBase):
    """Rules of the assignments table (workflow implemented later)."""

    def _create_department_and_employee(self):
        department_id = insert_row(
            self.connection, "departments", {"name": "IT Support"}
        )
        employee_id = insert_row(
            self.connection,
            "employees",
            {
                "employee_code": "EMP-0001",
                "full_name": "Jane Doe",
                "department_id": department_id,
            },
        )
        return employee_id

    def _create_equipment(self, asset_code="LT-0001"):
        return insert_row(
            self.connection, "equipment", equipment_values(asset_code=asset_code)
        )

    def test_assignment_requires_existing_equipment(self):
        employee_id = self._create_department_and_employee()
        with self.assertRaises(sqlite3.IntegrityError):
            insert_row(
                self.connection,
                "assignments",
                {"equipment_id": 999, "employee_id": employee_id},
            )

    def test_assignment_requires_existing_employee(self):
        equipment_id = self._create_equipment()
        with self.assertRaises(sqlite3.IntegrityError):
            insert_row(
                self.connection,
                "assignments",
                {"equipment_id": equipment_id, "employee_id": 999},
            )

    def test_only_one_open_assignment_per_equipment(self):
        """Two open assignments for one item are impossible..."""
        equipment_id = self._create_equipment()
        employee_id = self._create_department_and_employee()
        insert_row(
            self.connection,
            "assignments",
            {"equipment_id": equipment_id, "employee_id": employee_id},
        )
        with self.assertRaises(sqlite3.IntegrityError):
            insert_row(
                self.connection,
                "assignments",
                {"equipment_id": equipment_id, "employee_id": employee_id},
            )

    def test_history_rows_are_not_blocked_by_active_rule(self):
        """...but a returned (historical) assignment is just history."""
        equipment_id = self._create_equipment()
        employee_id = self._create_department_and_employee()
        insert_row(
            self.connection,
            "assignments",
            {
                "equipment_id": equipment_id,
                "employee_id": employee_id,
                "returned_at": "2025-01-01 10:00:00",
            },
        )
        # This second open assignment is allowed now: the first is history.
        insert_row(
            self.connection,
            "assignments",
            {"equipment_id": equipment_id, "employee_id": employee_id},
        )

    def test_equipment_with_history_cannot_be_deleted(self):
        """Deleting an item that has an assignment must be blocked."""
        employee_id = self._create_department_and_employee()
        equipment_id = self._create_equipment()
        insert_row(
            self.connection,
            "assignments",
            {"equipment_id": equipment_id, "employee_id": employee_id},
        )
        with self.assertRaises(sqlite3.IntegrityError):
            self.connection.execute(
                "DELETE FROM equipment WHERE id = ?", (equipment_id,)
            )


class MaintenanceTableRuleTests(DatabaseTestCaseBase):
    """Rules of the maintenance_requests table (workflow later)."""

    def _create_equipment(self):
        return insert_row(self.connection, "equipment", equipment_values())

    def test_maintenance_request_requires_existing_equipment(self):
        with self.assertRaises(sqlite3.IntegrityError):
            insert_row(
                self.connection,
                "maintenance_requests",
                {"equipment_id": 999, "description": "Broken screen"},
            )

    def test_negative_repair_cost_is_rejected(self):
        equipment_id = self._create_equipment()
        with self.assertRaises(sqlite3.IntegrityError):
            insert_row(
                self.connection,
                "maintenance_requests",
                {
                    "equipment_id": equipment_id,
                    "description": "Broken screen",
                    "repair_cost": -50.0,
                },
            )

    def test_unknown_maintenance_status_is_rejected(self):
        equipment_id = self._create_equipment()
        with self.assertRaises(sqlite3.IntegrityError):
            insert_row(
                self.connection,
                "maintenance_requests",
                {
                    "equipment_id": equipment_id,
                    "description": "Broken screen",
                    "status": "FINISHED",
                },
            )

    def test_reported_at_is_set_automatically(self):
        equipment_id = self._create_equipment()
        insert_row(
            self.connection,
            "maintenance_requests",
            {"equipment_id": equipment_id, "description": "Broken screen"},
        )
        row = self.connection.execute(
            "SELECT reported_at FROM maintenance_requests WHERE id = 1"
        ).fetchone()
        self.assertTrue(row["reported_at"])


class TransactionRollbackTests(DatabaseTestCaseBase):
    """Proof that failed statements do not leave half-made changes."""

    def test_rollback_removes_changes_of_failed_transaction(self):
        """A failed second statement undoes the successful first one."""
        with self.assertRaises(sqlite3.IntegrityError):
            # The `with connection:` block publishes every change on exit,
            # and when an exception occurs it rolls the transaction back.
            with self.connection:
                insert_row(
                    self.connection, "departments", {"name": "IT Support"}
                )
                # This employee points at a non-existing department:
                insert_row(
                    self.connection,
                    "employees",
                    {
                        "employee_code": "EMP-0001",
                        "full_name": "Jane Doe",
                        "department_id": 999,
                    },
                )
        department_count = self.connection.execute(
            "SELECT COUNT(*) AS total FROM departments"
        ).fetchone()["total"]
        self.assertEqual(department_count, 0)


if __name__ == "__main__":
    unittest.main()
