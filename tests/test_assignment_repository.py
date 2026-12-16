"""Tests for AssignmentRepository: storage, history and joins."""

import unittest
from datetime import datetime

from app.core.exceptions import (
    DatabaseError,
    DuplicateActiveAssignmentError,
    NotFoundError,
)
from app.models.assignment import Assignment
from app.repositories.assignment_repository import AssignmentRepository
from tests.support import DatabaseTestCase


class AssignmentRepositoryTestCase(DatabaseTestCase):
    """Shared setup: master data and a repository on a fresh database."""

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
        self.repository = AssignmentRepository(self.database)

    def new_assignment(self, **overrides) -> Assignment:
        """A valid assignment object that tests can tweak."""
        values = {
            "equipment_id": self.equipment.id,
            "employee_id": self.employee.id,
            "assigned_at": "2025-01-10 09:00:00",
            "condition_at_delivery": "GOOD",
            "expected_return_date": "2025-02-10",
            "notes": "Delivered in person",
        }
        values.update(overrides)
        return Assignment(**values)

    def test_add_and_get_roundtrip(self):
        saved = self.repository.add(self.new_assignment())
        self.assertIsNotNone(saved.id)
        loaded = self.repository.get(saved.id)
        self.assertEqual(loaded, saved)
        self.assertEqual(loaded.condition_at_delivery, "GOOD")
        self.assertEqual(loaded.expected_return_date, "2025-02-10")
        self.assertIsNone(loaded.returned_at)

    def test_get_unknown_id_returns_none(self):
        self.assertIsNone(self.repository.get(999))

    def test_get_active_for_equipment(self):
        saved = self.repository.add(self.new_assignment())
        active = self.repository.get_active_for_equipment(self.equipment.id)
        self.assertEqual(active, saved)
        self.assertIsNone(
            self.repository.get_active_for_equipment(999)
        )

    def test_duplicate_active_assignment_is_rejected_by_database(self):
        self.repository.add(self.new_assignment())
        with self.assertRaises(DuplicateActiveAssignmentError):
            self.repository.add(
                self.new_assignment(employee_id=self.other_employee.id)
            )
        self.assertEqual(len(self.repository.list_all_details()), 1)

    def test_returned_assignment_leaves_active_index_free(self):
        first = self.repository.add(self.new_assignment())
        first.returned_at = "2025-01-20 10:00:00"
        first.condition_at_return = "GOOD"
        self.repository.update_return(first)

        second = self.repository.add(
            self.new_assignment(
                employee_id=self.other_employee.id,
                assigned_at="2025-02-01 09:00:00",
                expected_return_date=None,
            )
        )
        active = self.repository.get_active_for_equipment(self.equipment.id)
        self.assertEqual(active.id, second.id)
        self.assertEqual(
            [item.assignment.id for item in self.repository.list_by_equipment(
                self.equipment.id
            )],
            [second.id, first.id],
        )

    def test_update_return_preserves_assignment_facts(self):
        saved = self.repository.add(self.new_assignment())
        saved.returned_at = "2025-02-01 10:00:00"
        saved.condition_at_return = "FAIR"
        saved.return_notes = "Came back with a scratch"
        returned = self.repository.update_return(saved)

        self.assertEqual(returned.returned_at, "2025-02-01 10:00:00")
        self.assertEqual(returned.condition_at_return, "FAIR")
        self.assertEqual(returned.return_notes, "Came back with a scratch")
        self.assertEqual(returned.assigned_at, "2025-01-10 09:00:00")
        self.assertEqual(returned.notes, "Delivered in person")
        self.assertEqual(returned.condition_at_delivery, "GOOD")

    def test_update_return_unknown_id_raises_not_found(self):
        ghost = self.new_assignment(id=999)
        ghost.returned_at = "2025-02-01 10:00:00"
        ghost.condition_at_return = "GOOD"
        with self.assertRaises(NotFoundError):
            self.repository.update_return(ghost)

    def test_details_join_contains_names(self):
        self.repository.add(self.new_assignment())
        details = self.repository.list_all_details()[0]
        self.assertEqual(details.asset_code, "LT-0001")
        self.assertEqual(details.equipment_name, "Demo Laptop")
        self.assertEqual(details.employee_code, "EMP-0001")
        self.assertEqual(details.employee_name, "Jane Doe")

    def test_list_by_employee(self):
        self.repository.add(self.new_assignment())
        self.assertEqual(
            len(self.repository.list_by_employee(self.employee.id)), 1
        )
        self.assertEqual(
            self.repository.list_by_employee(self.other_employee.id), []
        )

    def test_list_active_and_active_for_employee(self):
        saved = self.repository.add(self.new_assignment())
        active = self.repository.list_active()
        self.assertEqual([item.assignment.id for item in active], [saved.id])
        employee_active = self.repository.list_active_for_employee(
            self.employee.id
        )
        self.assertEqual(
            [item.assignment.id for item in employee_active], [saved.id]
        )
        self.assertEqual(
            self.repository.list_active_for_employee(self.other_employee.id),
            [],
        )

    def test_list_overdue_uses_the_given_date(self):
        self.repository.add(self.new_assignment())
        self.assertEqual(
            len(self.repository.list_overdue("2025-02-11")), 1
        )
        self.assertEqual(
            self.repository.list_overdue("2025-02-10"), []
        )

    def test_returned_assignment_is_not_overdue(self):
        saved = self.repository.add(self.new_assignment())
        saved.returned_at = "2025-01-20 10:00:00"
        saved.condition_at_return = "GOOD"
        self.repository.update_return(saved)
        self.assertEqual(self.repository.list_overdue("2025-03-01"), [])

    def test_invalid_condition_is_rejected_by_database(self):
        with self.assertRaises(DatabaseError):
            self.repository.add(
                self.new_assignment(condition_at_delivery="BROKEN")
            )

    def test_return_before_assignment_is_rejected_by_database(self):
        with self.assertRaises(DatabaseError):
            self.repository.add(
                self.new_assignment(
                    returned_at="2025-01-01 10:00:00",
                    condition_at_return="GOOD",
                )
            )

    def test_return_update_rejects_invalid_condition(self):
        saved = self.repository.add(self.new_assignment())
        saved.returned_at = "2025-02-01 10:00:00"
        saved.condition_at_return = "BROKEN"
        with self.assertRaises(DatabaseError):
            self.repository.update_return(saved)

        # The row still has no return recorded.
        self.assertIsNone(self.repository.get(saved.id).returned_at)

    def test_transaction_rollback_removes_assignment(self):
        with self.assertRaises(RuntimeError):
            with self.database.transaction() as connection:
                self.repository.add(
                    self.new_assignment(), connection=connection
                )
                raise RuntimeError("simulated failure after insert")

        self.assertEqual(self.repository.list_all_details(), [])

    def test_for_update_is_accepted_on_sqlite(self):
        saved = self.repository.add(self.new_assignment())
        loaded = self.repository.get(saved.id, for_update=True)
        self.assertEqual(loaded, saved)

    def test_employee_and_equipment_are_protected_by_foreign_keys(self):
        self.repository.add(self.new_assignment())

        # The repository has no delete method by design; simulate
        # careless direct deletes through the schema.
        from sqlalchemy import delete
        from sqlalchemy.exc import IntegrityError

        from app.core.database import employees, equipment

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

        # Both rows are still present after the rejected deletes.
        from sqlalchemy import select

        with self.database.connect() as connection:
            employee_count = connection.execute(
                select(employees.c.id).where(
                    employees.c.id == self.employee.id
                )
            ).all()
            equipment_count = connection.execute(
                select(equipment.c.id).where(
                    equipment.c.id == self.equipment.id
                )
            ).all()
        self.assertEqual(len(employee_count), 1)
        self.assertEqual(len(equipment_count), 1)

    def test_legacy_datetime_objects_are_accepted(self):
        saved = self.repository.add(
            self.new_assignment(
                assigned_at=datetime(2025, 1, 10, 9, 0, 0)
            )
        )
        self.assertEqual(saved.assigned_at, "2025-01-10 09:00:00")


if __name__ == "__main__":
    unittest.main()
