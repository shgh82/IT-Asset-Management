"""Tests for AssignmentService: business rules and transaction safety."""

import unittest
from datetime import date
from unittest.mock import patch

from sqlalchemy import delete
from sqlalchemy.exc import IntegrityError

from app.core.database import employees, equipment
from app.core.exceptions import (
    DatabaseError,
    DuplicateActiveAssignmentError,
    NotFoundError,
    ValidationError,
)
from app.models.equipment import EquipmentStatus
from app.repositories.assignment_repository import AssignmentRepository
from app.repositories.employee_repository import EmployeeRepository
from app.repositories.equipment_repository import EquipmentRepository
from app.services.assignment_service import AssignmentService
from app.services.equipment_service import EquipmentService
from tests.support import DatabaseTestCase


class AssignmentServiceTestCase(DatabaseTestCase):
    """Shared setup: employees, equipment and all services."""

    def setUp(self):
        super().setUp()
        department = self.make_department()
        self.employee = self.make_employee(department_id=department.id)
        self.other_employee = self.make_employee(
            department_id=department.id,
            employee_code="EMP-0002",
            full_name="John Smith",
        )
        self.equipment = self.make_equipment()

        self.assignment_repository = AssignmentRepository(self.database)
        self.equipment_repository = EquipmentRepository(self.database)
        self.employee_repository = EmployeeRepository(self.database)

        self.service = AssignmentService(
            self.database,
            self.assignment_repository,
            self.equipment_repository,
            self.employee_repository,
        )
        self.equipment_service = EquipmentService(self.equipment_repository)

    def assignment_data(self, **overrides) -> dict:
        """A valid assignment request that tests can tweak."""
        data = {
            "equipment_id": self.equipment.id,
            "employee_id": self.employee.id,
            "assigned_at": "2025-01-10 09:00:00",
            "condition_at_delivery": "GOOD",
            "notes": "Test assignment",
        }
        data.update(overrides)
        return data

    def assign(self, **overrides):
        return self.service.assign_equipment(self.assignment_data(**overrides))

    def return_data(self, **overrides) -> dict:
        data = {
            "returned_at": "2025-02-01 10:00:00",
            "condition_at_return": "GOOD",
            "return_notes": "Returned in good condition",
        }
        data.update(overrides)
        return data


