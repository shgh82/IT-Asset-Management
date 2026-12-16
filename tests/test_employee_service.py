"""Tests for EmployeeService: CRUD, search, lifecycle and safe deletion."""

import unittest
from datetime import datetime
from unittest.mock import patch

from sqlalchemy import func, select

from app.core.database import assignments, maintenance_events, maintenance_requests
from app.core.exceptions import (
    DatabaseError,
    DuplicateEmployeeCodeError,
    NotFoundError,
    ValidationError,
)
from app.models.department import DepartmentStatus
from app.models.employee import EmployeeStatus
from app.repositories.assignment_repository import AssignmentRepository
from app.repositories.department_repository import DepartmentRepository
from app.repositories.employee_repository import EmployeeRepository
from app.repositories.equipment_repository import EquipmentRepository
from app.repositories.maintenance_repository import MaintenanceRepository
from app.services.assignment_service import AssignmentService
from app.services.employee_service import EmployeeService
from app.services.maintenance_service import MaintenanceService
from tests.support import DatabaseTestCase


class EmployeeServiceTestCase(DatabaseTestCase):
    """Shared setup: active departments and a real EmployeeService."""

    def setUp(self):
        super().setUp()
        self.department = self.make_department("IT Support")
        self.other_department = self.make_department("Finance")
        self.department_repository = DepartmentRepository(self.database)
        self.employee_repository = EmployeeRepository(self.database)
        self.service = EmployeeService(
            self.database,
            self.employee_repository,
            self.department_repository,
        )

    def create_employee(self, **overrides):
        data = {
            "employee_code": "EMP-0001",
            "full_name": "Jane Doe",
            "department_id": self.department.id,
            "phone": "+1 555 0100",
        }
        data.update(overrides)
        return self.service.create_employee(data)

    def assignment_repository(self):
        return AssignmentRepository(self.database)

    def maintenance_repository(self):
        return MaintenanceRepository(self.database)

    def assignment_service(self):
        return AssignmentService(
            self.database,
            self.assignment_repository(),
            EquipmentRepository(self.database),
            self.employee_repository,
        )

    def maintenance_service(self):
        return MaintenanceService(
            self.database,
            self.maintenance_repository(),
            EquipmentRepository(self.database),
            self.employee_repository,
            self.assignment_repository(),
        )

    def assign_equipment_to(self, employee, asset_code="LT-0001"):
        equipment_item = self.make_equipment(asset_code=asset_code)
        return self.assignment_service().assign_equipment(
            {
                "equipment_id": equipment_item.id,
                "employee_id": employee.id,
                "assigned_at": "2025-01-10 09:00:00",
                "condition_at_delivery": "GOOD",
            }
        )

    def create_request_by(self, requester, asset_code="LT-0001"):
        equipment_item = self.make_equipment(asset_code=asset_code)
        return self.maintenance_service().create_maintenance_request(
            {
                "equipment_id": equipment_item.id,
                "description": "Laptop does not power on",
                "category": "CORRECTIVE",
                "priority": "HIGH",
                "requested_by_employee_id": requester.id,
                "reported_at": "2025-01-10 09:00:00",
            }
        )

    def create_request_for_technician(
        self,
        technician,
        asset_code="LT-0001",
        requester_code="EMP-REQ",
        start=False,
    ):
        requester = self.make_employee(
            department_id=self.department.id,
            employee_code=requester_code,
            full_name="Requester",
        )
        service = self.maintenance_service()
        equipment_item = self.make_equipment(asset_code=asset_code)
        request = service.create_maintenance_request(
            {
                "equipment_id": equipment_item.id,
                "description": "Laptop does not power on",
                "category": "CORRECTIVE",
                "priority": "HIGH",
                "requested_by_employee_id": requester.id,
                "reported_at": "2025-01-10 09:00:00",
            }
        )
        service.assign_technician(
            request.id,
            {
                "technician_id": technician.id,
                "assigned_at": "2025-01-10 10:00:00",
            },
        )
        if start:
            service.start_maintenance(
                request.id, {"started_at": "2025-01-10 11:00:00"}
            )
        return request


