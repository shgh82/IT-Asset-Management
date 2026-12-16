"""Integration tests across Employee, Department, Assignment and Maintenance."""

import unittest

from sqlalchemy import func, select

from app.core.database import maintenance_events
from app.core.exceptions import NotFoundError, ValidationError
from app.models.employee import EmployeeStatus
from app.repositories.assignment_repository import AssignmentRepository
from app.repositories.department_repository import DepartmentRepository
from app.repositories.employee_repository import EmployeeRepository
from app.repositories.equipment_repository import EquipmentRepository
from app.repositories.maintenance_repository import MaintenanceRepository
from app.services.assignment_service import AssignmentService
from app.services.maintenance_service import MaintenanceService
from tests.support import DatabaseTestCase


class EmployeeDepartmentIntegrationTestCase(DatabaseTestCase):
    """Shared setup: real services wired to the same temporary database."""

    def setUp(self):
        super().setUp()
        self.department = self.make_department("IT Support")
        self.other_department = self.make_department("Finance")
        self.department_repository = DepartmentRepository(self.database)
        self.employee_repository = EmployeeRepository(self.database)
        self.equipment_repository = EquipmentRepository(self.database)
        self.assignment_repository = AssignmentRepository(self.database)
        self.maintenance_repository = MaintenanceRepository(self.database)

        self.department_service = self.make_department_service()
        self.employee_service = self.make_employee_service()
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

    def assign(self, employee, asset_code):
        equipment_item = self.make_equipment(asset_code=asset_code)
        return self.assignment_service.assign_equipment(
            {
                "equipment_id": equipment_item.id,
                "employee_id": employee.id,
                "assigned_at": "2025-01-10 09:00:00",
                "condition_at_delivery": "GOOD",
                "notes": "Issued for project work",
            }
        )

    def create_request(self, equipment_item, requester, **overrides):
        data = {
            "equipment_id": equipment_item.id,
            "description": "Laptop does not power on",
            "category": "CORRECTIVE",
            "priority": "HIGH",
            "requested_by_employee_id": requester.id,
            "reported_at": "2025-01-10 09:00:00",
        }
        data.update(overrides)
        return self.maintenance_service.create_maintenance_request(data)

    def assign_technician(self, request_id, technician, assigned_at):
        return self.maintenance_service.assign_technician(
            request_id,
            {
                "technician_id": technician.id,
                "assigned_at": assigned_at,
            },
        )

    def complete_request(self, request_id):
        self.maintenance_service.start_maintenance(
            request_id, {"started_at": "2025-01-10 11:00:00"}
        )
        return self.maintenance_service.complete_maintenance(
            request_id,
            {
                "completed_at": "2025-01-11 12:00:00",
                "repair_result": "Working normally",
                "work_performed": "Replaced power supply",
            },
        )


class AssignmentEligibilityIntegrationTests(EmployeeDepartmentIntegrationTestCase):
    def test_inactive_employee_cannot_receive_new_assignment(self):
        self.employee_service.deactivate_employee(self.employee.id)
        equipment_item = self.make_equipment(asset_code="LT-0001")
        with self.assertRaisesRegex(ValidationError, "inactive"):
            self.assignment_service.assign_equipment(
                {
                    "equipment_id": equipment_item.id,
                    "employee_id": self.employee.id,
                    "assigned_at": "2025-01-10 09:00:00",
                    "condition_at_delivery": "GOOD",
                }
            )
        self.assertEqual(self.assignment_repository.list_all_details(), [])
        self.assertEqual(
            self.equipment_repository.get(equipment_item.id).status,
            "IN_STOCK",
        )
        self.assertEqual(
            self.employee_service.get_employee(self.employee.id).status,
            "INACTIVE",
        )

    def test_reactivated_employee_can_receive_assignment(self):
        self.employee_service.deactivate_employee(self.employee.id)
        self.employee_service.reactivate_employee(self.employee.id)
        assignment = self.assign(self.employee, "LT-0001")
        self.assertEqual(assignment.employee_id, self.employee.id)

    def test_active_assignment_blocks_deactivation_until_return(self):
        assignment = self.assign(self.employee, "LT-0001")
        with self.assertRaisesRegex(ValidationError, "still holds 1"):
            self.employee_service.deactivate_employee(self.employee.id)
        self.assertEqual(
            self.assignment_repository.get(assignment.id).returned_at, None
        )

        returned = self.assignment_service.return_equipment(
            assignment.id,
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
        history = self.assignment_service.get_employee_history(
            self.employee.id
        )
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0].assignment.id, assignment.id)
        self.assertEqual(
            history[0].assignment.returned_at, "2025-01-20 10:00:00"
        )
        self.assertEqual(history[0].assignment.notes, "Issued for project work")

    def test_department_transfer_does_not_rewrite_assignment_history(self):
        assignment = self.assign(self.employee, "LT-0001")
        self.assignment_service.return_equipment(
            assignment.id,
            {
                "returned_at": "2025-01-20 10:00:00",
                "condition_at_return": "GOOD",
            },
        )
        self.employee_service.update_employee(
            self.employee.id, {"department_id": self.other_department.id}
        )
        history = self.assignment_service.get_employee_history(
            self.employee.id
        )
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0].assignment.id, assignment.id)
        self.assertEqual(history[0].assignment.employee_id, self.employee.id)
        self.assertEqual(history[0].employee_code, "EMP-0001")
        self.assertEqual(history[0].assignment.returned_at, "2025-01-20 10:00:00")