class AssignEquipmentTests(AssignmentServiceTestCase):
    """Tests for assign_equipment()."""

    def test_assign_success_updates_equipment_and_history(self):
        assignment = self.assign()
        self.assertIsNotNone(assignment.id)
        self.assertEqual(assignment.equipment_id, self.equipment.id)
        self.assertEqual(assignment.employee_id, self.employee.id)
        self.assertEqual(assignment.assigned_at, "2025-01-10 09:00:00")
        self.assertEqual(assignment.condition_at_delivery, "GOOD")

        stored_equipment = self.equipment_repository.get(self.equipment.id)
        self.assertEqual(
            stored_equipment.status, EquipmentStatus.ASSIGNED.value
        )

        active = self.service.list_active_assignments()
        self.assertEqual(len(active), 1)
        self.assertEqual(active[0].assignment.id, assignment.id)
        self.assertEqual(active[0].asset_code, "LT-0001")
        self.assertEqual(active[0].employee_code, "EMP-0001")

        history = self.service.get_equipment_history(self.equipment.id)
        self.assertEqual([item.assignment.id for item in history], [assignment.id])

    def test_assign_accepts_string_ids_and_future_expected_date(self):
        assignment = self.assign(
            equipment_id=str(self.equipment.id),
            employee_id=str(self.employee.id),
            expected_return_date="2030-12-31",
        )
        self.assertEqual(assignment.equipment_id, self.equipment.id)
        self.assertEqual(assignment.employee_id, self.employee.id)
        self.assertEqual(assignment.expected_return_date, "2030-12-31")

    def test_duplicate_active_assignment_is_rejected(self):
        first = self.assign()
        with self.assertRaises(ValidationError):
            self.assign(employee_id=self.other_employee.id)

        self.assertEqual(
            len(self.assignment_repository.list_all_details()), 1
        )
        self.assertEqual(
            self.equipment_repository.get(self.equipment.id).status,
            EquipmentStatus.ASSIGNED.value,
        )
        self.assertEqual(first.returned_at, None)

    def test_non_dict_assignment_payload_is_a_validation_error(self):
        for payload in (None, "not a dict", ["equipment_id", 1]):
            with self.assertRaises(ValidationError):
                self.service.assign_equipment(payload)
        self.assertEqual(
            self.assignment_repository.list_all_details(), []
        )

    def test_duplicate_index_error_becomes_a_validation_error(self):
        with patch.object(
            self.assignment_repository,
            "add",
            side_effect=DuplicateActiveAssignmentError("simulated duplicate"),
        ):
            with self.assertRaisesRegex(ValidationError, "already assigned"):
                self.assign()

    def test_unrelated_database_error_is_not_misreported_as_duplicate(self):
        with patch.object(
            self.assignment_repository,
            "add",
            side_effect=DatabaseError("simulated foreign-key failure"),
        ):
            with self.assertRaises(DatabaseError) as context:
                self.assign()
        self.assertIn("foreign-key", str(context.exception))
        self.assertNotIn("already assigned", str(context.exception))

    def test_second_service_instance_cannot_double_assign(self):
        self.assign()
        second_service = AssignmentService(
            self.database,
            AssignmentRepository(self.database),
            EquipmentRepository(self.database),
            EmployeeRepository(self.database),
        )
        with self.assertRaises(ValidationError):
            second_service.assign_equipment(self.assignment_data())

    def test_in_repair_equipment_cannot_be_assigned(self):
        self.equipment_repository.update(
            self._with_status(EquipmentStatus.IN_REPAIR.value)
        )
        with self.assertRaises(ValidationError):
            self.assign()
        self.assertEqual(
            self.assignment_repository.list_all_details(), []
        )
        self.assertEqual(
            self.equipment_repository.get(self.equipment.id).status,
            EquipmentStatus.IN_REPAIR.value,
        )

    def test_retired_equipment_cannot_be_assigned(self):
        self.equipment_repository.update(
            self._with_status(EquipmentStatus.RETIRED.value)
        )
        with self.assertRaises(ValidationError):
            self.assign()
        self.assertEqual(
            self.assignment_repository.list_all_details(), []
        )

    def test_manually_assigned_equipment_cannot_be_assigned(self):
        self.equipment_repository.update(
            self._with_status(EquipmentStatus.ASSIGNED.value)
        )
        with self.assertRaises(ValidationError):
            self.assign()
        self.assertEqual(
            self.assignment_repository.list_all_details(), []
        )

    def test_unknown_employee_is_rejected(self):
        with self.assertRaises(NotFoundError):
            self.assign(employee_id=999)
        self.assertEqual(
            self.assignment_repository.list_all_details(), []
        )
        self.assertEqual(
            self.equipment_repository.get(self.equipment.id).status,
            EquipmentStatus.IN_STOCK.value,
        )

    def test_unknown_equipment_is_rejected(self):
        with self.assertRaises(NotFoundError):
            self.assign(equipment_id=999)
        self.assertEqual(
            self.assignment_repository.list_all_details(), []
        )

    def test_invalid_condition_does_not_change_state(self):
        with self.assertRaises(ValidationError):
            self.assign(condition_at_delivery="BROKEN")
        self.assertEqual(
            self.assignment_repository.list_all_details(), []
        )
        self.assertEqual(
            self.equipment_repository.get(self.equipment.id).status,
            EquipmentStatus.IN_STOCK.value,
        )

    def test_invalid_dates_do_not_change_state(self):
        with self.assertRaises(ValidationError):
            self.assign(assigned_at="15/01/2025")
        with self.assertRaises(ValidationError):
            self.assign(
                assigned_at="2025-02-01",
                expected_return_date="2025-01-01",
            )
        self.assertEqual(
            self.assignment_repository.list_all_details(), []
        )

    def test_transaction_rollback_when_equipment_update_fails(self):
        """If the second write fails, the assignment insert is undone."""
        with patch.object(
            self.equipment_repository,
            "update",
            side_effect=RuntimeError("simulated equipment update failure"),
        ):
            with self.assertRaises(RuntimeError):
                self.assign()

        self.assertEqual(
            self.assignment_repository.list_all_details(), []
        )
        self.assertEqual(
            self.equipment_repository.get(self.equipment.id).status,
            EquipmentStatus.IN_STOCK.value,
        )

    def _with_status(self, status: str):
        from dataclasses import replace

        return replace(
            self.equipment_repository.get(self.equipment.id), status=status
        )