class EmployeeServiceCreateTests(EmployeeServiceTestCase):
    def test_create_employee_returns_stored_record_with_active_default(self):
        saved = self.service.create_employee(
            {
                "employee_code": "  EMP-0100  ",
                "full_name": "  Ada Lovelace  ",
                "department_id": str(self.department.id),
                "phone": "  +1 (555) 010-0200  ",
            }
        )
        self.assertIsNotNone(saved.id)
        self.assertEqual(saved.employee_code, "EMP-0100")
        self.assertEqual(saved.full_name, "Ada Lovelace")
        self.assertEqual(saved.phone, "+1 (555) 010-0200")
        self.assertEqual(saved.department_id, self.department.id)
        self.assertEqual(saved.status, EmployeeStatus.ACTIVE.value)
        self.assertTrue(saved.is_active)
        self.assertIsNotNone(saved.created_at)
        self.assertIsNotNone(saved.updated_at)

    def test_create_normalizes_empty_phone_to_none(self):
        saved = self.create_employee(phone="   ")
        self.assertIsNone(saved.phone)

    def test_create_accepts_explicit_inactive_and_enum_status(self):
        inactive = self.create_employee(
            employee_code="EMP-0001", status="INACTIVE"
        )
        active = self.create_employee(
            employee_code="EMP-0002", status=EmployeeStatus.ACTIVE
        )
        self.assertEqual(inactive.status, "INACTIVE")
        self.assertFalse(inactive.is_active)
        self.assertEqual(active.status, "ACTIVE")

    def test_create_rejects_duplicate_employee_code(self):
        self.create_employee(employee_code="EMP-0001")
        with self.assertRaisesRegex(ValidationError, "already exists"):
            self.create_employee(
                employee_code="EMP-0001", full_name="Another Person"
            )
        self.assertEqual(len(self.service.list_employees()), 1)

    def test_create_rejects_missing_and_inactive_department(self):
        with self.assertRaises(NotFoundError):
            self.create_employee(department_id=999)

        inactive_department = self.make_department(
            "Archive", status=DepartmentStatus.INACTIVE.value
        )
        with self.assertRaisesRegex(ValidationError, "INACTIVE"):
            self.create_employee(department_id=inactive_department.id)
        self.assertEqual(len(self.service.list_employees()), 0)

    def test_create_rejects_invalid_payloads(self):
        for payload in (
            None,
            "EMP-0001",
            {},
            {"employee_code": "EMP-0001", "full_name": "Jane"},
            {"employee_code": "", "full_name": "Jane", "department_id": 1},
            {
                "employee_code": "bad code",
                "full_name": "Jane",
                "department_id": self.department.id,
            },
            {
                "employee_code": "EMP-0001",
                "full_name": "   ",
                "department_id": self.department.id,
            },
            {
                "employee_code": "EMP-0001",
                "full_name": "Jane",
                "department_id": 0,
            },
            {
                "employee_code": "EMP-0001",
                "full_name": "Jane",
                "department_id": self.department.id,
                "status": "RETIRED",
            },
            {
                "employee_code": "EMP-0001",
                "full_name": "Jane",
                "department_id": self.department.id,
                "phone": "call-me",
            },
            {
                "employee_code": "EMP-0001",
                "full_name": "Jane",
                "department_id": self.department.id,
                "id": 5,
            },
            {
                "employee_code": "EMP-0001",
                "full_name": "Jane",
                "department_id": self.department.id,
                "extra": 1,
            },
        ):
            with self.subTest(payload=payload):
                with self.assertRaises(ValidationError):
                    self.service.create_employee(payload)
        self.assertEqual(len(self.service.list_employees()), 0)

    def test_create_translates_only_duplicate_code_conflicts(self):
        with patch.object(
            self.employee_repository,
            "add",
            side_effect=DuplicateEmployeeCodeError("simulated duplicate"),
        ):
            with self.assertRaisesRegex(ValidationError, "already exists"):
                self.create_employee()

        with patch.object(
            self.employee_repository,
            "add",
            side_effect=DatabaseError("simulated foreign-key failure"),
        ):
            with self.assertRaises(DatabaseError) as caught:
                self.create_employee()
        self.assertNotIsInstance(caught.exception, ValidationError)
        self.assertIn("simulated foreign-key failure", str(caught.exception))