class MaintenanceEligibilityIntegrationTests(EmployeeDepartmentIntegrationTestCase):
    def test_inactive_employee_cannot_become_technician(self):
        self.employee_service.deactivate_employee(self.employee.id)
        equipment_item = self.make_equipment(asset_code="LT-0001")
        request = self.create_request(equipment_item, self.other_employee)
        with self.assertRaisesRegex(ValidationError, "inactive"):
            self.assign_technician(
                request.id, self.employee, "2025-01-10 10:00:00"
            )
        stored = self.maintenance_repository.get(request.id)
        self.assertIsNone(stored.assigned_technician_id)
        self.assertEqual(
            [event.event_type for event in self.maintenance_service.get_maintenance_events(request.id)],
            ["CREATED"],
        )

    def test_inactive_employee_cannot_be_reassigned_as_technician(self):
        equipment_item = self.make_equipment(asset_code="LT-0001")
        request = self.create_request(equipment_item, self.other_employee)
        self.assign_technician(
            request.id, self.other_employee, "2025-01-10 10:00:00"
        )
        self.employee_service.deactivate_employee(self.employee.id)

        with self.assertRaisesRegex(ValidationError, "inactive"):
            self.maintenance_service.reassign_technician(
                request.id,
                {
                    "technician_id": self.employee.id,
                    "assigned_at": "2025-01-10 10:30:00",
                },
            )
        stored = self.maintenance_repository.get(request.id)
        self.assertEqual(
            stored.assigned_technician_id, self.other_employee.id
        )
        self.assertEqual(
            [event.event_type for event in self.maintenance_service.get_maintenance_events(request.id)],
            ["CREATED", "TECHNICIAN_ASSIGNED"],
        )

    def test_reactivated_employee_can_be_assigned_as_technician(self):
        equipment_item = self.make_equipment(asset_code="LT-0001")
        request = self.create_request(equipment_item, self.other_employee)
        self.employee_service.deactivate_employee(self.employee.id)
        self.employee_service.reactivate_employee(self.employee.id)
        assigned = self.assign_technician(
            request.id, self.employee, "2025-01-10 10:00:00"
        )
        self.assertEqual(assigned.assigned_technician_id, self.employee.id)

    def test_active_technician_role_blocks_deactivation_until_closed(self):
        equipment_item = self.make_equipment(asset_code="LT-0001")
        request = self.create_request(equipment_item, self.other_employee)
        self.assign_technician(
            request.id, self.employee, "2025-01-10 10:00:00"
        )
        with self.assertRaisesRegex(ValidationError, "technician"):
            self.employee_service.deactivate_employee(self.employee.id)
        self.assertEqual(
            self.maintenance_repository.get(request.id).assigned_technician_id,
            self.employee.id,
        )

        self.complete_request(request.id)
        deactivated = self.employee_service.deactivate_employee(
            self.employee.id
        )
        self.assertEqual(deactivated.status, "INACTIVE")

        details = self.maintenance_service.get_maintenance_details(request.id)
        self.assertEqual(details.technician_code, "EMP-0001")
        self.assertEqual(details.technician_name, "Jane Doe")
        events = self.maintenance_service.get_maintenance_events(request.id)
        self.assertEqual(len(events), 4)
        self.assertEqual(events[1].technician_id, self.employee.id)
        self.assertEqual(events[2].technician_id, self.employee.id)
        self.assertEqual(events[3].technician_id, self.employee.id)

        # Historical technician lookups still work for an INACTIVE employee.
        technician_history = (
            self.maintenance_service.get_technician_maintenance_history(
                self.employee.id
            )
        )
        self.assertEqual(
            [item.request.id for item in technician_history], [request.id]
        )
        self.assertEqual(technician_history[0].request.status, "COMPLETED")

    def test_department_transfer_does_not_rewrite_maintenance_history(self):
        as_technician_equipment = self.make_equipment(asset_code="LT-0001")
        technician_request = self.create_request(
            as_technician_equipment, self.other_employee
        )
        self.assign_technician(
            technician_request.id, self.employee, "2025-01-10 10:00:00"
        )

        as_requester_equipment = self.make_equipment(asset_code="LT-0002")
        requester_request = self.create_request(
            as_requester_equipment, self.employee
        )

        self.employee_service.update_employee(
            self.employee.id, {"department_id": self.other_department.id}
        )

        stored_technician_request = self.maintenance_repository.get(
            technician_request.id
        )
        self.assertEqual(
            stored_technician_request.assigned_technician_id,
            self.employee.id,
        )
        stored_requester_request = self.maintenance_repository.get(
            requester_request.id
        )
        self.assertEqual(
            stored_requester_request.requested_by_employee_id,
            self.employee.id,
        )
        technician_details = self.maintenance_service.get_maintenance_details(
            technician_request.id
        )
        self.assertEqual(technician_details.technician_name, "Jane Doe")
        requester_details = self.maintenance_service.get_maintenance_details(
            requester_request.id
        )
        self.assertEqual(requester_details.requester_name, "Jane Doe")
        with self.database.connect() as connection:
            event_count = connection.execute(
                select(func.count())
                .select_from(maintenance_events)
                .where(
                    maintenance_events.c.maintenance_request_id
                    == technician_request.id
                )
            ).scalar_one()
        self.assertEqual(event_count, 2)