class ReturnEquipmentTests(AssignmentServiceTestCase):
    """Tests for return_equipment()."""

    def test_return_success_records_condition_and_frees_equipment(self):
        assignment = self.assign()
        returned = self.service.return_equipment(
            assignment.id, self.return_data(condition_at_return="FAIR")
        )

        self.assertEqual(returned.returned_at, "2025-02-01 10:00:00")
        self.assertEqual(returned.condition_at_return, "FAIR")
        self.assertEqual(returned.return_notes, "Returned in good condition")
        self.assertEqual(returned.assigned_at, assignment.assigned_at)
        self.assertEqual(returned.condition_at_delivery, "GOOD")

        stored_equipment = self.equipment_repository.get(self.equipment.id)
        self.assertEqual(
            stored_equipment.status, EquipmentStatus.IN_STOCK.value
        )
        self.assertEqual(self.service.list_active_assignments(), [])

        history = self.service.get_equipment_history(self.equipment.id)
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0].assignment.returned_at, returned.returned_at)
        self.assertEqual(history[0].status, "RETURNED")

    def test_return_without_date_uses_current_time(self):
        assignment = self.assign()
        returned = self.service.return_equipment(
            assignment.id, {"condition_at_return": "GOOD"}
        )
        self.assertIsNotNone(returned.returned_at)

    def test_return_twice_is_rejected(self):
        assignment = self.assign()
        self.service.return_equipment(assignment.id, self.return_data())
        with self.assertRaises(ValidationError):
            self.service.return_equipment(assignment.id, self.return_data())

        history = self.service.get_equipment_history(self.equipment.id)
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0].status, "RETURNED")

    def test_return_unknown_assignment_is_rejected(self):
        with self.assertRaises(NotFoundError):
            self.service.return_equipment(999, self.return_data())

    def test_return_invalid_condition_keeps_assignment_active(self):
        assignment = self.assign()
        with self.assertRaises(ValidationError):
            self.service.return_equipment(
                assignment.id, self.return_data(condition_at_return="BROKEN")
            )

        stored = self.assignment_repository.get(assignment.id)
        self.assertIsNone(stored.returned_at)
        self.assertEqual(
            self.equipment_repository.get(self.equipment.id).status,
            EquipmentStatus.ASSIGNED.value,
        )

    def test_return_before_assignment_is_rejected(self):
        assignment = self.assign()
        with self.assertRaises(ValidationError):
            self.service.return_equipment(
                assignment.id,
                self.return_data(returned_at="2025-01-01 10:00:00"),
            )
        self.assertIsNone(
            self.assignment_repository.get(assignment.id).returned_at
        )

    def test_same_day_return_before_assignment_time_is_rejected(self):
        assignment = self.assign(assigned_at="2025-01-10 09:00:00")
        with self.assertRaises(ValidationError):
            self.service.return_equipment(
                assignment.id,
                self.return_data(returned_at="2025-01-10 08:00:00"),
            )

        stored = self.assignment_repository.get(assignment.id)
        self.assertIsNone(stored.returned_at)
        self.assertEqual(
            self.equipment_repository.get(self.equipment.id).status,
            EquipmentStatus.ASSIGNED.value,
        )

    def test_return_at_exact_assignment_time_is_allowed(self):
        assignment = self.assign(assigned_at="2025-01-10 09:00:00")
        returned = self.service.return_equipment(
            assignment.id,
            self.return_data(returned_at="2025-01-10 09:00:00"),
        )
        self.assertEqual(returned.returned_at, "2025-01-10 09:00:00")

    def test_non_dict_return_payload_is_a_validation_error(self):
        assignment = self.assign()
        with self.assertRaises(ValidationError):
            self.service.return_equipment(assignment.id, "not a dict")
        self.assertIsNone(
            self.assignment_repository.get(assignment.id).returned_at
        )

    def test_return_requires_equipment_to_be_assigned(self):
        """A manually inconsistent equipment state is not silently fixed."""
        assignment = self.assign()
        self.equipment_repository.update(
            self._with_status(EquipmentStatus.IN_REPAIR.value)
        )
        with self.assertRaises(ValidationError):
            self.service.return_equipment(assignment.id, self.return_data())
        self.assertIsNone(
            self.assignment_repository.get(assignment.id).returned_at
        )

    def _with_status(self, status: str):
        from dataclasses import replace

        return replace(
            self.equipment_repository.get(self.equipment.id), status=status
        )


