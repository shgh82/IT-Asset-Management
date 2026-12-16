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
from datetime import datetime

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError

from app.core.database import Database
from app.core.exceptions import (
    DatabaseError,
    DuplicateActiveMaintenanceError,
    DuplicateDepartmentNameError,
    DuplicateEmployeeCodeError,
    ValidationError,
)
from app.models.department import Department
from app.models.employee import Employee
from app.models.equipment import Equipment
from app.models.maintenance import MaintenanceRequest
from app.repositories.assignment_repository import AssignmentRepository
from app.repositories.department_repository import DepartmentRepository
from app.repositories.employee_repository import EmployeeRepository
from app.repositories.equipment_repository import EquipmentRepository
from app.repositories.maintenance_repository import MaintenanceRepository
from app.services.assignment_service import AssignmentService
from app.services.department_service import DepartmentService
from app.services.employee_service import EmployeeService
from app.services.maintenance_service import MaintenanceService

POSTGRES_URL = os.environ.get("TEST_POSTGRES_URL", "").strip()
SKIP_REASON = (
    "TEST_POSTGRES_URL is not set; PostgreSQL integration tests were not run."
)


def _create_schema(prefix: str) -> tuple[str, dict]:
    """Create one unique disposable schema and return its name/options."""
    schema_name = f"{prefix}_{uuid.uuid4().hex[:12]}"
    admin_engine = create_engine(POSTGRES_URL)
    try:
        with admin_engine.begin() as connection:
            connection.execute(text(f'CREATE SCHEMA "{schema_name}"'))
    finally:
        admin_engine.dispose()
    return schema_name, {"options": f"-csearch_path={schema_name}"}


def _drop_schema(schema_name: str) -> None:
    """Drop only one test-created schema; never touches public data."""
    admin_engine = create_engine(POSTGRES_URL)
    try:
        with admin_engine.begin() as connection:
            connection.execute(
                text(f'DROP SCHEMA IF EXISTS "{schema_name}" CASCADE')
            )
    finally:
        admin_engine.dispose()


