"""Phase 02 + Phase 03 integration tests on the SQLite dev database.

These tests prove the cross-module rules agreed for maintenance:

- equipment under maintenance cannot be assigned;
- assigned equipment cannot enter maintenance;
- assignment history stays intact across maintenance;
- maintenance history and a second maintenance cycle work only after
  the first request is terminal and the equipment is free;
- manual equipment edits cannot forge the workflow-managed IN_REPAIR
  state.
"""

import unittest
from dataclasses import replace

from app.core.exceptions import ValidationError
from app.repositories.assignment_repository import AssignmentRepository
from app.repositories.employee_repository import EmployeeRepository
from app.repositories.equipment_repository import EquipmentRepository
from app.repositories.maintenance_repository import MaintenanceRepository
from app.services.assignment_service import AssignmentService
from app.services.equipment_service import EquipmentService
from app.services.maintenance_service import MaintenanceService
from tests.support import DatabaseTestCase


class MaintenancePhaseTwoIntegrationTests(DatabaseTestCase):
    """Cross-module workflows sharing equipment records."""

    def setUp(self):
        super().setUp()
        self.department = self.make_department()
        self.requester = self.make_employee(
            department_id=self.department.id,
            employee_code="EMP-0001",
            full_name="Requester One",
        )
        self.technician = self.make_employee(
            department_id=self.department.id,
            employee_code="EMP-0002",
            full_name="Technician One",
        )
        self.equipment = self.make_equipment(asset_code="LT-0001")

        self.assignment_repository = AssignmentRepository(self.database)
        self.equipment_repository = EquipmentRepository(self.database)
        self.employee_repository = EmployeeRepository(self.database)
        self.maintenance_repository = MaintenanceRepository(self.database)

        self.equipment_service = EquipmentService(self.equipment_repository)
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

    def request_data(self, equipment_id=None, reported_at="2025-02-01 09:00:00"):
        return {
            "equipment_id": equipment_id or self.equipment.id,
            "description": "Laptop does not power on",
            "category": "CORRECTIVE",
            "priority": "HIGH",
            "requested_by_employee_id": self.requester.id,
            "reported_at": reported_at,
            "notes": "Initial report",
        }

    def assignment_data(self, equipment_id=None):
        return {
            "equipment_id": equipment_id or self.equipment.id,
            "employee_id": self.requester.id,
            "assigned_at": "2025-01-10 09:00:00",
            "condition_at_delivery": "GOOD",
            "notes": "Issued for project work",
        }

    def return_data(self):
        return {
            "returned_at": "2025-01-20 10:00:00",
            "condition_at_return": "GOOD",
            "return_notes": "Returned before repair",
        }

    def complete_maintenance(self, request_id, reported_at="2025-02-01 09:00:00"):
        self.maintenance_service.assign_technician(
            request_id,
            {
                "technician_id": self.technician.id,
                "assigned_at": reported_at,
            },
        )
        self.maintenance_service.start_maintenance(
            request_id, {"started_at": reported_at}
        )
        self.maintenance_service.record_work(
            request_id,
            {
                "diagnosis": "Faulty power board",
                "work_performed": "Replaced power board",
                "repair_cost": 75.0,
            },
        )
        return self.maintenance_service.complete_maintenance(
            request_id,
            {
                "completed_at": "2025-02-02 12:00:00",
                "repair_result": "Powers on normally",
            },
        )

    def test_equipment_under_maintenance_cannot_be_assigned(self):
        request = self.maintenance_service.create_maintenance_request(
            self.request_data()
        )
        self.assertEqual(
            self.equipment_repository.get(self.equipment.id).status,
            "IN_REPAIR",
        )

        with self.assertRaisesRegex(ValidationError, "maintenance"):
            self.assignment_service.assign_equipment(self.assignment_data())
        self.assertEqual(self.assignment_repository.list_active(), [])
        self.assertEqual(
            self.assignment_repository.list_by_equipment(self.equipment.id),
            [],
        )
        self.assertEqual(
            self.equipment_repository.get(self.equipment.id).status,
            "IN_REPAIR",
        )

        completed = self.complete_maintenance(request.id)
        self.assertEqual(completed.status, "COMPLETED")
        self.assertEqual(
            self.equipment_repository.get(self.equipment.id).status,
            "IN_STOCK",
        )

        # Once maintenance is terminal the equipment can be assigned.
        assignment = self.assignment_service.assign_equipment(
            {
                **self.assignment_data(),
                "assigned_at": "2025-02-03 09:00:00",
            }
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
        self.assertEqual(
            self.equipment_repository.get(self.equipment.id).status,
            "IN_STOCK",
        )
        self.assertEqual(
            len(self.assignment_service.get_equipment_history(self.equipment.id)),
            1,
        )

    def test_assigned_equipment_cannot_enter_maintenance_and_history_survives(self):
        assignment = self.assignment_service.assign_equipment(
            self.assignment_data()
        )
        self.assertEqual(
            self.equipment_repository.get(self.equipment.id).status,
            "ASSIGNED",
        )

        with self.assertRaisesRegex(ValidationError, "assigned"):
            self.maintenance_service.create_maintenance_request(
                self.request_data(reported_at="2025-01-11 09:00:00")
            )
        self.assertEqual(self.maintenance_repository.list_details(), [])
        self.assertEqual(
            self.equipment_repository.get(self.equipment.id).status,
            "ASSIGNED",
        )

        # Even if the equipment status were corrupted to IN_STOCK, the open
        # assignment record still blocks maintenance.
        stored = self.equipment_repository.get(self.equipment.id)
        self.equipment_repository.update(replace(stored, status="IN_STOCK"))
        with self.assertRaisesRegex(ValidationError, "actively assigned"):
            self.maintenance_service.create_maintenance_request(
                self.request_data(reported_at="2025-01-11 09:00:00")
            )
        self.assertEqual(self.maintenance_repository.list_details(), [])
        self.equipment_repository.update(stored)

        returned = self.assignment_service.return_equipment(
            assignment.id, self.return_data()
        )
        self.assertEqual(returned.returned_at, "2025-01-20 10:00:00")
        self.assertEqual(
            self.equipment_repository.get(self.equipment.id).status,
            "IN_STOCK",
        )

        request = self.maintenance_service.create_maintenance_request(
            self.request_data(reported_at="2025-01-21 09:00:00")
        )
        self.assertEqual(
            self.equipment_repository.get(self.equipment.id).status,
            "IN_REPAIR",
        )
        history = self.assignment_service.get_equipment_history(self.equipment.id)
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0].assignment.id, assignment.id)
        self.assertEqual(history[0].assignment.returned_at, "2025-01-20 10:00:00")
        self.assertEqual(history[0].assignment.notes, "Issued for project work")
        self.assertEqual(history[0].employee_code, self.requester.employee_code)

        # After maintenance completes, another assignment can be issued and
        # both histories (assignment + maintenance) stay available.
        completed = self.complete_maintenance(
            request.id, reported_at="2025-01-21 09:00:00"
        )
        self.assertEqual(completed.status, "COMPLETED")
        self.assertEqual(
            self.equipment_repository.get(self.equipment.id).status,
            "IN_STOCK",
        )
        second_assignment = self.assignment_service.assign_equipment(
            {**self.assignment_data(), "assigned_at": "2025-02-03 09:00:00"}
        )
        self.assertEqual(
            self.assignment_service.get_active_assignment_for_equipment(
                self.equipment.id
            ).id,
            second_assignment.id,
        )
        self.assertEqual(
            len(self.assignment_service.get_equipment_history(self.equipment.id)),
            2,
        )
        self.assertEqual(
            [item.request.id for item in self.maintenance_service.get_equipment_maintenance_history(self.equipment.id)],
            [request.id],
        )
        self.assertEqual(
            [item.request.status for item in self.maintenance_service.get_equipment_maintenance_history(self.equipment.id)],
            ["COMPLETED"],
        )

    def test_manual_equipment_workflow_cannot_forge_or_break_in_repair(self):
        request = self.maintenance_service.create_maintenance_request(
            self.request_data()
        )

        with self.assertRaisesRegex(ValidationError, "under maintenance"):
            self.equipment_service.deactivate_equipment(self.equipment.id)
        for target_status in ("IN_STOCK", "ASSIGNED", "RETIRED"):
            with self.assertRaisesRegex(ValidationError, "maintenance workflow"):
                self.equipment_service.update_equipment(
                    self.equipment.id, {"status": target_status}
                )
        self.assertEqual(
            self.equipment_repository.get(self.equipment.id).status,
            "IN_REPAIR",
        )

        # Non-status metadata changes remain possible while under maintenance.
        updated = self.equipment_service.update_equipment(
            self.equipment.id, {"location": "Repair bench"}
        )
        self.assertEqual(updated.location, "Repair bench")
        self.assertEqual(updated.status, "IN_REPAIR")

        # New equipment cannot start in either workflow-managed state.
        for forged_status in ("ASSIGNED", "IN_REPAIR"):
            payload = {
                "asset_code": f"LT-{forged_status}",
                "name": "Forged Workflow Laptop",
                "category": "LAPTOP",
                "purchase_date": "2024-01-15",
                "status": forged_status,
            }
            with self.assertRaises(ValidationError):
                self.equipment_service.create_equipment(payload)
        self.assertEqual(
            [item.asset_code for item in self.equipment_service.list_equipment()],
            ["LT-0001"],
        )

        self.complete_maintenance(request.id)
        retired = self.equipment_service.deactivate_equipment(self.equipment.id)
        self.assertEqual(retired.status, "RETIRED")
        self.assertEqual(
            len(self.maintenance_service.get_maintenance_events(request.id)), 5
        )
        with self.assertRaisesRegex(ValidationError, "retired"):
            self.maintenance_service.create_maintenance_request(
                self.request_data(reported_at="2025-02-05 09:00:00")
            )


if __name__ == "__main__":
    unittest.main()
