"""
Optional PostgreSQL integration tests.

They run only when ``TEST_POSTGRES_URL`` is set, for example::

    $env:TEST_POSTGRES_URL = "postgresql+psycopg://user:pass@localhost/testdb"
    python -m unittest tests.test_postgres_integration -v

The URL must point to a **disposable test database**. The test creates a
unique temporary schema, runs inside it, and drops only that schema. It
never touches the ``public`` schema or any application data.
"""

import os
import threading
import unittest
import uuid

from sqlalchemy import create_engine, text

from app.core.database import Database
from app.core.exceptions import DatabaseError, ValidationError
from app.models.department import Department
from app.models.employee import Employee
from app.models.equipment import Equipment
from app.repositories.assignment_repository import AssignmentRepository
from app.repositories.department_repository import DepartmentRepository
from app.repositories.employee_repository import EmployeeRepository
from app.repositories.equipment_repository import EquipmentRepository
from app.services.assignment_service import AssignmentService

POSTGRES_URL = os.environ.get("TEST_POSTGRES_URL", "").strip()
SKIP_REASON = (
    "TEST_POSTGRES_URL is not set; PostgreSQL integration tests were not run."
)


@unittest.skipUnless(POSTGRES_URL, SKIP_REASON)
class PostgresAssignmentIntegrationTests(unittest.TestCase):
    """Assignment behaviour against a real PostgreSQL server."""

    @classmethod
    def setUpClass(cls):
        cls.schema_name = "phase02_test_" + uuid.uuid4().hex[:12]
        cls.connect_args = {
            "options": f"-csearch_path={cls.schema_name}"
        }

        admin_engine = create_engine(POSTGRES_URL)
        try:
            with admin_engine.begin() as connection:
                connection.execute(
                    text(f'CREATE SCHEMA "{cls.schema_name}"')
                )
        finally:
            admin_engine.dispose()

    @classmethod
    def tearDownClass(cls):
        admin_engine = create_engine(POSTGRES_URL)
        try:
            with admin_engine.begin() as connection:
                connection.execute(
                    text(f'DROP SCHEMA IF EXISTS "{cls.schema_name}" CASCADE')
                )
        finally:
            admin_engine.dispose()

    def setUp(self):
        self.database = Database(POSTGRES_URL, connect_args=self.connect_args)
        self.database.initialize()

        with self.database.transaction() as connection:
            connection.execute(
                text(
                    "TRUNCATE assignments, maintenance_requests, employees, "
                    "equipment, departments RESTART IDENTITY CASCADE"
                )
            )

        department = DepartmentRepository(self.database).add(
            Department(name="IT Support")
        )
        self.employee = EmployeeRepository(self.database).add(
            Employee(
                employee_code="EMP-0001",
                full_name="Jane Doe",
                department_id=department.id,
            )
        )
        self.equipment = EquipmentRepository(self.database).add(
            Equipment(
                asset_code="LT-0001",
                name="Demo Laptop",
                category="LAPTOP",
                purchase_date="2024-01-15",
                status="IN_STOCK",
            )
        )

        self.assignment_repository = AssignmentRepository(self.database)
        self.equipment_repository = EquipmentRepository(self.database)
        self.employee_repository = EmployeeRepository(self.database)
        self.service = AssignmentService(
            self.database,
            self.assignment_repository,
            self.equipment_repository,
            self.employee_repository,
        )

    def tearDown(self):
        self.database.dispose()

    def assignment_data(self):
        return {
            "equipment_id": self.equipment.id,
            "employee_id": self.employee.id,
            "assigned_at": "2025-01-10 09:00:00",
            "condition_at_delivery": "GOOD",
        }

    def test_assign_and_return(self):
        assignment = self.service.assign_equipment(self.assignment_data())
        self.assertEqual(
            self.equipment_repository.get(self.equipment.id).status,
            "ASSIGNED",
        )
        returned = self.service.return_equipment(
            assignment.id,
            {
                "returned_at": "2025-02-01 10:00:00",
                "condition_at_return": "GOOD",
            },
        )
        self.assertEqual(returned.returned_at, "2025-02-01 10:00:00")
        self.assertEqual(
            self.equipment_repository.get(self.equipment.id).status,
            "IN_STOCK",
        )
        self.assertEqual(len(self.service.list_active_assignments()), 0)

    def test_concurrent_assignment_has_exactly_one_winner(self):
        results = []
        barrier = threading.Barrier(2)

        def try_to_assign():
            database = Database(
                POSTGRES_URL, connect_args=self.connect_args
            )
            try:
                service = AssignmentService(
                    database,
                    AssignmentRepository(database),
                    EquipmentRepository(database),
                    EmployeeRepository(database),
                )
                barrier.wait(timeout=15)
                try:
                    assignment = service.assign_equipment(
                        self.assignment_data()
                    )
                    results.append(("ok", assignment.id))
                except (ValidationError, DatabaseError) as error:
                    results.append(("rejected", str(error)))
            finally:
                database.dispose()

        first = threading.Thread(target=try_to_assign)
        second = threading.Thread(target=try_to_assign)
        first.start()
        second.start()
        first.join(timeout=30)
        second.join(timeout=30)

        self.assertFalse(first.is_alive())
        self.assertFalse(second.is_alive())
        self.assertEqual(len(results), 2)
        winners = [result for result in results if result[0] == "ok"]
        rejected = [result for result in results if result[0] == "rejected"]
        self.assertEqual(len(winners), 1)
        self.assertEqual(len(rejected), 1)

        with self.database.connect() as connection:
            active_count = connection.execute(
                text(
                    "SELECT COUNT(*) FROM assignments "
                    "WHERE returned_at IS NULL"
                )
            ).scalar_one()
        self.assertEqual(active_count, 1)
        self.assertEqual(
            self.equipment_repository.get(self.equipment.id).status,
            "ASSIGNED",
        )


if __name__ == "__main__":
    unittest.main()