class EmployeeServiceReadSearchTests(EmployeeServiceTestCase):
    def test_get_employee_and_missing_or_invalid_id(self):
        saved = self.create_employee()
        self.assertEqual(self.service.get_employee(saved.id), saved)
        with self.assertRaises(NotFoundError):
            self.service.get_employee(999)
        for invalid_id in (0, -1, "abc", True, None):
            with self.subTest(invalid_id=invalid_id):
                with self.assertRaises(ValidationError):
                    self.service.get_employee(invalid_id)

    def test_list_employees_joins_department_and_sorts_by_code(self):
        self.create_employee(
            employee_code="EMP-0002",
            full_name="Grace Hopper",
            department_id=self.other_department.id,
        )
        self.create_employee(employee_code="EMP-0001", full_name="Ada Lovelace")
        listed = self.service.list_employees()
        self.assertEqual(
            [item.employee_code for item in listed], ["EMP-0001", "EMP-0002"]
        )
        self.assertEqual(
            [item.department_name for item in listed],
            ["IT Support", "Finance"],
        )
        self.assertEqual(listed[0].full_name, "Ada Lovelace")
        self.assertEqual(listed[0].status, "ACTIVE")
        self.assertEqual(listed[0].employee.id, listed[0].employee.id)

    def test_list_active_and_inactive_employees(self):
        active = self.create_employee(employee_code="EMP-0001")
        inactive = self.create_employee(
            employee_code="EMP-0002", status="INACTIVE"
        )
        self.assertEqual(
            [item.employee.id for item in self.service.list_active_employees()],
            [active.id],
        )
        self.assertEqual(
            [
                item.employee.id
                for item in self.service.list_inactive_employees()
            ],
            [inactive.id],
        )

    def test_get_employees_by_department_with_optional_status(self):
        first = self.create_employee(employee_code="EMP-0001")
        second = self.create_employee(
            employee_code="EMP-0002", status="INACTIVE"
        )
        self.create_employee(
            employee_code="EMP-0003",
            department_id=self.other_department.id,
        )

        all_members = self.service.get_employees_by_department(
            self.department.id
        )
        self.assertEqual(
            [item.employee.id for item in all_members], [first.id, second.id]
        )
        active_members = self.service.get_employees_by_department(
            self.department.id, status="ACTIVE"
        )
        self.assertEqual(
            [item.employee.id for item in active_members], [first.id]
        )
        inactive_members = self.service.get_employees_by_department(
            self.department.id, status=EmployeeStatus.INACTIVE
        )
        self.assertEqual(
            [item.employee.id for item in inactive_members], [second.id]
        )

        with self.assertRaises(NotFoundError):
            self.service.get_employees_by_department(999)
        with self.assertRaises(ValidationError):
            self.service.get_employees_by_department(self.department.id, "BAD")

    def test_filters_by_department_status_or_both(self):
        it_active = self.create_employee(employee_code="EMP-0001")
        it_inactive = self.create_employee(
            employee_code="EMP-0002", status="INACTIVE"
        )
        finance_active = self.create_employee(
            employee_code="EMP-0003",
            department_id=self.other_department.id,
        )

        self.assertEqual(
            [
                item.employee.id
                for item in self.service.filter_employees(
                    department_id=self.department.id
                )
            ],
            [it_active.id, it_inactive.id],
        )
        self.assertEqual(
            [
                item.employee.id
                for item in self.service.filter_employees(
                    status="ACTIVE"
                )
            ],
            [it_active.id, finance_active.id],
        )
        self.assertEqual(
            [
                item.employee.id
                for item in self.service.filter_employees(
                    department_id=self.other_department.id,
                    status="ACTIVE",
                )
            ],
            [finance_active.id],
        )

        with self.assertRaisesRegex(ValidationError, "At least one filter"):
            self.service.filter_employees()
        with self.assertRaises(NotFoundError):
            self.service.filter_employees(department_id=999)
        with self.assertRaises(ValidationError):
            self.service.filter_employees(status="RETIRED")

    def test_search_employees_by_code_or_name_case_insensitively(self):
        self.create_employee(employee_code="EMP-0001", full_name="Ada Lovelace")
        self.create_employee(
            employee_code="EMP-0002", full_name="Grace Hopper"
        )
        by_code = self.service.search_employees("emp-0002")
        self.assertEqual(
            [item.employee_code for item in by_code], ["EMP-0002"]
        )
        by_name = self.service.search_employees("LOVELACE")
        self.assertEqual(
            [item.employee_code for item in by_name], ["EMP-0001"]
        )
        for term in (None, "", "   "):
            with self.subTest(term=term):
                with self.assertRaises(ValidationError):
                    self.service.search_employees(term)


