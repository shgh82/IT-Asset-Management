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
    maintenance_events,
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

    def test_initialize_creates_all_six_tables(self):
        """After initialization exactly the six planned tables exist."""
        inspector = inspect(self.database.engine)
        self.assertEqual(
            set(inspector.get_table_names()),
            {
                "equipment",
                "departments",
                "employees",
                "assignments",
                "maintenance_requests",
                "maintenance_events",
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

    def test_phase_four_indexes_exist(self):
        """The employee/department lookup indexes are created."""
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

    def test_new_department_gets_active_status_and_timestamps(self):
        insert_row(self.database, departments, {"name": "IT Support"})
        with self.database.connect() as connection:
            row = connection.execute(
                select(departments).where(departments.c.id == 1)
            ).mappings().one()
        self.assertEqual(row["status"], "ACTIVE")
        self.assertIsNone(row["description"])
        self.assertIsNotNone(row["created_at"])
        self.assertIsNotNone(row["updated_at"])

    def test_unknown_department_status_is_rejected(self):
        with self.assertRaises(IntegrityError):
            insert_row(
                self.database,
                departments,
                {"name": "IT Support", "status": "ARCHIVED"},
            )


class EmployeeTableRuleTests(DatabaseTestCase):
    """Integrity rules of the employees table itself."""

    def _department_id(self) -> int:
        return insert_row(self.database, departments, {"name": "IT Support"})

    def test_new_employee_gets_active_status_and_timestamps(self):
        department_id = self._department_id()
        insert_row(
            self.database,
            employees,
            {
                "employee_code": "EMP-0001",
                "full_name": "Jane Doe",
                "department_id": department_id,
            },
        )
        with self.database.connect() as connection:
            row = connection.execute(
                select(employees).where(employees.c.id == 1)
            ).mappings().one()
        self.assertEqual(row["status"], "ACTIVE")
        self.assertIsNotNone(row["created_at"])
        self.assertIsNotNone(row["updated_at"])

    def test_unknown_employee_status_is_rejected(self):
        department_id = self._department_id()
        with self.assertRaises(IntegrityError):
            insert_row(
                self.database,
                employees,
                {
                    "employee_code": "EMP-0001",
                    "full_name": "Jane Doe",
                    "department_id": department_id,
                    "status": "RETIRED",
                },
            )
        with self.database.connect() as connection:
            total = connection.execute(
                select(func.count()).select_from(employees)
            ).scalar_one()
        self.assertEqual(total, 0)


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
    """Rules of the maintenance tables: constraints, FKs and indexes."""

    def _create_equipment(self, asset_code="LT-0001"):
        return self.make_equipment(asset_code=asset_code).id

    def _create_employee(self, code="EMP-0001"):
        department = self.make_department(name=f"Dept {code}")
        return self.make_employee(
            department_id=department.id,
            employee_code=code,
            full_name="Jane Doe",
        ).id

    def _request(self, equipment_id, **overrides):
        values = {
            "equipment_id": equipment_id,
            "description": "Broken screen",
        }
        values.update(overrides)
        return values

    def _assert_rejected(self, values):
        with self.assertRaises(IntegrityError):
            insert_row(self.database, maintenance_requests, values)

    def test_maintenance_request_requires_existing_equipment(self):
        self._assert_rejected({"equipment_id": 999, "description": "Broken screen"})

    def test_negative_repair_cost_is_rejected(self):
        equipment_id = self._create_equipment()
        self._assert_rejected(
            self._request(equipment_id, repair_cost=-50.0)
        )

    def test_unknown_maintenance_status_is_rejected(self):
        equipment_id = self._create_equipment()
        self._assert_rejected(self._request(equipment_id, status="FINISHED"))

    def test_unknown_priority_and_category_are_rejected(self):
        equipment_id = self._create_equipment()
        self._assert_rejected(self._request(equipment_id, priority="URGENT"))
        self._assert_rejected(self._request(equipment_id, category="REPAIR"))

    def test_requester_and_technician_require_existing_employees(self):
        equipment_id = self._create_equipment()
        self._assert_rejected(
            self._request(equipment_id, requested_by_employee_id=999)
        )
        self._assert_rejected(
            self._request(equipment_id, assigned_technician_id=999)
        )

    def test_reported_at_is_set_automatically(self):
        equipment_id = self._create_equipment()
        insert_row(
            self.database,
            maintenance_requests,
            self._request(equipment_id),
        )
        with self.database.connect() as connection:
            row = connection.execute(select(maintenance_requests)).mappings().one()
        self.assertIsNotNone(row["reported_at"])
        self.assertEqual(row["category"], "CORRECTIVE")
        self.assertEqual(row["priority"], "MEDIUM")
        self.assertEqual(row["status"], "OPEN")
        self.assertIsNone(row["requested_by_employee_id"])
        self.assertIsNone(row["assigned_technician_id"])
        self.assertIsNone(row["started_at"])
        self.assertIsNone(row["completed_at"])
        self.assertIsNone(row["cancelled_at"])

    def test_only_one_active_maintenance_request_per_equipment(self):
        equipment_id = self._create_equipment()
        employee_id = self._create_employee()
        completed = self._request(
            equipment_id,
            status="COMPLETED",
            reported_at=datetime(2025, 1, 1, 9, 0),
            assigned_technician_id=employee_id,
            technician_assigned_at=datetime(2025, 1, 1, 9, 15),
            started_at=datetime(2025, 1, 1, 10, 0),
            completed_at=datetime(2025, 1, 1, 12, 0),
            repair_result="Fixed",
            repair_date="2025-01-01",
        )
        insert_row(self.database, maintenance_requests, completed)
        # Another historical request is always allowed.
        cancelled = self._request(
            equipment_id,
            status="CANCELLED",
            reported_at=datetime(2025, 1, 2, 9, 0),
            cancelled_at=datetime(2025, 1, 2, 9, 30),
        )
        insert_row(self.database, maintenance_requests, cancelled)

        open_values = self._request(
            equipment_id, reported_at=datetime(2025, 1, 3, 9, 0)
        )
        insert_row(self.database, maintenance_requests, open_values)
        # A second OPEN request for the same equipment violates the partial
        # unique index, including an IN_PROGRESS one.
        self._assert_rejected(
            self._request(equipment_id, reported_at=datetime(2025, 1, 4, 9, 0))
        )
        self._assert_rejected(
            self._request(
                equipment_id,
                status="IN_PROGRESS",
                reported_at=datetime(2025, 1, 4, 9, 0),
                assigned_technician_id=employee_id,
                technician_assigned_at=datetime(2025, 1, 4, 9, 15),
                started_at=datetime(2025, 1, 4, 10, 0),
            )
        )

        # A different equipment item can have its own active request.
        other_id = self._create_equipment("LT-0002")
        insert_row(
            self.database,
            maintenance_requests,
            self._request(
                other_id,
                status="IN_PROGRESS",
                reported_at=datetime(2025, 1, 4, 9, 0),
                assigned_technician_id=employee_id,
                technician_assigned_at=datetime(2025, 1, 4, 9, 15),
                started_at=datetime(2025, 1, 4, 10, 0),
            ),
        )
        self._assert_rejected(
            self._request(other_id, reported_at=datetime(2025, 1, 5, 9, 0))
        )

    def test_status_fields_and_timestamp_order_constraints(self):
        equipment_id = self._create_equipment()
        employee_id = self._create_employee()
        reported = datetime(2025, 1, 10, 9, 0)

        # COMPLETED requires a start, completion time, result and technician.
        self._assert_rejected(self._request(equipment_id, status="COMPLETED"))
        self._assert_rejected(
            self._request(
                equipment_id,
                status="COMPLETED",
                started_at=datetime(2025, 1, 10, 10, 0),
                repair_result="Fixed",
            )
        )
        self._assert_rejected(
            self._request(
                equipment_id,
                status="COMPLETED",
                assigned_technician_id=employee_id,
                started_at=datetime(2025, 1, 10, 10, 0),
                completed_at=datetime(2025, 1, 10, 12, 0),
            )
        )
        self._assert_rejected(
            self._request(
                equipment_id,
                status="COMPLETED",
                assigned_technician_id=employee_id,
                started_at=datetime(2025, 1, 10, 10, 0),
                completed_at=datetime(2025, 1, 10, 9, 59),
                repair_result="Fixed",
            )
        )
        # OPEN cannot carry workflow timestamps; IN_PROGRESS needs the start
        # fields and no completion/cancellation.
        self._assert_rejected(
            self._request(
                equipment_id,
                started_at=datetime(2025, 1, 10, 10, 0),
                assigned_technician_id=employee_id,
            )
        )
        self._assert_rejected(
            self._request(
                equipment_id,
                status="IN_PROGRESS",
                assigned_technician_id=employee_id,
            )
        )
        self._assert_rejected(
            self._request(
                equipment_id,
                status="IN_PROGRESS",
                started_at=datetime(2025, 1, 10, 10, 0),
            )
        )
        self._assert_rejected(
            self._request(
                equipment_id,
                status="IN_PROGRESS",
                assigned_technician_id=employee_id,
                started_at=datetime(2025, 1, 10, 10, 0),
                completed_at=datetime(2025, 1, 10, 12, 0),
            )
        )
        # CANCELLED needs cancelled_at, cannot have completed_at, and
        # cancellation cannot precede reported/start times.
        self._assert_rejected(self._request(equipment_id, status="CANCELLED"))
        self._assert_rejected(
            self._request(
                equipment_id,
                status="CANCELLED",
                reported_at=reported,
                cancelled_at=datetime(2025, 1, 10, 8, 59),
            )
        )
        self._assert_rejected(
            self._request(
                equipment_id,
                status="CANCELLED",
                reported_at=reported,
                assigned_technician_id=employee_id,
                started_at=datetime(2025, 1, 10, 10, 0),
                cancelled_at=datetime(2025, 1, 10, 9, 30),
            )
        )
        self._assert_rejected(
            self._request(
                equipment_id,
                status="CANCELLED",
                reported_at=reported,
                assigned_technician_id=employee_id,
                started_at=datetime(2025, 1, 10, 10, 0),
                completed_at=datetime(2025, 1, 10, 12, 0),
                cancelled_at=datetime(2025, 1, 10, 13, 0),
            )
        )
        # Start/assignment timestamps cannot precede reported_at, and a
        # technician timestamp requires a technician.
        self._assert_rejected(
            self._request(
                equipment_id,
                reported_at=reported,
                assigned_technician_id=employee_id,
                started_at=datetime(2025, 1, 10, 8, 59),
            )
        )
        self._assert_rejected(
            self._request(
                equipment_id,
                reported_at=reported,
                assigned_technician_id=employee_id,
                technician_assigned_at=datetime(2025, 1, 10, 8, 59),
            )
        )
        self._assert_rejected(
            self._request(
                equipment_id,
                reported_at=reported,
                technician_assigned_at=datetime(2025, 1, 10, 9, 30),
            )
        )

    def test_maintenance_events_constraints_and_foreign_keys(self):
        equipment_id = self._create_equipment()
        employee_id = self._create_employee()
        request_id = insert_row(
            self.database,
            maintenance_requests,
            self._request(equipment_id),
        )
        insert_row(
            self.database,
            maintenance_events,
            {
                "maintenance_request_id": request_id,
                "event_type": "CREATED",
                "to_status": "OPEN",
                "occurred_at": datetime(2025, 1, 10, 9, 0),
                "notes": "Created",
            },
        )
        insert_row(
            self.database,
            maintenance_events,
            {
                "maintenance_request_id": request_id,
                "event_type": "TECHNICIAN_ASSIGNED",
                "technician_id": employee_id,
                "occurred_at": datetime(2025, 1, 10, 9, 30),
            },
        )

        for values in (
            {
                "maintenance_request_id": 999,
                "event_type": "CREATED",
            },
            {
                "maintenance_request_id": request_id,
                "event_type": "DELETED",
            },
            {
                "maintenance_request_id": request_id,
                "event_type": "UPDATED",
                "from_status": "UNKNOWN",
            },
            {
                "maintenance_request_id": request_id,
                "event_type": "UPDATED",
                "to_status": "UNKNOWN",
            },
            {
                "maintenance_request_id": request_id,
                "event_type": "TECHNICIAN_ASSIGNED",
                "technician_id": 999,
            },
        ):
            with self.assertRaises(IntegrityError):
                insert_row(self.database, maintenance_events, values)

        # History rows block deletion of the records they reference.
        for table, row_id in (
            (maintenance_requests, request_id),
            (equipment, equipment_id),
            (employees, employee_id),
        ):
            with self.assertRaises(IntegrityError):
                with self.database.transaction() as connection:
                    connection.execute(
                        delete(table).where(table.c.id == row_id)
                    )

    def test_maintenance_indexes_exist(self):
        self.database.initialize()
        with self.database.connect() as connection:
            inspector = inspect(connection)
            request_indexes = {
                index["name"]
                for index in inspector.get_indexes("maintenance_requests")
            }
            event_indexes = {
                index["name"]
                for index in inspector.get_indexes("maintenance_events")
            }
        self.assertTrue(
            {
                "idx_maintenance_equipment",
                "idx_maintenance_status",
                "idx_maintenance_priority",
                "idx_maintenance_category",
                "idx_maintenance_technician",
                "idx_maintenance_requested_by",
                "idx_maintenance_reported_at",
                "uq_active_maintenance_per_equipment",
            }.issubset(request_indexes)
        )
        self.assertTrue(
            {
                "idx_maintenance_events_request",
                "idx_maintenance_events_technician",
                "idx_maintenance_events_occurred_at",
            }.issubset(event_indexes)
        )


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