@unittest.skipUnless(POSTGRES_URL, SKIP_REASON)
class PostgresAssignmentIntegrationTests(unittest.TestCase):
    """Assignment behaviour against a real PostgreSQL server."""

    @classmethod
    def setUpClass(cls):
        cls.schema_name, cls.connect_args = _create_schema("phase02_test")

    @classmethod
    def tearDownClass(cls):
        _drop_schema(cls.schema_name)

    def setUp(self):
        self.database = Database(POSTGRES_URL, connect_args=self.connect_args)
        self.database.initialize()

        with self.database.transaction() as connection:
            connection.execute(
                text(
                    "TRUNCATE maintenance_events, maintenance_requests, "
                    "assignments, employees, equipment, departments "
                    "RESTART IDENTITY CASCADE"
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


@unittest.skipUnless(POSTGRES_URL, SKIP_REASON)
class PostgresMaintenanceIntegrationTests(unittest.TestCase):
    """Phase 03 maintenance workflows and concurrency on real PostgreSQL."""

    @classmethod
    def setUpClass(cls):
        cls.schema_name, cls.connect_args = _create_schema("phase03_test")

    @classmethod
    def tearDownClass(cls):
        _drop_schema(cls.schema_name)

    def setUp(self):
        self.database = Database(POSTGRES_URL, connect_args=self.connect_args)
        self.database.initialize()
        with self.database.transaction() as connection:
            connection.execute(
                text(
                    "TRUNCATE maintenance_events, maintenance_requests, "
                    "assignments, employees, equipment, departments "
                    "RESTART IDENTITY CASCADE"
                )
            )

        department = DepartmentRepository(self.database).add(
            Department(name="IT Support")
        )
        self.requester = EmployeeRepository(self.database).add(
            Employee(
                employee_code="EMP-0001",
                full_name="Requester One",
                department_id=department.id,
            )
        )
        self.technician = EmployeeRepository(self.database).add(
            Employee(
                employee_code="EMP-0002",
                full_name="Technician One",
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
        self.maintenance_repository = MaintenanceRepository(self.database)
        self.assignment_service = AssignmentService(
            self.database,
            self.assignment_repository,
            self.equipment_repository,
            self.employee_repository,
        )
        self.maintenance_service = MaintenanceService(
            self.database,
            self.maintenance_repository,
            self.equipment_repository,
            self.employee_repository,
            self.assignment_repository,
        )

    def tearDown(self):
        self.database.dispose()

    def request_data(self, reported_at="2025-02-01 09:00:00", **overrides):
        data = {
            "equipment_id": self.equipment.id,
            "description": "Laptop does not power on",
            "category": "CORRECTIVE",
            "priority": "HIGH",
            "requested_by_employee_id": self.requester.id,
            "reported_at": reported_at,
            "notes": "Reported at the service desk",
        }
        data.update(overrides)
        return data

    def assignment_data(self, assigned_at="2025-01-10 09:00:00"):
        return {
            "equipment_id": self.equipment.id,
            "employee_id": self.requester.id,
            "assigned_at": assigned_at,
            "condition_at_delivery": "GOOD",
            "notes": "Issued for project work",
        }

    def query_scalar(self, sql: str):
        with self.database.connect() as connection:
            return connection.execute(text(sql)).scalar_one()

    def test_full_lifecycle_assignment_and_history_on_postgres(self):
        request = self.maintenance_service.create_maintenance_request(
            self.request_data()
        )
        self.assertEqual(request.status, "OPEN")
        self.assertEqual(
            self.equipment_repository.get(self.equipment.id).status,
            "IN_REPAIR",
        )
        self.maintenance_service.assign_technician(
            request.id,
            {
                "technician_id": self.technician.id,
                "assigned_at": "2025-02-01 09:15:00",
            },
        )
        self.maintenance_service.start_maintenance(
            request.id, {"started_at": "2025-02-01 09:30:00"}
        )
        recorded = self.maintenance_service.record_work(
            request.id,
            {
                "diagnosis": "Faulty cooling fan",
                "work_performed": "Replaced cooling fan",
                "repair_cost": 30.0,
            },
        )
        self.assertEqual(recorded.repair_cost, 30.0)
        completed = self.maintenance_service.complete_maintenance(
            request.id,
            {
                "completed_at": "2025-02-02 12:00:00",
                "repair_result": "Quiet operation restored",
                "notes": "Bench tested for one hour",
            },
        )
        self.assertEqual(completed.status, "COMPLETED")
        self.assertEqual(completed.repair_result, "Quiet operation restored")
        # 2025-02-01 09:30 -> 2025-02-02 12:00 = 26 h 30 min.
        self.assertEqual(completed.duration_minutes, (26 * 60) + 30)
        self.assertEqual(
            self.equipment_repository.get(self.equipment.id).status,
            "IN_STOCK",
        )
        self.assertEqual(
            self.query_scalar("SELECT COUNT(*) FROM maintenance_requests"), 1
        )
        self.assertEqual(
            self.query_scalar("SELECT COUNT(*) FROM maintenance_events"), 5
        )
        self.assertEqual(
            [
                event.event_type
                for event in self.maintenance_service.get_maintenance_events(
                    request.id
                )
            ],
            [
                "CREATED",
                "TECHNICIAN_ASSIGNED",
                "STARTED",
                "WORK_RECORDED",
                "COMPLETED",
            ],
        )

        # Assignment is allowed again after maintenance completes, and the
        # assignment history remains available unchanged.
        assignment = self.assignment_service.assign_equipment(
            self.assignment_data(assigned_at="2025-02-03 09:00:00")
        )
        self.assertEqual(
            self.equipment_repository.get(self.equipment.id).status,
            "ASSIGNED",
        )
        returned = self.assignment_service.return_equipment(
            assignment.id,
            {
                "returned_at": "2025-02-04 10:00:00",
                "condition_at_return": "GOOD",
                "return_notes": "Returned after repair",
            },
        )
        self.assertEqual(returned.returned_at, "2025-02-04 10:00:00")
        history = self.assignment_service.get_equipment_history(self.equipment.id)
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0].assignment.returned_at, "2025-02-04 10:00:00")
        self.assertEqual(history[0].assignment.notes, "Issued for project work")

        # A second maintenance cycle is allowed now; the old request stays
        # in history while only one request is active.
        second = self.maintenance_service.create_maintenance_request(
            self.request_data(reported_at="2025-02-05 09:00:00")
        )
        self.assertEqual(
            self.equipment_repository.get(self.equipment.id).status,
            "IN_REPAIR",
        )
        self.assertEqual(
            self.query_scalar("SELECT COUNT(*) FROM maintenance_requests"), 2
        )
        self.assertEqual(
            self.query_scalar(
                "SELECT COUNT(*) FROM maintenance_requests "
                "WHERE status IN ('OPEN', 'IN_PROGRESS')"
            ),
            1,
        )
        maintenance_history = (
            self.maintenance_service.get_equipment_maintenance_history(
                self.equipment.id
            )
        )
        self.assertEqual(
            [item.request.id for item in maintenance_history],
            [second.id, request.id],
        )
        self.assertEqual(
            [item.request.status for item in maintenance_history],
            ["OPEN", "COMPLETED"],
        )

    def test_equipment_under_maintenance_cannot_be_assigned(self):
        self.maintenance_service.create_maintenance_request(self.request_data())
        with self.assertRaisesRegex(ValidationError, "maintenance"):
            self.assignment_service.assign_equipment(
                self.assignment_data(assigned_at="2025-02-01 10:00:00")
            )
        self.assertEqual(
            self.query_scalar("SELECT COUNT(*) FROM assignments"), 0
        )
        self.assertEqual(
            self.equipment_repository.get(self.equipment.id).status,
            "IN_REPAIR",
        )
        self.assertEqual(
            self.query_scalar(
                "SELECT COUNT(*) FROM maintenance_requests WHERE status = 'OPEN'"
            ),
            1,
        )

    def test_assigned_equipment_cannot_enter_maintenance(self):
        assignment = self.assignment_service.assign_equipment(
            self.assignment_data()
        )
        with self.assertRaisesRegex(ValidationError, "assigned"):
            self.maintenance_service.create_maintenance_request(
                self.request_data(reported_at="2025-01-11 09:00:00")
            )
        self.assertEqual(
            self.query_scalar("SELECT COUNT(*) FROM maintenance_requests"), 0
        )
        self.assertEqual(
            self.equipment_repository.get(self.equipment.id).status,
            "ASSIGNED",
        )

        returned = self.assignment_service.return_equipment(
            assignment.id,
            {
                "returned_at": "2025-01-20 10:00:00",
                "condition_at_return": "GOOD",
                "return_notes": "Returned before repair",
            },
        )
        self.assertEqual(returned.returned_at, "2025-01-20 10:00:00")
        self.assertEqual(
            self.equipment_repository.get(self.equipment.id).status,
            "IN_STOCK",
        )

        request = self.maintenance_service.create_maintenance_request(
            self.request_data(reported_at="2025-01-21 09:00:00")
        )
        self.assertEqual(request.status, "OPEN")
        self.assertEqual(
            self.equipment_repository.get(self.equipment.id).status,
            "IN_REPAIR",
        )
        self.assertEqual(
            self.query_scalar("SELECT COUNT(*) FROM assignments"), 1
        )
        history = self.assignment_service.get_equipment_history(self.equipment.id)
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0].assignment.id, assignment.id)
        self.assertEqual(history[0].assignment.returned_at, "2025-01-20 10:00:00")

    def test_postgres_unique_and_check_errors_are_translated_precisely(self):
        self.maintenance_service.create_maintenance_request(self.request_data())
        with self.assertRaises(DuplicateActiveMaintenanceError):
            self.maintenance_repository.add(
                MaintenanceRequest(
                    equipment_id=self.equipment.id,
                    description="Second active request",
                    category="CORRECTIVE",
                    priority="MEDIUM",
                    status="OPEN",
                    reported_at="2025-02-02 09:00:00",
                )
            )

        with self.assertRaises(DatabaseError) as foreign_key_error:
            self.maintenance_repository.add(
                MaintenanceRequest(
                    equipment_id=999,
                    description="Unknown equipment",
                    category="CORRECTIVE",
                    priority="MEDIUM",
                    status="OPEN",
                    reported_at="2025-02-02 09:00:00",
                )
            )
        self.assertNotIsInstance(
            foreign_key_error.exception, DuplicateActiveMaintenanceError
        )

        second_equipment = EquipmentRepository(self.database).add(
            Equipment(
                asset_code="LT-0002",
                name="Second Laptop",
                category="LAPTOP",
                purchase_date="2024-01-15",
                status="IN_STOCK",
            )
        )
        with self.assertRaises(DatabaseError) as check_error:
            self.maintenance_repository.add(
                MaintenanceRequest(
                    equipment_id=second_equipment.id,
                    description="Invalid status",
                    category="CORRECTIVE",
                    priority="MEDIUM",
                    status="BROKEN",
                    reported_at="2025-02-02 09:00:00",
                )
            )
        self.assertNotIsInstance(
            check_error.exception, DuplicateActiveMaintenanceError
        )
        self.assertEqual(
            self.query_scalar("SELECT COUNT(*) FROM maintenance_requests"), 1
        )
        self.assertEqual(
            self.equipment_repository.get(self.equipment.id).status,
            "IN_REPAIR",
        )

    def test_concurrent_maintenance_create_has_exactly_one_winner(self):
        results = []
        barrier = threading.Barrier(2)

        def try_to_create():
            database = Database(POSTGRES_URL, connect_args=self.connect_args)
            try:
                service = MaintenanceService(
                    database,
                    MaintenanceRepository(database),
                    EquipmentRepository(database),
                    EmployeeRepository(database),
                    AssignmentRepository(database),
                )
                barrier.wait(timeout=15)
                try:
                    saved = service.create_maintenance_request(
                        self.request_data()
                    )
                    results.append(("ok", saved.id))
                except (ValidationError, DatabaseError) as error:
                    results.append(("rejected", str(error)))
            finally:
                database.dispose()

        first = threading.Thread(target=try_to_create)
        second = threading.Thread(target=try_to_create)
        first.start()
        second.start()
        first.join(timeout=30)
        second.join(timeout=30)

        self.assertFalse(first.is_alive())
        self.assertFalse(second.is_alive())
        self.assertEqual(len(results), 2)
        self.assertEqual(
            len([result for result in results if result[0] == "ok"]), 1
        )
        self.assertEqual(
            len([result for result in results if result[0] == "rejected"]), 1
        )
        self.assertEqual(
            self.query_scalar("SELECT COUNT(*) FROM maintenance_requests"), 1
        )
        self.assertEqual(
            self.query_scalar(
                "SELECT COUNT(*) FROM maintenance_requests "
                "WHERE status IN ('OPEN', 'IN_PROGRESS')"
            ),
            1,
        )
        self.assertEqual(
            self.query_scalar("SELECT COUNT(*) FROM maintenance_events"), 1
        )
        self.assertEqual(
            self.equipment_repository.get(self.equipment.id).status,
            "IN_REPAIR",
        )

    def test_concurrent_assignment_and_maintenance_create_have_one_winner(self):
        results = []
        barrier = threading.Barrier(2)

        def try_to_assign():
            database = Database(POSTGRES_URL, connect_args=self.connect_args)
            try:
                service = AssignmentService(
                    database,
                    AssignmentRepository(database),
                    EquipmentRepository(database),
                    EmployeeRepository(database),
                )
                barrier.wait(timeout=15)
                try:
                    saved = service.assign_equipment(self.assignment_data())
                    results.append(("assignment", "ok", str(saved.id)))
                except (ValidationError, DatabaseError) as error:
                    results.append(("assignment", "rejected", str(error)))
            finally:
                database.dispose()

        def try_to_create_maintenance():
            database = Database(POSTGRES_URL, connect_args=self.connect_args)
            try:
                service = MaintenanceService(
                    database,
                    MaintenanceRepository(database),
                    EquipmentRepository(database),
                    EmployeeRepository(database),
                    AssignmentRepository(database),
                )
                barrier.wait(timeout=15)
                try:
                    saved = service.create_maintenance_request(
                        self.request_data()
                    )
                    results.append(("maintenance", "ok", str(saved.id)))
                except (ValidationError, DatabaseError) as error:
                    results.append(("maintenance", "rejected", str(error)))
            finally:
                database.dispose()

        first = threading.Thread(target=try_to_assign)
        second = threading.Thread(target=try_to_create_maintenance)
        first.start()
        second.start()
        first.join(timeout=30)
        second.join(timeout=30)

        self.assertFalse(first.is_alive())
        self.assertFalse(second.is_alive())
        self.assertEqual(len(results), 2)
        winners = [kind for kind, status, _ in results if status == "ok"]
        self.assertEqual(len(winners), 1)
        self.assertEqual(
            len([result for result in results if result[1] == "rejected"]), 1
        )

        active_assignments = self.query_scalar(
            "SELECT COUNT(*) FROM assignments WHERE returned_at IS NULL"
        )
        request_count = self.query_scalar(
            "SELECT COUNT(*) FROM maintenance_requests"
        )
        equipment_status = self.equipment_repository.get(
            self.equipment.id
        ).status
        if winners[0] == "assignment":
            self.assertEqual(active_assignments, 1)
            self.assertEqual(request_count, 0)
            self.assertEqual(equipment_status, "ASSIGNED")
        else:
            self.assertEqual(active_assignments, 0)
            self.assertEqual(request_count, 1)
            self.assertEqual(equipment_status, "IN_REPAIR")

    def test_concurrent_completion_and_cancel_have_exactly_one_winner(self):
        request = self.maintenance_service.create_maintenance_request(
            self.request_data(reported_at="2025-01-10 09:00:00")
        )
        self.maintenance_service.assign_technician(
            request.id,
            {
                "technician_id": self.technician.id,
                "assigned_at": "2025-01-10 10:00:00",
            },
        )
        self.maintenance_service.start_maintenance(
            request.id, {"started_at": "2025-01-10 11:00:00"}
        )
        results = []
        barrier = threading.Barrier(2)

        def try_to_complete():
            database = Database(POSTGRES_URL, connect_args=self.connect_args)
            try:
                service = MaintenanceService(
                    database,
                    MaintenanceRepository(database),
                    EquipmentRepository(database),
                    EmployeeRepository(database),
                    AssignmentRepository(database),
                )
                barrier.wait(timeout=15)
                try:
                    saved = service.complete_maintenance(
                        request.id,
                        {
                            "completed_at": "2025-01-10 12:00:00",
                            "repair_result": "Fixed",
                            "work_performed": "Replaced screen",
                        },
                    )
                    results.append(("COMPLETED", "ok", str(saved.id)))
                except (ValidationError, DatabaseError) as error:
                    results.append(("COMPLETED", "rejected", str(error)))
            finally:
                database.dispose()

        def try_to_cancel():
            database = Database(POSTGRES_URL, connect_args=self.connect_args)
            try:
                service = MaintenanceService(
                    database,
                    MaintenanceRepository(database),
                    EquipmentRepository(database),
                    EmployeeRepository(database),
                    AssignmentRepository(database),
                )
                barrier.wait(timeout=15)
                try:
                    saved = service.cancel_maintenance(
                        request.id,
                        {
                            "cancelled_at": "2025-01-10 12:00:00",
                            "notes": "Duplicate request",
                        },
                    )
                    results.append(("CANCELLED", "ok", str(saved.id)))
                except (ValidationError, DatabaseError) as error:
                    results.append(("CANCELLED", "rejected", str(error)))
            finally:
                database.dispose()

        first = threading.Thread(target=try_to_complete)
        second = threading.Thread(target=try_to_cancel)
        first.start()
        second.start()
        first.join(timeout=30)
        second.join(timeout=30)

        self.assertFalse(first.is_alive())
        self.assertFalse(second.is_alive())
        self.assertEqual(len(results), 2)
        winners = [status for status, outcome, _ in results if outcome == "ok"]
        self.assertEqual(len(winners), 1)
        self.assertEqual(
            len([result for result in results if result[1] == "rejected"]), 1
        )

        final = self.maintenance_service.get_maintenance_request(request.id)
        self.assertEqual(final.status, winners[0])
        self.assertEqual(
            self.equipment_repository.get(self.equipment.id).status,
            "IN_STOCK",
        )
        events = self.maintenance_service.get_maintenance_events(request.id)
        self.assertEqual(
            [event.event_type for event in events],
            ["CREATED", "TECHNICIAN_ASSIGNED", "STARTED", winners[0]],
        )
        if winners[0] == "COMPLETED":
            self.assertEqual(final.completed_at, "2025-01-10 12:00:00")
            self.assertIsNone(final.cancelled_at)
            self.assertEqual(final.repair_result, "Fixed")
        else:
            self.assertEqual(final.cancelled_at, "2025-01-10 12:00:00")
            self.assertIsNone(final.completed_at)


