"""Tests for EmployeeRepository: CRUD, joins, filters and integrity."""

import unittest
from datetime import datetime

from sqlalchemy import insert

from app.core.database import assignments
from app.core.exceptions import (
    DatabaseError,
    DuplicateEmployeeCodeError,
    NotFoundError,
)
from app.models.employee import Employee
from app.repositories.assignment_repository import AssignmentRepository
from app.repositories.employee_repository import EmployeeRepository
from tests.support import DatabaseTestCase


class EmployeeRepositoryTestCase(DatabaseTestCase):
    def setUp(self):
        super().setUp()
        self.repository = EmployeeRepository(self.database)
        self.department = self.make_department("IT Support")
        self.other_department = self.make_department("Finance")

    def employee(self, **overrides) -> Employee:
        values = {
            "employee_code": "EMP-0100",
            "full_name": "Ada Lovelace",
            "department_id": self.department.id,
            "phone": "+1 555 0100",
        }
        values.update(overrides)
        return Employee(**values)


class EmployeeRepositoryWriteTests(EmployeeRepositoryTestCase):
    def test_add_returns_stored_row_with_status_and_timestamps(self):
        saved = self.repository.add(self.employee())
        self.assertIsNotNone(saved.id)
        self.assertEqual(saved.employee_code, "EMP-0100")
        self.assertEqual(saved.full_name, "Ada Lovelace")
        self.assertEqual(saved.phone, "+1 555 0100")
        self.assertEqual(saved.department_id, self.department.id)
        self.assertEqual(saved.status, "ACTIVE")
        self.assertIsNotNone(saved.created_at)
        self.assertIsNotNone(saved.updated_at)

    def test_get_and_get_by_code(self):
        saved = self.repository.add(self.employee())
        self.assertEqual(self.repository.get(saved.id), saved)
        self.assertEqual(
            self.repository.get_by_code("EMP-0100"), saved
        )
        self.assertIsNone(self.repository.get(999))
        self.assertIsNone(self.repository.get_by_code("MISSING"))

    def test_list_all_is_sorted_by_employee_code(self):
        self.repository.add(self.employee(employee_code="EMP-0002"))
        self.repository.add(self.employee(employee_code="EMP-0001"))
        self.assertEqual(
            [item.employee_code for item in self.repository.list_all()],
            ["EMP-0001", "EMP-0002"],
        )

    def test_duplicate_code_raises_specific_exception(self):
        self.repository.add(self.employee())
        with self.assertRaises(DuplicateEmployeeCodeError):
            self.repository.add(
                self.employee(full_name="Another Person")
            )

    def test_missing_department_is_a_plain_database_error(self):
        with self.assertRaises(DatabaseError) as caught:
            self.repository.add(self.employee(department_id=999))
        self.assertNotIsInstance(
            caught.exception, DuplicateEmployeeCodeError
        )

    def test_update_changes_fields_but_not_created_at(self):
        saved = self.repository.add(self.employee())
        saved.full_name = "Ada Byron"
        saved.phone = None
        saved.department_id = self.other_department.id
        updated = self.repository.update(saved)

        self.assertEqual(updated.full_name, "Ada Byron")
        self.assertIsNone(updated.phone)
        self.assertEqual(updated.department_id, self.other_department.id)
        self.assertEqual(updated.created_at, saved.created_at)
        self.assertIsNotNone(updated.updated_at)

    def test_update_duplicate_code_raises_specific_exception(self):
        first = self.repository.add(self.employee(employee_code="EMP-0001"))
        self.repository.add(self.employee(employee_code="EMP-0002"))
        first.employee_code = "EMP-0002"
        with self.assertRaises(DuplicateEmployeeCodeError):
            self.repository.update(first)

    def test_update_unknown_id_raises_not_found(self):
        orphan = self.employee()
        orphan.id = 999
        with self.assertRaises(NotFoundError):
            self.repository.update(orphan)

    def test_delete_unused_employee_succeeds(self):
        saved = self.repository.add(self.employee())
        self.assertTrue(self.repository.delete(saved.id))
        self.assertIsNone(self.repository.get(saved.id))

    def test_delete_unknown_employee_raises_not_found(self):
        with self.assertRaises(NotFoundError):
            self.repository.delete(999)

    def test_delete_with_assignment_history_is_rejected(self):
        saved = self.repository.add(self.employee())
        equipment_item = self.make_equipment()
        with self.database.transaction() as connection:
            connection.execute(
                insert(assignments).values(
                    equipment_id=equipment_item.id,
                    employee_id=saved.id,
                    assigned_at=datetime(2025, 1, 1, 9, 0),
                    returned_at=datetime(2025, 1, 2, 9, 0),
                )
            )
        with self.assertRaises(DatabaseError):
            self.repository.delete(saved.id)
        self.assertIsNotNone(self.repository.get(saved.id))
        self.assertEqual(
            AssignmentRepository(self.database).count_by_employee(saved.id), 1
        )


class EmployeeRepositoryQueryTests(EmployeeRepositoryTestCase):
    def test_list_details_joins_department_name_in_one_query(self):
        self.repository.add(self.employee())
        details = self.repository.list_details()
        self.assertEqual(len(details), 1)
        self.assertEqual(details[0].department_name, "IT Support")
        self.assertEqual(details[0].employee_code, "EMP-0100")
        self.assertEqual(details[0].full_name, "Ada Lovelace")

    def test_list_details_filters_department_and_status(self):
        self.repository.add(self.employee(employee_code="EMP-0001"))
        self.repository.add(
            self.employee(
                employee_code="EMP-0002",
                department_id=self.other_department.id,
            )
        )
        self.repository.add(
            self.employee(employee_code="EMP-0003", status="INACTIVE")
        )

        by_department = self.repository.list_details(
            department_id=self.other_department.id
        )
        self.assertEqual(
            [item.employee_code for item in by_department], ["EMP-0002"]
        )
        inactive = self.repository.list_details(status="INACTIVE")
        self.assertEqual(
            [item.employee_code for item in inactive], ["EMP-0003"]
        )
        combined = self.repository.list_details(
            department_id=self.department.id, status="INACTIVE"
        )
        self.assertEqual(
            [item.employee_code for item in combined], ["EMP-0003"]
        )

    def test_list_details_searches_code_or_name_case_insensitively(self):
        self.repository.add(self.employee(employee_code="EMP-0001"))
        self.repository.add(
            self.employee(
                employee_code="EMP-0002", full_name="Grace Hopper"
            )
        )
        by_code = self.repository.list_details(search_term="emp-0002")
        self.assertEqual([item.employee_code for item in by_code], ["EMP-0002"])
        by_name = self.repository.list_details(search_term="HOPPER")
        self.assertEqual([item.employee_code for item in by_name], ["EMP-0002"])

    def test_list_by_department_and_count(self):
        self.repository.add(self.employee(employee_code="EMP-0001"))
        self.repository.add(
            self.employee(employee_code="EMP-0002", status="INACTIVE")
        )
        self.repository.add(
            self.employee(
                employee_code="EMP-0003",
                department_id=self.other_department.id,
            )
        )
        all_in_department = self.repository.list_by_department(
            self.department.id
        )
        self.assertEqual(
            [item.employee_code for item in all_in_department],
            ["EMP-0001", "EMP-0002"],
        )
        self.assertEqual(
            self.repository.count_by_department(self.department.id), 2
        )
        self.assertEqual(
            self.repository.count_by_department(
                self.department.id, status="ACTIVE"
            ),
            1,
        )
        self.assertEqual(
            self.repository.count_by_department(self.other_department.id), 1
        )


if __name__ == "__main__":
    unittest.main()
