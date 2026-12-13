"""
Tests for the database layer: schema creation and integrity rules.

Every test builds a fresh SQLite database in a temporary directory, so the
real application database in ``data/`` is never touched.

Milestone 02 replaced raw ``sqlite3`` calls with SQLAlchemy Core so the
same schema also runs on PostgreSQL. The assertions are unchanged in
spirit: constraints, foreign keys and transactions must still protect the
data.
"""

import unittest
from datetime import datetime

from sqlalchemy import delete, func, inspect, insert, select
from sqlalchemy.exc import IntegrityError

from app.core.database import (
    assignments,
    departments,
    employees,
    equipment,
    maintenance_requests,
)
from app.models.department import Department
from app.repositories.department_repository import DepartmentRepository
from tests.support import DatabaseTestCase


def insert_row(database, table, values: dict):
    """Insert one row with the given column values. Returns the primary key.

    The table object comes from the test code itself (never from a user),
    so using SQLAlchemy Core here is safe. The *values* still travel as
    bound parameters.
    """
    with database.transaction() as connection:
        result = connection.execute(insert(table).values(**values))
        return result.inserted_primary_key[0]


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


class DatabaseInitializationTests(DatabaseTestCase):
    """Tests for initialize() and connection settings."""

    def test_initialize_creates_all_five_tables(self):
        """After initialization exactly the five planned tables exist."""
        inspector = inspect(self.database.engine)
        self.assertEqual(
            set(inspector.get_table_names()),
            {
                "equipment",
                "departments",
                "employees",
                "assignments",
                "maintenance_requests",
            },
        )

    def test_initialize_can_run_again_without_damage(self):
        """Calling initialize twice must not report errors or changes."""
        added_columns = self.database.initialize()
        self.assertEqual(added_columns, [])

        with self.database.connect() as connection:
            total = connection.execute(
                select(func.count()).select_from(equipment)
            ).scalar_one()
        self.assertEqual(total, 0)

    def test_connections_enforce_foreign_keys(self):
        """Connections opened by the engine always activate foreign keys."""
        with self.database.connect() as connection:
            pragma_value = connection.exec_driver_sql(
                "PRAGMA foreign_keys"
            ).scalar()
        self.assertEqual(pragma_value, 1)

    def test_rows_can_be_read_by_column_name(self):
        """SQLAlchemy row mappings allow named access."""
        insert_row(self.database, equipment, equipment_values())
        with self.database.connect() as connection:
            row = connection.execute(
                select(equipment.c.asset_code, equipment.c.name).where(
                    equipment.c.id == 1
                )
            ).mappings().one()
        self.assertEqual(row["asset_code"], "LT-0001")
        self.assertEqual(row["name"], "Demo Laptop")


class EquipmentTableRuleTests(DatabaseTestCase):
    """Integrity rules of the equipment table itself."""

    def test_missing_required_name_is_rejected(self):
        """A row without a name must violate the NOT NULL constraint."""
        values = equipment_values()
        del values["name"]
        with self.assertRaises(IntegrityError):
            insert_row(self.database, equipment, values)

    def test_duplicate_asset_code_is_rejected(self):
        """Two rows cannot use the same asset code."""
        insert_row(self.database, equipment, equipment_values())
        with self.assertRaises(IntegrityError):
            insert_row(
                self.database,
                equipment,
                equipment_values(asset_code="LT-0001", name="Twin Laptop"),
            )

    def test_unknown_status_is_rejected(self):
        """Only the four fixed status values may be stored."""
        with self.assertRaises(IntegrityError):
            insert_row(
                self.database,
                equipment,
                equipment_values(status="BROKEN"),
            )

    def test_unknown_category_is_rejected(self):
        """Only the fixed category values may be stored."""
        with self.assertRaises(IntegrityError):
            insert_row(
                self.database,
                equipment,
                equipment_values(category="SPACESHIP"),
            )

    def test_missing_status_becomes_in_stock(self):
        """The status column defaults to IN_STOCK."""
        insert_row(self.database, equipment, equipment_values())
        with self.database.connect() as connection:
            status = connection.execute(
                select(equipment.c.status).where(equipment.c.id == 1)
            ).scalar_one()
        self.assertEqual(status, "IN_STOCK")

    def test_negative_purchase_price_is_rejected(self):
        """A negative price violates the CHECK constraint."""
        with self.assertRaises(IntegrityError):
            insert_row(
                self.database,
                equipment,
                equipment_values(purchase_price=-1.0),
            )

    def test_new_rows_get_created_and_updated_timestamps(self):
        """created_at and updated_at are filled in automatically."""
        insert_row(self.database, equipment, equipment_values())
        with self.database.connect() as connection:
            row = connection.execute(
                select(equipment.c.created_at, equipment.c.updated_at).where(
                    equipment.c.id == 1
                )
            ).mappings().one()
        self.assertIsNotNone(row["created_at"])
        self.assertIsNotNone(row["updated_at"])