class EmployeeServiceUpdateTests(EmployeeServiceTestCase):
    def test_update_descriptive_fields(self):
        saved = self.create_employee()
        updated = self.service.update_employee(
            saved.id,
            {
                "employee_code": "  EMP-0100  ",
                "full_name": "  Ada Byron  ",
                "phone": None,
            },
        )
        self.assertEqual(updated.employee_code, "EMP-0100")
        self.assertEqual(updated.full_name, "Ada Byron")
        self.assertIsNone(updated.phone)
        self.assertEqual(updated.department_id, self.department.id)
        self.assertEqual(updated.status, "ACTIVE")
        self.assertEqual(updated.created_at, saved.created_at)

    def test_update_transfers_employee_to_active_department(self):
        saved = self.create_employee()
        updated = self.service.update_employee(
            saved.id, {"department_id": str(self.other_department.id)}
        )
        self.assertEqual(updated.department_id, self.other_department.id)
        listed = self.service.get_employee(saved.id)
        self.assertEqual(listed.department_id, self.other_department.id)
        details = self.service.get_employees_by_department(
            self.other_department.id
        )
        self.assertEqual([item.employee.id for item in details], [saved.id])
        self.assertEqual(details[0].department_name, "Finance")

    def test_update_rejects_inactive_or_missing_department(self):
        saved = self.create_employee()
        inactive_department = self.make_department(
            "Archive", status=DepartmentStatus.INACTIVE.value
        )
        with self.assertRaisesRegex(ValidationError, "INACTIVE"):
            self.service.update_employee(
                saved.id, {"department_id": inactive_department.id}
            )
        with self.assertRaises(NotFoundError):
            self.service.update_employee(saved.id, {"department_id": 999})
        self.assertEqual(
            self.service.get_employee(saved.id).department_id,
            self.department.id,
        )

    def test_update_in_place_is_allowed_in_inactive_department(self):
        saved = self.create_employee()
        self.service.deactivate_employee(saved.id)
        self.make_department_service().deactivate_department(
            self.department.id
        )

        updated = self.service.update_employee(
            saved.id,
            {
                "full_name": "Renamed Member",
                "department_id": self.department.id,
            },
        )
        self.assertEqual(updated.full_name, "Renamed Member")
        self.assertEqual(updated.department_id, self.department.id)

        # Moving the same employee out to an ACTIVE department is allowed.
        moved = self.service.update_employee(
            saved.id, {"department_id": self.other_department.id}
        )
        self.assertEqual(moved.department_id, self.other_department.id)

    def test_update_rejects_duplicate_code_but_allows_own_code(self):
        first = self.create_employee(employee_code="EMP-0001")
        self.create_employee(employee_code="EMP-0002")
        with self.assertRaisesRegex(ValidationError, "already exists"):
            self.service.update_employee(
                first.id, {"employee_code": "EMP-0002"}
            )
        unchanged = self.service.update_employee(
            first.id, {"employee_code": "EMP-0001", "full_name": "New Name"}
        )
        self.assertEqual(unchanged.employee_code, "EMP-0001")
        self.assertEqual(unchanged.full_name, "New Name")
        self.assertEqual(
            self.service.get_employee(first.id).employee_code, "EMP-0001"
        )

    def test_update_rejects_status_changes_and_invalid_payloads(self):
        saved = self.create_employee()
        with self.assertRaisesRegex(ValidationError, "deactivate_employee"):
            self.service.update_employee(saved.id, {"status": "INACTIVE"})
        for changes in (
            None,
            {},
            {"full_name": "   "},
            {"employee_code": "bad code"},
            {"department_id": 0},
            {"phone": "call-me"},
            {"id": saved.id},
            {"salary": 100},
        ):
            with self.subTest(changes=changes):
                with self.assertRaises(ValidationError):
                    self.service.update_employee(saved.id, changes)
        self.assertEqual(self.service.get_employee(saved.id).status, "ACTIVE")

    def test_update_unknown_employee_raises_not_found(self):
        with self.assertRaises(NotFoundError):
            self.service.update_employee(999, {"full_name": "Ghost"})
        with self.assertRaises(ValidationError):
            self.service.update_employee(0, {"full_name": "Ghost"})

    def test_update_translates_only_duplicate_code_conflicts(self):
        saved = self.create_employee()
        with patch.object(
            self.employee_repository,
            "update",
            side_effect=DuplicateEmployeeCodeError("simulated duplicate"),
        ):
            with self.assertRaisesRegex(ValidationError, "already exists"):
                self.service.update_employee(
                    saved.id, {"full_name": "New Name"}
                )

        with patch.object(
            self.employee_repository,
            "update",
            side_effect=DatabaseError("simulated update failure"),
        ):
            with self.assertRaises(DatabaseError) as caught:
                self.service.update_employee(
                    saved.id, {"full_name": "New Name"}
                )
        self.assertNotIsInstance(caught.exception, ValidationError)