class DepartmentLifecycleIntegrationTests(EmployeeDepartmentIntegrationTestCase):
    def test_inactive_department_cannot_receive_new_or_transferred_employee(self):
        temporary = self.department_service.create_department(
            {"name": "Archive"}
        )
        self.employee_service.create_employee(
            {
                "employee_code": "EMP-0003",
                "full_name": "Inactive Member",
                "department_id": temporary.id,
                "status": EmployeeStatus.INACTIVE.value,
            }
        )
        self.department_service.deactivate_department(temporary.id)

        with self.assertRaisesRegex(ValidationError, "INACTIVE"):
            self.employee_service.create_employee(
                {
                    "employee_code": "EMP-0004",
                    "full_name": "New Member",
                    "department_id": temporary.id,
                }
            )
        with self.assertRaisesRegex(ValidationError, "INACTIVE"):
            self.employee_service.update_employee(
                self.employee.id, {"department_id": temporary.id}
            )
        self.assertEqual(
            self.employee_service.get_employee(self.employee.id).department_id,
            self.department.id,
        )
        self.assertEqual(
            [
                item.employee_code
                for item in self.department_service.list_employees(temporary.id)
            ],
            ["EMP-0003"],
        )

    def test_reactivation_requires_active_department(self):
        self.employee_service.deactivate_employee(self.employee.id)
        self.department_service.deactivate_department(self.department.id)
        with self.assertRaisesRegex(ValidationError, "INACTIVE"):
            self.employee_service.reactivate_employee(self.employee.id)
        self.assertEqual(
            self.employee_service.get_employee(self.employee.id).status,
            "INACTIVE",
        )

    def test_department_and_employee_deletion_protect_history_and_members(self):
        temporary = self.department_service.create_department(
            {"name": "Temporary"}
        )
        saved = self.employee_service.create_employee(
            {
                "employee_code": "EMP-0003",
                "full_name": "Temporary Member",
                "department_id": temporary.id,
            }
        )
        self.employee_service.deactivate_employee(saved.id)
        self.department_service.deactivate_department(temporary.id)

        with self.assertRaisesRegex(ValidationError, "cannot be deleted"):
            self.department_service.delete_department(temporary.id)

        self.assertTrue(self.employee_service.delete_employee(saved.id))
        self.assertTrue(
            self.department_service.delete_department(temporary.id)
        )
        with self.assertRaises(NotFoundError):
            self.department_service.get_department(temporary.id)

    def test_inactive_employee_may_still_request_maintenance(self):
        # Phase 04 limits inactive employees from new assignments and the
        # technician role; being the requesting employee does not assign
        # them work or equipment, so the request itself remains allowed.
        self.employee_service.deactivate_employee(self.employee.id)
        equipment_item = self.make_equipment(asset_code="LT-0001")
        request = self.create_request(equipment_item, self.employee)
        self.assertEqual(request.requested_by_employee_id, self.employee.id)
        self.assertEqual(request.status, "OPEN")
        self.assertEqual(
            self.equipment_repository.get(equipment_item.id).status,
            "IN_REPAIR",
        )


if __name__ == "__main__":
    unittest.main()
