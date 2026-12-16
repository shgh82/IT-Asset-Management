"""Tests for DepartmentRepository: CRUD, search, filters and integrity."""

import unittest

from sqlalchemy import func, select

from app.core.database import departments
from app.core.exceptions import (
    DatabaseError,
    DuplicateDepartmentNameError,
    NotFoundError,
)
from app.models.department import Department
from app.repositories.department_repository import DepartmentRepository
from tests.support import DatabaseTestCase


class DepartmentRepositoryTests(DatabaseTestCase):
    def setUp(self):
        super().setUp()
        self.repository = DepartmentRepository(self.database)

    def test_add_get_get_by_name_and_list_all(self):
        saved = self.repository.add(
            Department(name="IT Support", description="Help desk")
        )
        self.assertIsNotNone(saved.id)
        self.assertEqual(saved.description, "Help desk")
        self.assertEqual(saved.status, "ACTIVE")
        self.assertIsNotNone(saved.created_at)
        self.assertIsNotNone(saved.updated_at)

        self.assertEqual(self.repository.get(saved.id), saved)
        self.assertEqual(self.repository.get_by_name("IT Support"), saved)
        self.assertIsNone(self.repository.get(999))
        self.assertIsNone(self.repository.get_by_name("Missing"))

        self.repository.add(Department(name="Finance"))
        self.assertEqual(
            [item.name for item in self.repository.list_all()],
            ["Finance", "IT Support"],
        )

    def test_duplicate_name_raises_specific_exception(self):
        self.repository.add(Department(name="IT Support"))
        with self.assertRaises(DuplicateDepartmentNameError):
            self.repository.add(Department(name="IT Support"))

    def test_other_department_integrity_failures_remain_plain_database_errors(self):
        with self.assertRaises(DatabaseError) as null_name:
            self.repository.add(Department(name=None))
        self.assertNotIsInstance(
            null_name.exception, DuplicateDepartmentNameError
        )
        with self.assertRaises(DatabaseError) as invalid_status:
            self.repository.add(
                Department(name="Archive", status="ARCHIVED")
            )
        self.assertNotIsInstance(
            invalid_status.exception, DuplicateDepartmentNameError
        )
        with self.database.connect() as connection:
            total = connection.execute(
                select(func.count()).select_from(departments)
            ).scalar_one()
        self.assertEqual(total, 0)

    def test_update_changes_fields_but_not_created_at(self):
        saved = self.repository.add(
            Department(name="IT Support", description="Old")
        )
        saved.name = "IT Operations"
        saved.description = None
        saved.status = "INACTIVE"
        updated = self.repository.update(saved)

        self.assertEqual(updated.name, "IT Operations")
        self.assertIsNone(updated.description)
        self.assertEqual(updated.status, "INACTIVE")
        self.assertEqual(updated.created_at, saved.created_at)
        self.assertIsNotNone(updated.updated_at)

    def test_update_duplicate_name_raises_specific_exception(self):
        first = self.repository.add(Department(name="IT Support"))
        self.repository.add(Department(name="Finance"))
        first.name = "Finance"
        with self.assertRaises(DuplicateDepartmentNameError):
            self.repository.update(first)

    def test_update_unknown_id_raises_not_found(self):
        orphan = Department(name="Ghost")
        orphan.id = 999
        with self.assertRaises(NotFoundError):
            self.repository.update(orphan)

    def test_search_matches_name_or_description_case_insensitively(self):
        self.repository.add(
            Department(name="IT Support", description="Help desk")
        )
        self.repository.add(
            Department(name="Finance", description="Budget planning")
        )
        by_name = self.repository.search_by_text("support")
        self.assertEqual([item.name for item in by_name], ["IT Support"])
        by_description = self.repository.search_by_text("BUDGET")
        self.assertEqual(
            [item.name for item in by_description], ["Finance"]
        )

    def test_filter_by_status(self):
        self.repository.add(Department(name="Active Dept"))
        self.repository.add(
            Department(name="Closed Dept", status="INACTIVE")
        )
        self.assertEqual(
            [item.name for item in self.repository.filter_by_status("ACTIVE")],
            ["Active Dept"],
        )
        self.assertEqual(
            [
                item.name
                for item in self.repository.filter_by_status("INACTIVE")
            ],
            ["Closed Dept"],
        )

    def test_delete_unused_department_succeeds(self):
        saved = self.repository.add(Department(name="Temporary"))
        self.assertTrue(self.repository.delete(saved.id))
        self.assertIsNone(self.repository.get(saved.id))

    def test_delete_unknown_department_raises_not_found(self):
        with self.assertRaises(NotFoundError):
            self.repository.delete(999)

    def test_delete_with_dependent_employee_is_rejected(self):
        saved = self.repository.add(Department(name="IT Support"))
        employee = self.make_employee(department_id=saved.id)
        with self.assertRaises(DatabaseError):
            self.repository.delete(saved.id)
        self.assertIsNotNone(self.repository.get(saved.id))
        self.assertEqual(
            self.make_employee_service().get_employee(employee.id).id,
            employee.id,
        )


if __name__ == "__main__":
    unittest.main()