class EmployeeServiceLifecycleTests(EmployeeServiceTestCase):
    def test_deactivate_employee_without_active_work(self):
        saved = self.create_employee()
        deactivated = self.service.deactivate_employee(saved.id)
        self.assertEqual(deactivated.status, EmployeeStatus.INACTIVE.value)
        self.assertFalse(deactivated.is_active)
        self.assertEqual(deactivated.created_at, saved.created_at)

        with self.assertRaisesRegex(ValidationError, "already INACTIVE"):
            self.service.deactivate_employee(saved.id)

        reactivated = self.service.reactivate_employee(saved.id)
        self.assertEqual(reactivated.status, EmployeeStatus.ACTIVE.value)
        self.assertTrue(reactivated.is_active)
        with self.assertRaisesRegex(ValidationError, "already ACTIVE"):
            self.service.reactivate_employee(saved.id)

    def test_deactivate_is_blocked_while_employee_holds_equipment(self):
        saved = self.create_employee()
        assignment = self.assign_equipment_to(saved)
        with self.assertRaisesRegex(ValidationError, "still holds 1"):
            self.service.deactivate_employee(saved.id)
        self.assertEqual(self.service.get_employee(saved.id).status, "ACTIVE")
        self.assertIsNone(
            self.assignment_repository().get(assignment.id).returned_at
        )

    def test_deactivate_is_allowed_after_equipment_is_returned(self):
        saved = self.create_employee()
        assignment = self.assign_equipment_to(saved)
        self.assignment_service().return_equipment(
            assignment.id,
            {
                "returned_at": "2025-01-20 10:00:00",
                "condition_at_return": "GOOD",
            },
        )
        deactivated = self.service.deactivate_employee(saved.id)
        self.assertEqual(deactivated.status, "INACTIVE")
        stored = self.assignment_repository().get(assignment.id)
        self.assertEqual(stored.employee_id, saved.id)
        self.assertEqual(stored.returned_at, "2025-01-20 10:00:00")

    def test_deactivate_is_blocked_while_employee_is_active_technician(self):
        saved = self.create_employee()
        request = self.create_request_for_technician(saved)
        with self.assertRaisesRegex(ValidationError, "technician"):
            self.service.deactivate_employee(saved.id)
        self.assertEqual(self.service.get_employee(saved.id).status, "ACTIVE")
        stored = self.maintenance_repository().get(request.id)
        self.assertEqual(stored.assigned_technician_id, saved.id)

    def test_deactivate_is_blocked_while_repair_is_in_progress(self):
        saved = self.create_employee()
        self.create_request_for_technician(saved, start=True)
        with self.assertRaisesRegex(ValidationError, "technician"):
            self.service.deactivate_employee(saved.id)
        self.assertEqual(self.service.get_employee(saved.id).status, "ACTIVE")

    def test_deactivate_is_allowed_for_requester_history_only(self):
        saved = self.create_employee()
        request = self.create_request_by(saved)
        deactivated = self.service.deactivate_employee(saved.id)
        self.assertEqual(deactivated.status, "INACTIVE")
        stored = self.maintenance_repository().get(request.id)
        self.assertEqual(stored.requested_by_employee_id, saved.id)
        self.assertEqual(stored.status, "OPEN")

    def test_deactivate_is_allowed_after_maintenance_is_completed(self):
        saved = self.create_employee()
        request = self.create_request_for_technician(saved)
        service = self.maintenance_service()
        service.start_maintenance(
            request.id, {"started_at": "2025-01-10 11:00:00"}
        )
        service.complete_maintenance(
            request.id,
            {
                "completed_at": "2025-01-11 12:00:00",
                "repair_result": "Working",
            },
        )
        deactivated = self.service.deactivate_employee(saved.id)
        self.assertEqual(deactivated.status, "INACTIVE")
        stored = self.maintenance_repository().get(request.id)
        self.assertEqual(stored.assigned_technician_id, saved.id)
        self.assertEqual(stored.status, "COMPLETED")
        self.assertEqual(
            len(service.get_maintenance_events(request.id)), 4
        )

    def test_deactivate_is_allowed_after_maintenance_is_cancelled(self):
        saved = self.create_employee()
        request = self.create_request_for_technician(saved)
        service = self.maintenance_service()
        service.cancel_maintenance(
            request.id, {"cancelled_at": "2025-01-10 12:00:00"}
        )
        deactivated = self.service.deactivate_employee(saved.id)
        self.assertEqual(deactivated.status, "INACTIVE")
        stored = self.maintenance_repository().get(request.id)
        self.assertEqual(stored.assigned_technician_id, saved.id)
        self.assertEqual(stored.status, "CANCELLED")

    def test_reactivate_requires_an_active_department(self):
        saved = self.create_employee()
        self.service.deactivate_employee(saved.id)
        department_service = self.make_department_service()
        department_service.deactivate_department(self.department.id)

        with self.assertRaisesRegex(ValidationError, "INACTIVE"):
            self.service.reactivate_employee(saved.id)
        self.assertEqual(self.service.get_employee(saved.id).status, "INACTIVE")

        department_service.reactivate_department(self.department.id)
        reactivated = self.service.reactivate_employee(saved.id)
        self.assertEqual(reactivated.status, "ACTIVE")

    def test_lifecycle_unknown_and_invalid_ids(self):
        for invalid_id in (0, -1, "abc", True):
            with self.subTest(invalid_id=invalid_id):
                with self.assertRaises(ValidationError):
                    self.service.deactivate_employee(invalid_id)
                with self.assertRaises(ValidationError):
                    self.service.reactivate_employee(invalid_id)
                with self.assertRaises(ValidationError):
                    self.service.delete_employee(invalid_id)
        with self.assertRaises(NotFoundError):
            self.service.deactivate_employee(999)
        with self.assertRaises(NotFoundError):
            self.service.reactivate_employee(999)
        with self.assertRaises(NotFoundError):
            self.service.delete_employee(999)