LEGACY_POSTGRES_SCHEMA = (
    """
    CREATE TABLE departments (
        id SERIAL PRIMARY KEY,
        name TEXT NOT NULL UNIQUE
    )
    """,
    """
    CREATE TABLE employees (
        id SERIAL PRIMARY KEY,
        employee_code TEXT NOT NULL UNIQUE,
        full_name TEXT NOT NULL,
        phone TEXT,
        department_id INTEGER NOT NULL REFERENCES departments (id)
    )
    """,
    """
    CREATE TABLE equipment (
        id SERIAL PRIMARY KEY,
        asset_code TEXT NOT NULL UNIQUE,
        name TEXT NOT NULL,
        category TEXT NOT NULL,
        brand TEXT,
        model TEXT,
        serial_number TEXT,
        purchase_date TEXT NOT NULL,
        purchase_price DOUBLE PRECISION,
        warranty_expiry TEXT,
        location TEXT,
        status TEXT NOT NULL DEFAULT 'IN_STOCK',
        created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE TABLE assignments (
        id SERIAL PRIMARY KEY,
        equipment_id INTEGER NOT NULL REFERENCES equipment (id),
        employee_id INTEGER NOT NULL REFERENCES employees (id),
        assigned_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
        returned_at TIMESTAMP,
        condition_at_delivery TEXT NOT NULL DEFAULT 'GOOD',
        condition_at_return TEXT,
        notes TEXT,
        expected_return_date TEXT,
        return_notes TEXT
    )
    """,
    """
    CREATE TABLE maintenance_requests (
        id SERIAL PRIMARY KEY,
        equipment_id INTEGER NOT NULL REFERENCES equipment (id),
        description TEXT NOT NULL,
        priority TEXT NOT NULL DEFAULT 'MEDIUM',
        status TEXT NOT NULL DEFAULT 'OPEN',
        reported_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
        repair_date TEXT,
        repair_result TEXT,
        repair_cost DOUBLE PRECISION
    )
    """,
)