class HistoryAndOverdueTests(AssignmentServiceTestCase):
    """Tests for history, employee views and overdue detection."""

    def test_reassignment_after_return_keeps_history(self):
        first = self.assign()
        self.service.return_equipment(first.id, self.return_data())

        second = self.assign(
            employee_id=self.other_employee.id,
            assigned_at="2025-03-01 09:00:00",
        )
        history = self.service.get_equipment_history(self.equipment.id)
        self.assertEqual(
            [item.assignment.id for item in history],
            [second.id, first.id],
        )
        self.assertEqual(history[0].status, "ACTIVE")
        self.assertEqual(history[1].status, "RETURNED")
        self.assertEqual(
            self.equipment_repository.get(self.equipment.id).status,
            EquipmentStatus.ASSIGNED.value,
        )

    def test_employee_current_and_previous_equipment(self):
        assignment = self.assign()
        active = self.service.list_employee_active_assignments(
            self.employee.id
        )
        self.assertEqual([item.assignment.id for item in active], [assignment.id])
        self.assertEqual(
            self.service.list_employee_active_assignments(
                self.other_employee.id
            ),
            [],
        )

        self.service.return_equipment(assignment.id, self.return_data())
        self.assertEqual(
            self.service.list_employee_active_assignments(
                self.employee.id
            ),
            [],
        )
        history = self.service.get_employee_history(self.employee.id)
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0].status, "RETURNED")
        self.assertEqual(
            self.service.get_employee_history(self.other_employee.id), []
        )

    def test_unknown_history_owner_is_rejected(self):
        with self.assertRaises(NotFoundError):
            self.service.get_equipment_history(999)
        with self.assertRaises(NotFoundError):
            self.service.get_employee_history(999)

    def test_overdue_assignment_is_found_and_calculated(self):
        assignment = self.assign(
            assigned_at="2020-01-01 09:00:00",
            expected_return_date="2020-01-05",
        )
        overdue = self.service.list_overdue_assignments(date(2020, 1, 10))
        self.assertEqual([item.assignment.id for item in overdue], [assignment.id])
        self.assertEqual(
            assignment.get_status(date(2020, 1, 10)), "OVERDUE"
        )
        self.assertEqual(assignment.get_status(date(2020, 1, 5)), "ACTIVE")

        # A future date is not overdue yet.
        self.assertEqual(
            self.service.list_overdue_assignments(date(2020, 1, 4)), []
        )

    def test_returned_assignment_is_not_in_overdue_list(self):
        assignment = self.assign(
            assigned_at="2020-01-01 09:00:00",
            expected_return_date="2020-01-05",
        )
        self.service.return_equipment(
            assignment.id,
            self.return_data(returned_at="2020-01-06 10:00:00"),
        )
        self.assertEqual(
            self.service.list_overdue_assignments(date(2020, 2, 1)), []
        )

    def test_active_list_contains_active_and_overdue(self):
        self.assign(
            assigned_at="2020-01-01 09:00:00",
            expected_return_date="2020-01-05",
        )
        active = self.service.list_active_assignments()
        self.assertEqual(len(active), 1)
        self.assertEqual(active[0].status, "OVERDUE")

    def test_get_active_assignment_for_equipment(self):
        saved = self.assign()
        self.assertEqual(
            self.service.get_active_assignment_for_equipment(
                self.equipment.id
            ).id,
            saved.id,
        )
        self.service.return_equipment(saved.id, self.return_data())
        self.assertIsNone(
            self.service.get_active_assignment_for_equipment(
                self.equipment.id
            )
        )


class IntegrationWithEquipmentServiceTests(AssignmentServiceTestCase):
    """The assignment workflow and equipment rules must agree."""

    def test_assigned_equipment_cannot_be_retired(self):
        self.assign()
        with self.assertRaises(ValidationError):
            self.equipment_service.deactivate_equipment(self.equipment.id)

    def test_assigned_equipment_status_cannot_be_changed_manually(self):
        self.assign()
        with self.assertRaises(ValidationError):
            self.equipment_service.update_equipment(
                self.equipment.id,
                {"status": EquipmentStatus.IN_STOCK.value},
            )

    def test_equipment_can_be_retired_after_return(self):
        assignment = self.assign()
        self.service.return_equipment(assignment.id, self.return_data())
        retired = self.equipment_service.deactivate_equipment(
            self.equipment.id
        )
        self.assertEqual(retired.status, EquipmentStatus.RETIRED.value)

    def test_assignment_history_blocks_deleting_employee_and_equipment(self):
        self.assign()
        with self.assertRaises(IntegrityError):
            with self.database.transaction() as connection:
                connection.execute(
                    delete(employees).where(
                        employees.c.id == self.employee.id
                    )
                )
        with self.assertRaises(IntegrityError):
            with self.database.transaction() as connection:
                connection.execute(
                    delete(equipment).where(
                        equipment.c.id == self.equipment.id
                    )
                )


if __name__ == "__main__":
    unittest.main()