class DepartmentTableRuleTests(DatabaseTestCase):
    """Integrity rules of the departments table."""

    def test_duplicate_department_name_is_rejected(self):
        insert_row(self.database, departments, {"name": "IT Support"})
        with self.assertRaises(IntegrityError):
            insert_row(self.database, departments, {"name": "IT Support"})


class EmployeeForeignKeyTests(DatabaseTestCase):
    """Foreign key rules between departments and employees."""

    def test_employee_requires_an_existing_department(self):
        """A missing department_id cannot produce an orphan employee."""
        with self.assertRaises(IntegrityError):
            insert_row(
                self.database,
                employees,
                {
                    "employee_code": "EMP-0001",
                    "full_name": "Jane Doe",
                    "department_id": 999,
                },
            )

    def test_employee_code_must_be_unique(self):
        department_id = insert_row(
            self.database, departments, {"name": "IT Support"}
        )
        employee = {
            "employee_code": "EMP-0001",
            "full_name": "Jane Doe",
            "department_id": department_id,
        }
        insert_row(self.database, employees, employee)
        with self.assertRaises(IntegrityError):
            insert_row(self.database, employees, dict(employee))

    def test_department_with_employees_cannot_be_deleted(self):
        """The RESTRICT rule protects employees from a dead department."""
        department_repository = DepartmentRepository(self.database)
        saved = department_repository.add(Department(name="IT Support"))
        insert_row(
            self.database,
            employees,
            {
                "employee_code": "EMP-0001",
                "full_name": "Jane Doe",
                "department_id": saved.id,
            },
        )
        with self.assertRaises(IntegrityError):
            with self.database.transaction() as connection:
                connection.execute(
                    delete(departments).where(departments.c.id == saved.id)
                )