class EmployeeServiceDeletionTests(EmployeeServiceTestCase):
    def test_delete_employee_without_history_succeeds(self):
        saved = self.create_employee()
        self.assertTrue(self.service.delete_employee(saved.id))
        with self.assertRaises(NotFoundError):
            self.service.get_employee(saved.id)

    def test_delete_employee_with_returned_assignment_history_is_blocked(self):
        saved = self.create_employee()
        assignment = self.assign_equipment_to(saved)
        self.assignment_service().return_equipment(
            assignment.id,
            {
                "returned_at": "2025-01-20 10:00:00",
                "condition_at_return": "GOOD",
            },
        )
        with self.assertRaisesRegex(ValidationError, "cannot be deleted"):
            self.service.delete_employee(saved.id)
        self.assertEqual(self.service.get_employee(saved.id).id, saved.id)
        self.assertEqual(
            self.assignment_repository().get(assignment.id).employee_id,
            saved.id,
        )

    def test_delete_employee_as_maintenance_requester_is_blocked(self):
        saved = self.create_employee()
        request = self.create_request_by(saved)
        with self.assertRaisesRegex(ValidationError, "cannot be deleted"):
            self.service.delete_employee(saved.id)
        self.assertEqual(
            self.maintenance_repository().get(request.id).requested_by_employee_id,
            saved.id,
        )

    def test_delete_employee_as_technician_or_event_history_is_blocked(self):
        saved = self.create_employee()
        request = self.create_request_for_technician(saved)
        service = self.maintenance_service()
        service.start_maintenance(
            request.id, {"started_at": "2025-01-10 11:00:00"}
        )
        service.complete_maintenance(
            request.id,
            {
                "completed_at": "2025-01-11 12:00:00",
                "repair_result": "Working",
            },
        )
        with self.assertRaisesRegex(ValidationError, "cannot be deleted"):
            self.service.delete_employee(saved.id)
        with self.database.connect() as connection:
            request_count = connection.execute(
                select(func.count())
                .select_from(maintenance_requests)
                .where(
                    maintenance_requests.c.assigned_technician_id
                    == saved.id
                )
            ).scalar_one()
            event_count = connection.execute(
                select(func.count())
                .select_from(maintenance_events)
                .where(maintenance_events.c.technician_id == saved.id)
            ).scalar_one()
        self.assertEqual(request_count, 1)
        self.assertEqual(event_count, 3)
        self.assertEqual(
            self.service.get_employee(saved.id).status, "ACTIVE"
        )

    def test_delete_employee_after_direct_assignment_row_exists_is_blocked(self):
        saved = self.create_employee()
        equipment_item = self.make_equipment(asset_code="LT-0001")
        with self.database.transaction() as connection:
            connection.execute(
                assignments.insert().values(
                    equipment_id=equipment_item.id,
                    employee_id=saved.id,
                    assigned_at=datetime(2025, 1, 10, 9, 0),
                    returned_at=datetime(2025, 1, 20, 10, 0),
                )
            )
        with self.assertRaisesRegex(ValidationError, "cannot be deleted"):
            self.service.delete_employee(saved.id)
        self.assertIsNotNone(self.service.get_employee(saved.id))


if __name__ == "__main__":
    unittest.main()