@unittest.skipUnless(POSTGRES_URL, SKIP_REASON)
class PostgresLegacyMaintenanceMigrationTests(unittest.TestCase):
    """A Phase 02 PostgreSQL schema migrates additively to Phase 03."""

    @classmethod
    def setUpClass(cls):
        cls.schema_name, cls.connect_args = _create_schema("phase03_legacy")
        admin_engine = create_engine(POSTGRES_URL, connect_args=cls.connect_args)
        try:
            with admin_engine.begin() as connection:
                for statement in LEGACY_POSTGRES_SCHEMA:
                    connection.execute(text(statement))
                connection.execute(
                    text(
                        "INSERT INTO departments (name) "
                        "VALUES ('IT Support')"
                    )
                )
                connection.execute(
                    text(
                        "INSERT INTO employees "
                        "(employee_code, full_name, department_id) "
                        "VALUES ('EMP-0001', 'Jane Doe', 1)"
                    )
                )
                connection.execute(
                    text(
                        "INSERT INTO equipment "
                        "(asset_code, name, category, purchase_date, status) "
                        "VALUES ('LT-0001', 'Old Laptop', 'LAPTOP', "
                        "'2024-01-15', 'IN_STOCK')"
                    )
                )
                connection.execute(
                    text(
                        "INSERT INTO assignments "
                        "(equipment_id, employee_id, assigned_at, "
                        "returned_at, condition_at_delivery, notes) "
                        "VALUES (1, 1, '2025-01-10 09:00:00', "
                        "'2025-01-20 10:00:00', 'GOOD', 'Legacy note')"
                    )
                )
                connection.execute(
                    text(
                        "INSERT INTO maintenance_requests "
                        "(equipment_id, description, priority, status, "
                        "reported_at, repair_date, repair_result, "
                        "repair_cost) VALUES (1, 'Old screen flicker', "
                        "'HIGH', 'OPEN', '2025-01-10 09:00:00', "
                        "'2025-01-11', 'Working', 25.0)"
                    )
                )
        finally:
            admin_engine.dispose()

    @classmethod
    def tearDownClass(cls):
        _drop_schema(cls.schema_name)

    def test_phase_two_postgres_schema_migrates_without_data_loss(self):
        database = Database(POSTGRES_URL, connect_args=self.connect_args)
        try:
            added = database.initialize()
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
            self.assertEqual(added.count("status"), 2)
            self.assertEqual(added.count("created_at"), 2)
            self.assertEqual(added.count("updated_at"), 2)

            legacy = MaintenanceRepository(database).get(1)
            self.assertIsNotNone(legacy)
            self.assertEqual(legacy.description, "Old screen flicker")
            self.assertEqual(legacy.priority, "HIGH")
            self.assertEqual(legacy.status, "OPEN")
            self.assertEqual(legacy.category, "CORRECTIVE")
            self.assertEqual(legacy.reported_at, "2025-01-10 09:00:00")
            self.assertEqual(legacy.repair_date, "2025-01-11")
            self.assertEqual(legacy.repair_result, "Working")
            self.assertEqual(legacy.repair_cost, 25.0)
            self.assertIsNone(legacy.requested_by_employee_id)
            self.assertIsNone(legacy.assigned_technician_id)
            self.assertIsNone(legacy.started_at)
            self.assertIsNone(legacy.diagnosis)
            self.assertIsNone(legacy.notes)

            with database.connect() as connection:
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
                department_indexes = {
                    index["name"]
                    for index in inspector.get_indexes("departments")
                }
                employee_indexes = {
                    index["name"]
                    for index in inspector.get_indexes("employees")
                }
                migrated_department = connection.execute(
                    text(
                        "SELECT name, description, status, created_at, "
                        "updated_at FROM departments WHERE id = 1"
                    )
                ).mappings().one()
                migrated_employee = connection.execute(
                    text(
                        "SELECT employee_code, status, created_at, "
                        "updated_at FROM employees WHERE id = 1"
                    )
                ).mappings().one()
                assignment_note = connection.execute(
                    text("SELECT notes FROM assignments WHERE id = 1")
                ).scalar_one()
                assignment_returned_at = connection.execute(
                    text("SELECT returned_at FROM assignments WHERE id = 1")
                ).scalar_one()
            self.assertIn("maintenance_events", tables)
            self.assertEqual(migrated_department["name"], "IT Support")
            self.assertEqual(migrated_department["status"], "ACTIVE")
            self.assertIsNone(migrated_department["description"])
            self.assertIsNone(migrated_department["created_at"])
            self.assertIsNone(migrated_department["updated_at"])
            self.assertEqual(
                migrated_employee["employee_code"], "EMP-0001"
            )
            self.assertEqual(migrated_employee["status"], "ACTIVE")
            self.assertIsNone(migrated_employee["created_at"])
            self.assertIsNone(migrated_employee["updated_at"])
            self.assertIn("idx_departments_status", department_indexes)
            self.assertIn("idx_employees_department", employee_indexes)
            self.assertIn("idx_employees_status", employee_indexes)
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
            self.assertEqual(assignment_note, "Legacy note")
            self.assertEqual(assignment_returned_at, datetime(2025, 1, 20, 10, 0))

            # The migrated partial unique index enforces the active rule on
            # PostgreSQL while keeping the legacy OPEN row.
            with self.assertRaises(IntegrityError):
                with database.transaction() as connection:
                    connection.execute(
                        text(
                            "INSERT INTO maintenance_requests "
                            "(equipment_id, description, priority, status, "
                            "reported_at) VALUES (1, 'Duplicate active', "
                            "'LOW', 'OPEN', '2025-02-01 09:00:00')"
                        )
                    )

            self.assertEqual(database.initialize(), [])
        finally:
            database.dispose()