class AssignmentHistoryTests(DatabaseTestCase):
    """Rules of the assignments table and Phase 02 columns."""

    def _create_department_and_employee(self):
        department = self.make_department()
        return self.make_employee(department_id=department.id).id

    def _create_equipment(self, asset_code="LT-0001"):
        return self.make_equipment(asset_code=asset_code).id

    def test_assignment_requires_existing_equipment(self):
        employee_id = self._create_department_and_employee()
        with self.assertRaises(IntegrityError):
            insert_row(
                self.database,
                assignments,
                {
                    "equipment_id": 999,
                    "employee_id": employee_id,
                    "assigned_at": datetime(2025, 1, 1, 10, 0, 0),
                },
            )

    def test_assignment_requires_existing_employee(self):
        equipment_id = self._create_equipment()
        with self.assertRaises(IntegrityError):
            insert_row(
                self.database,
                assignments,
                {
                    "equipment_id": equipment_id,
                    "employee_id": 999,
                    "assigned_at": datetime(2025, 1, 1, 10, 0, 0),
                },
            )

    def test_only_one_open_assignment_per_equipment(self):
        """Two open assignments for one item are impossible..."""
        equipment_id = self._create_equipment()
        employee_id = self._create_department_and_employee()
        insert_row(
            self.database,
            assignments,
            {
                "equipment_id": equipment_id,
                "employee_id": employee_id,
                "assigned_at": datetime(2025, 1, 1, 10, 0, 0),
            },
        )
        with self.assertRaises(IntegrityError):
            insert_row(
                self.database,
                assignments,
                {
                    "equipment_id": equipment_id,
                    "employee_id": employee_id,
                    "assigned_at": datetime(2025, 1, 2, 10, 0, 0),
                },
            )

    def test_history_rows_are_not_blocked_by_active_rule(self):
        """...but a returned (historical) assignment is just history."""
        equipment_id = self._create_equipment()
        employee_id = self._create_department_and_employee()
        insert_row(
            self.database,
            assignments,
            {
                "equipment_id": equipment_id,
                "employee_id": employee_id,
                "assigned_at": datetime(2025, 1, 1, 10, 0, 0),
                "returned_at": datetime(2025, 1, 2, 10, 0, 0),
            },
        )
        # This second open assignment is allowed now: the first is history.
        insert_row(
            self.database,
            assignments,
            {
                "equipment_id": equipment_id,
                "employee_id": employee_id,
                "assigned_at": datetime(2025, 2, 1, 10, 0, 0),
            },
        )

    def test_equipment_with_history_cannot_be_deleted(self):
        """Deleting an item that has an assignment must be blocked."""
        employee_id = self._create_department_and_employee()
        equipment_id = self._create_equipment()
        insert_row(
            self.database,
            assignments,
            {
                "equipment_id": equipment_id,
                "employee_id": employee_id,
                "assigned_at": datetime(2025, 1, 1, 10, 0, 0),
            },
        )
        with self.assertRaises(IntegrityError):
            with self.database.transaction() as connection:
                connection.execute(
                    delete(equipment).where(equipment.c.id == equipment_id)
                )

    def test_unknown_delivery_condition_is_rejected(self):
        """The new condition column has a CHECK constraint."""
        equipment_id = self._create_equipment()
        employee_id = self._create_department_and_employee()
        with self.assertRaises(IntegrityError):
            insert_row(
                self.database,
                assignments,
                {
                    "equipment_id": equipment_id,
                    "employee_id": employee_id,
                    "assigned_at": datetime(2025, 1, 1, 10, 0, 0),
                    "condition_at_delivery": "BROKEN",
                },
            )

    def test_return_before_assignment_is_rejected(self):
        """The database also protects the assignment date order."""
        equipment_id = self._create_equipment()
        employee_id = self._create_department_and_employee()
        with self.assertRaises(IntegrityError):
            insert_row(
                self.database,
                assignments,
                {
                    "equipment_id": equipment_id,
                    "employee_id": employee_id,
                    "assigned_at": datetime(2025, 2, 1, 10, 0, 0),
                    "returned_at": datetime(2025, 1, 1, 10, 0, 0),
                },
            )


class MaintenanceTableRuleTests(DatabaseTestCase):
    """Rules of the maintenance_requests table (workflow later)."""

    def _create_equipment(self):
        return self.make_equipment().id

    def test_maintenance_request_requires_existing_equipment(self):
        with self.assertRaises(IntegrityError):
            insert_row(
                self.database,
                maintenance_requests,
                {"equipment_id": 999, "description": "Broken screen"},
            )

    def test_negative_repair_cost_is_rejected(self):
        equipment_id = self._create_equipment()
        with self.assertRaises(IntegrityError):
            insert_row(
                self.database,
                maintenance_requests,
                {
                    "equipment_id": equipment_id,
                    "description": "Broken screen",
                    "repair_cost": -50.0,
                },
            )

    def test_unknown_maintenance_status_is_rejected(self):
        equipment_id = self._create_equipment()
        with self.assertRaises(IntegrityError):
            insert_row(
                self.database,
                maintenance_requests,
                {
                    "equipment_id": equipment_id,
                    "description": "Broken screen",
                    "status": "FINISHED",
                },
            )

    def test_reported_at_is_set_automatically(self):
        equipment_id = self._create_equipment()
        insert_row(
            self.database,
            maintenance_requests,
            {"equipment_id": equipment_id, "description": "Broken screen"},
        )
        with self.database.connect() as connection:
            reported_at = connection.execute(
                select(maintenance_requests.c.reported_at)
            ).scalar_one()
        self.assertIsNotNone(reported_at)


class TransactionRollbackTests(DatabaseTestCase):
    """Proof that failed statements do not leave half-made changes."""

    def test_rollback_removes_changes_of_failed_transaction(self):
        """A failed second statement undoes the successful first one."""
        with self.assertRaises(IntegrityError):
            with self.database.transaction() as connection:
                connection.execute(
                    insert(departments).values(name="IT Support")
                )
                # This employee points at a non-existing department:
                connection.execute(
                    insert(employees).values(
                        employee_code="EMP-0001",
                        full_name="Jane Doe",
                        department_id=999,
                    )
                )

        with self.database.connect() as connection:
            total = connection.execute(
                select(func.count()).select_from(departments)
            ).scalar_one()
        self.assertEqual(total, 0)


if __name__ == "__main__":
    unittest.main()