@unittest.skipUnless(POSTGRES_URL, SKIP_REASON)
class PostgresEmployeeDepartmentIntegrationTests(unittest.TestCase):
    """Phase 04 employee/department workflows on real PostgreSQL."""

    @classmethod
    def setUpClass(cls):
        cls.schema_name, cls.connect_args = _create_schema("phase04_test")

    @classmethod
    def tearDownClass(cls):
        _drop_schema(cls.schema_name)

    def setUp(self):
        self.database = Database(POSTGRES_URL, connect_args=self.connect_args)
        self.database.initialize()
        with self.database.transaction() as connection:
            connection.execute(
                text(
                    "TRUNCATE maintenance_events, maintenance_requests, "
                    "assignments, employees, equipment, departments "
                    "RESTART IDENTITY CASCADE"
                )
            )

        self.department_repository = DepartmentRepository(self.database)
        self.employee_repository = EmployeeRepository(self.database)
        self.equipment_repository = EquipmentRepository(self.database)
        self.assignment_repository = AssignmentRepository(self.database)
        self.maintenance_repository = MaintenanceRepository(self.database)
        self.department_service = DepartmentService(
            self.database,
            self.department_repository,
            self.employee_repository,
        )
        self.employee_service = EmployeeService(
            self.database,
            self.employee_repository,
            self.department_repository,
        )
        self.assignment_service = AssignmentService(
            self.database,
            self.assignment_repository,
            self.equipment_repository,
            self.employee_repository,
        )
        self.maintenance_service = MaintenanceService(
            self.database,
            self.maintenance_repository,
            self.equipment_repository,
            self.employee_repository,
            self.assignment_repository,
        )

        self.department = self.department_service.create_department(
            {"name": "IT Support"}
        )
        self.other_department = self.department_service.create_department(
            {"name": "Finance"}
        )
        self.employee = self.employee_service.create_employee(
            {
                "employee_code": "EMP-0001",
                "full_name": "Jane Doe",
                "department_id": self.department.id,
            }
        )
        self.other_employee = self.employee_service.create_employee(
            {
                "employee_code": "EMP-0002",
                "full_name": "John Smith",
                "department_id": self.other_department.id,
            }
        )

    def tearDown(self):
        self.database.dispose()

    def query_scalar(self, sql: str):
        with self.database.connect() as connection:
            return connection.execute(text(sql)).scalar_one()

    def make_equipment(self, asset_code: str = "LT-0001"):
        return self.equipment_repository.add(
            Equipment(
                asset_code=asset_code,
                name="Demo Laptop",
                category="LAPTOP",
                purchase_date="2024-01-15",
                status="IN_STOCK",
            )
        )

    def assign(self, equipment_item, employee, assigned_at="2025-01-10 09:00:00"):
        return self.assignment_service.assign_equipment(
            {
                "equipment_id": equipment_item.id,
                "employee_id": employee.id,
                "assigned_at": assigned_at,
                "condition_at_delivery": "GOOD",
                "notes": "Issued for project work",
            }
        )

    def test_employee_lifecycle_assignment_and_transfer_history_on_postgres(self):
        first_equipment = self.make_equipment("LT-0001")
        first_assignment = self.assign(first_equipment, self.employee)
        self.assertEqual(
            self.equipment_repository.get(first_equipment.id).status,
            "ASSIGNED",
        )

        with self.assertRaisesRegex(ValidationError, "still holds 1"):
            self.employee_service.deactivate_employee(self.employee.id)
        returned = self.assignment_service.return_equipment(
            first_assignment.id,
            {
                "returned_at": "2025-01-20 10:00:00",
                "condition_at_return": "GOOD",
                "return_notes": "Returned before offboarding",
            },
        )
        self.assertEqual(returned.returned_at, "2025-01-20 10:00:00")

        deactivated = self.employee_service.deactivate_employee(
            self.employee.id
        )
        self.assertEqual(deactivated.status, "INACTIVE")
        self.assertEqual(
            self.query_scalar("SELECT status FROM employees WHERE id = 1"),
            "INACTIVE",
        )
        self.assertEqual(
            self.query_scalar("SELECT COUNT(*) FROM assignments"), 1
        )

        second_equipment = self.make_equipment("LT-0002")
        with self.assertRaisesRegex(ValidationError, "inactive"):
            self.assign(second_equipment, self.employee)
        self.assertEqual(
            self.equipment_repository.get(second_equipment.id).status,
            "IN_STOCK",
        )
        self.assertEqual(
            self.query_scalar("SELECT COUNT(*) FROM assignments"), 1
        )

        self.employee_service.reactivate_employee(self.employee.id)

        # Transfer to another department: only the employee row changes;
        # the assignment rows keep their employee reference and facts.
        transferred = self.employee_service.update_employee(
            self.employee.id,
            {"department_id": self.other_department.id},
        )
        self.assertEqual(transferred.department_id, self.other_department.id)
        self.assertEqual(
            self.assignment_repository.get(first_assignment.id).employee_id,
            self.employee.id,
        )
        self.assertEqual(
            self.assignment_repository.get(first_assignment.id).returned_at,
            "2025-01-20 10:00:00",
        )

        second_assignment = self.assign(
            second_equipment, self.employee, "2025-01-21 09:00:00"
        )
        history = self.assignment_service.get_employee_history(
            self.employee.id
        )
        self.assertEqual(
            [item.assignment.id for item in history],
            [second_assignment.id, first_assignment.id],
        )
        self.assertEqual(
            self.query_scalar(
                "SELECT COUNT(*) FROM assignments WHERE returned_at IS NULL"
            ),
            1,
        )

    def test_maintenance_technician_eligibility_and_history_on_postgres(self):
        equipment_item = self.make_equipment("LT-0001")
        request = self.maintenance_service.create_maintenance_request(
            {
                "equipment_id": equipment_item.id,
                "description": "Laptop does not power on",
                "category": "CORRECTIVE",
                "priority": "HIGH",
                "requested_by_employee_id": self.other_employee.id,
                "reported_at": "2025-01-10 09:00:00",
            }
        )
        self.employee_service.deactivate_employee(self.employee.id)
        with self.assertRaisesRegex(ValidationError, "inactive"):
            self.maintenance_service.assign_technician(
                request.id,
                {
                    "technician_id": self.employee.id,
                    "assigned_at": "2025-01-10 10:00:00",
                },
            )
        self.assertEqual(
            self.query_scalar("SELECT COUNT(*) FROM maintenance_events"), 1
        )

        self.employee_service.reactivate_employee(self.employee.id)
        self.maintenance_service.assign_technician(
            request.id,
            {
                "technician_id": self.employee.id,
                "assigned_at": "2025-01-10 10:00:00",
            },
        )
        with self.assertRaisesRegex(ValidationError, "technician"):
            self.employee_service.deactivate_employee(self.employee.id)

        self.maintenance_service.start_maintenance(
            request.id, {"started_at": "2025-01-10 11:00:00"}
        )
        self.maintenance_service.complete_maintenance(
            request.id,
            {
                "completed_at": "2025-01-11 12:00:00",
                "repair_result": "Working normally",
                "work_performed": "Replaced power supply",
            },
        )
        deactivated = self.employee_service.deactivate_employee(
            self.employee.id
        )
        self.assertEqual(deactivated.status, "INACTIVE")
        self.assertEqual(
            self.query_scalar(
                "SELECT assigned_technician_id FROM maintenance_requests "
                "WHERE id = 1"
            ),
            self.employee.id,
        )
        self.assertEqual(
            self.query_scalar("SELECT COUNT(*) FROM maintenance_events"), 4
        )
        history = self.maintenance_service.get_technician_maintenance_history(
            self.employee.id
        )
        self.assertEqual([item.request.id for item in history], [request.id])
        self.assertEqual(history[0].request.status, "COMPLETED")
        self.assertEqual(history[0].technician_code, "EMP-0001")

    def test_postgres_unique_and_check_errors_are_translated_precisely(self):
        with self.assertRaises(DuplicateDepartmentNameError):
            self.department_repository.add(Department(name="IT Support"))
        with self.assertRaises(DatabaseError) as department_check_error:
            self.department_repository.add(
                Department(name="Legacy", status="ARCHIVED")
            )
        self.assertNotIsInstance(
            department_check_error.exception, DuplicateDepartmentNameError
        )

        with self.assertRaises(DuplicateEmployeeCodeError):
            self.employee_repository.add(
                Employee(
                    employee_code="EMP-0001",
                    full_name="Duplicate Code",
                    department_id=self.department.id,
                )
            )
        with self.assertRaises(DatabaseError) as employee_fk_error:
            self.employee_repository.add(
                Employee(
                    employee_code="EMP-9000",
                    full_name="Missing Department",
                    department_id=999,
                )
            )
        self.assertNotIsInstance(
            employee_fk_error.exception, DuplicateEmployeeCodeError
        )
        with self.assertRaises(DatabaseError) as employee_check_error:
            self.employee_repository.add(
                Employee(
                    employee_code="EMP-9001",
                    full_name="Invalid Status",
                    department_id=self.department.id,
                    status="RETIRED",
                )
            )
        self.assertNotIsInstance(
            employee_check_error.exception, DuplicateEmployeeCodeError
        )

        with self.assertRaisesRegex(ValidationError, "already exists"):
            self.department_service.create_department({"name": "Finance"})
        with self.assertRaisesRegex(ValidationError, "already exists"):
            self.employee_service.create_employee(
                {
                    "employee_code": "EMP-0002",
                    "full_name": "Duplicate Service Code",
                    "department_id": self.department.id,
                }
            )
        with self.assertRaisesRegex(ValidationError, "already exists"):
            self.employee_service.update_employee(
                self.employee.id, {"employee_code": "EMP-0002"}
            )
        self.assertEqual(
            self.query_scalar("SELECT COUNT(*) FROM employees"), 2
        )
        self.assertEqual(
            self.query_scalar("SELECT COUNT(*) FROM departments"), 2
        )

    def test_concurrent_employee_creation_same_code_has_one_winner(self):
        results = []
        barrier = threading.Barrier(2)

        def try_to_create(department_id: int):
            database = Database(
                POSTGRES_URL, connect_args=self.connect_args
            )
            try:
                service = EmployeeService(
                    database,
                    EmployeeRepository(database),
                    DepartmentRepository(database),
                )
                barrier.wait(timeout=15)
                try:
                    saved = service.create_employee(
                        {
                            "employee_code": "EMP-RACE",
                            "full_name": "Race Employee",
                            "department_id": department_id,
                        }
                    )
                    results.append(("ok", saved.id))
                except (ValidationError, DatabaseError) as error:
                    results.append(("rejected", str(error)))
            finally:
                database.dispose()

        threads = [
            threading.Thread(
                target=try_to_create, args=(self.department.id,)
            ),
            threading.Thread(
                target=try_to_create, args=(self.other_department.id,)
            ),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)

        for thread in threads:
            self.assertFalse(thread.is_alive())
        self.assertEqual(len(results), 2)
        self.assertEqual(
            len([result for result in results if result[0] == "ok"]), 1
        )
        self.assertEqual(
            len([result for result in results if result[0] == "rejected"]),
            1,
        )
        self.assertEqual(
            self.query_scalar(
                "SELECT COUNT(*) FROM employees "
                "WHERE employee_code = 'EMP-RACE'"
            ),
            1,
        )

    def test_concurrent_deactivation_and_assignment_have_one_winner(self):
        equipment_item = self.make_equipment("LT-0001")
        results = []
        barrier = threading.Barrier(2)

        def try_to_deactivate():
            database = Database(
                POSTGRES_URL, connect_args=self.connect_args
            )
            try:
                service = EmployeeService(
                    database,
                    EmployeeRepository(database),
                    DepartmentRepository(database),
                )
                barrier.wait(timeout=15)
                try:
                    service.deactivate_employee(self.employee.id)
                    results.append(("deactivate", "ok"))
                except (ValidationError, DatabaseError) as error:
                    results.append(("deactivate", "rejected", str(error)))
            finally:
                database.dispose()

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
                    service.assign_equipment(
                        {
                            "equipment_id": equipment_item.id,
                            "employee_id": self.employee.id,
                            "assigned_at": "2025-01-10 09:00:00",
                            "condition_at_delivery": "GOOD",
                        }
                    )
                    results.append(("assign", "ok"))
                except (ValidationError, DatabaseError) as error:
                    results.append(("assign", "rejected", str(error)))
            finally:
                database.dispose()

        threads = [
            threading.Thread(target=try_to_deactivate),
            threading.Thread(target=try_to_assign),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)

        for thread in threads:
            self.assertFalse(thread.is_alive())
        self.assertEqual(len(results), 2)
        winners = [result for result in results if result[1] == "ok"]
        self.assertEqual(len(winners), 1)
        self.assertEqual(
            len([result for result in results if result[1] == "rejected"]),
            1,
        )

        employee_status = self.query_scalar(
            "SELECT status FROM employees WHERE id = "
            f"{self.employee.id}"
        )
        active_assignments = self.query_scalar(
            "SELECT COUNT(*) FROM assignments WHERE returned_at IS NULL"
        )
        equipment_status = self.equipment_repository.get(
            equipment_item.id
        ).status
        if winners[0][0] == "deactivate":
            self.assertEqual(employee_status, "INACTIVE")
            self.assertEqual(active_assignments, 0)
            self.assertEqual(equipment_status, "IN_STOCK")
        else:
            self.assertEqual(employee_status, "ACTIVE")
            self.assertEqual(active_assignments, 1)
            self.assertEqual(equipment_status, "ASSIGNED")

    def test_concurrent_department_deactivation_and_hiring_have_one_winner(self):
        department = self.department_service.create_department(
            {"name": "Operations"}
        )
        results = []
        barrier = threading.Barrier(2)

        def try_to_deactivate():
            database = Database(
                POSTGRES_URL, connect_args=self.connect_args
            )
            try:
                service = DepartmentService(
                    database,
                    DepartmentRepository(database),
                    EmployeeRepository(database),
                )
                barrier.wait(timeout=15)
                try:
                    service.deactivate_department(department.id)
                    results.append(("deactivate", "ok"))
                except (ValidationError, DatabaseError) as error:
                    results.append(("deactivate", "rejected", str(error)))
            finally:
                database.dispose()

        def try_to_create_employee():
            database = Database(
                POSTGRES_URL, connect_args=self.connect_args
            )
            try:
                service = EmployeeService(
                    database,
                    EmployeeRepository(database),
                    DepartmentRepository(database),
                )
                barrier.wait(timeout=15)
                try:
                    service.create_employee(
                        {
                            "employee_code": "EMP-RACE-DEPT",
                            "full_name": "Hire Race",
                            "department_id": department.id,
                        }
                    )
                    results.append(("hire", "ok"))
                except (ValidationError, DatabaseError) as error:
                    results.append(("hire", "rejected", str(error)))
            finally:
                database.dispose()

        threads = [
            threading.Thread(target=try_to_deactivate),
            threading.Thread(target=try_to_create_employee),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)

        for thread in threads:
            self.assertFalse(thread.is_alive())
        self.assertEqual(len(results), 2)
        winners = [result for result in results if result[1] == "ok"]
        self.assertEqual(len(winners), 1)
        self.assertEqual(
            len([result for result in results if result[1] == "rejected"]),
            1,
        )

        department_status = self.query_scalar(
            f"SELECT status FROM departments WHERE id = {department.id}"
        )
        employee_count = self.query_scalar(
            "SELECT COUNT(*) FROM employees "
            f"WHERE department_id = {department.id}"
        )
        if winners[0][0] == "deactivate":
            self.assertEqual(department_status, "INACTIVE")
            self.assertEqual(employee_count, 0)
        else:
            self.assertEqual(department_status, "ACTIVE")
            self.assertEqual(employee_count, 1)


if __name__ == "__main__":
    unittest.main()
