"""Tests for DepartmentService: CRUD, filters, lifecycle and safety."""

import unittest
from unittest.mock import patch

from app.core.exceptions import (
    DatabaseError,
    DuplicateDepartmentNameError,
    NotFoundError,
    ValidationError,
)
from app.models.department import DepartmentStatus
from app.models.employee import EmployeeStatus
from app.repositories.department_repository import DepartmentRepository
from app.repositories.employee_repository import EmployeeRepository
from app.services.department_service import DepartmentService
from tests.support import DatabaseTestCase


class DepartmentServiceTestCase(DatabaseTestCase):
    """Shared setup: one service against a fresh SQLite database."""

    def setUp(self):
        super().setUp()
        self.department_repository = DepartmentRepository(self.database)
        self.employee_repository = EmployeeRepository(self.database)
        self.service = DepartmentService(
            self.database,
            self.department_repository,
            self.employee_repository,
        )


class DepartmentServiceCreateTests(DepartmentServiceTestCase):
    def test_create_department_returns_stored_record(self):
        saved = self.service.create_department(
            {"name": "  IT Support  ", "description": "  Help desk  "}
        )
        self.assertIsNotNone(saved.id)
        self.assertEqual(saved.name, "IT Support")
        self.assertEqual(saved.description, "Help desk")
        self.assertEqual(saved.status, DepartmentStatus.ACTIVE.value)
        self.assertIsNotNone(saved.created_at)
        self.assertIsNotNone(saved.updated_at)

    def test_create_accepts_explicit_inactive_and_enum_values(self):
        first = self.service.create_department(
            {"name": "Archive", "status": "INACTIVE"}
        )
        second = self.service.create_department(
            {"name": "Operations", "status": DepartmentStatus.ACTIVE}
        )
        self.assertEqual(first.status, "INACTIVE")
        self.assertIsNone(first.description)
        self.assertEqual(second.status, "ACTIVE")

    def test_create_rejects_duplicate_name_without_second_row(self):
        self.service.create_department({"name": "Finance"})
        with self.assertRaisesRegex(ValidationError, "already exists"):
            self.service.create_department({"name": "Finance"})
        self.assertEqual(len(self.service.list_departments()), 1)

    def test_create_rejects_invalid_payloads(self):
        for payload in (
            None,
            "Finance",
            {},
            {"name": ""},
            {"name": "   "},
            {"name": "X" * 101},
            {"name": "Finance", "description": "x" * 501},
            {"name": "Finance", "status": "ARCHIVED"},
            {"name": "Finance", "id": 5},
            {"name": "Finance", "extra": 1},
        ):
            with self.subTest(payload=payload):
                with self.assertRaises(ValidationError):
                    self.service.create_department(payload)
        self.assertEqual(self.service.list_departments(), [])

    def test_create_translates_only_duplicate_name_conflicts(self):
        with patch.object(
            self.department_repository,
            "add",
            side_effect=DuplicateDepartmentNameError("simulated duplicate"),
        ):
            with self.assertRaisesRegex(ValidationError, "already exists"):
                self.service.create_department({"name": "Finance"})

        with patch.object(
            self.department_repository,
            "add",
            side_effect=DatabaseError("simulated constraint failure"),
        ):
            with self.assertRaises(DatabaseError) as caught:
                self.service.create_department({"name": "Finance"})
        self.assertNotIsInstance(caught.exception, ValidationError)
        self.assertIn("simulated constraint failure", str(caught.exception))


class DepartmentServiceReadSearchTests(DepartmentServiceTestCase):
    def test_get_department_and_missing_or_invalid_id(self):
        saved = self.make_department("IT Support")
        self.assertEqual(self.service.get_department(saved.id), saved)
        with self.assertRaises(NotFoundError):
            self.service.get_department(999)
        for invalid_id in (0, -1, "abc", True, None):
            with self.subTest(invalid_id=invalid_id):
                with self.assertRaises(ValidationError):
                    self.service.get_department(invalid_id)

    def test_list_departments_is_sorted_by_name(self):
        self.make_department("IT Support")
        self.make_department("Finance")
        self.make_department("Operations")
        self.assertEqual(
            [item.name for item in self.service.list_departments()],
            ["Finance", "IT Support", "Operations"],
        )

    def test_search_matches_name_or_description_case_insensitively(self):
        self.make_department("IT Support", description="Help desk")
        self.make_department("Finance", description="Budget planning")
        self.assertEqual(
            [item.name for item in self.service.search_departments("SUPPORT")],
            ["IT Support"],
        )
        self.assertEqual(
            [item.name for item in self.service.search_departments("budget")],
            ["Finance"],
        )
        for term in (None, "", "   "):
            with self.subTest(term=term):
                with self.assertRaises(ValidationError):
                    self.service.search_departments(term)

    def test_filter_departments_by_status(self):
        self.make_department("Active Dept")
        self.make_department("Closed Dept", status="INACTIVE")
        self.assertEqual(
            [item.name for item in self.service.filter_departments("ACTIVE")],
            ["Active Dept"],
        )
        self.assertEqual(
            [
                item.name
                for item in self.service.filter_departments("INACTIVE")
            ],
            ["Closed Dept"],
        )
        for invalid_status in (None, "", "ARCHIVED"):
            with self.subTest(invalid_status=invalid_status):
                with self.assertRaises(ValidationError):
                    self.service.filter_departments(invalid_status)

    def test_list_department_employees_all_and_by_status(self):
        department = self.make_department("IT Support")
        other = self.make_department("Finance")
        self.make_employee(
            department_id=department.id,
            employee_code="EMP-0001",
            full_name="Active One",
        )
        self.make_employee(
            department_id=department.id,
            employee_code="EMP-0002",
            full_name="Inactive One",
            status=EmployeeStatus.INACTIVE.value,
        )
        self.make_employee(
            department_id=other.id,
            employee_code="EMP-0003",
            full_name="Other Dept",
        )

        everyone = self.service.list_employees(department.id)
        self.assertEqual(
            [item.employee_code for item in everyone],
            ["EMP-0001", "EMP-0002"],
        )
        active = self.service.list_employees(department.id, status="ACTIVE")
        self.assertEqual([item.employee_code for item in active], ["EMP-0001"])
        inactive = self.service.list_employees(
            department.id, status=EmployeeStatus.INACTIVE
        )
        self.assertEqual(
            [item.employee_code for item in inactive], ["EMP-0002"]
        )

        with self.assertRaises(NotFoundError):
            self.service.list_employees(999)
        with self.assertRaises(ValidationError):
            self.service.list_employees(department.id, status="RETIRED")


class DepartmentServiceUpdateTests(DepartmentServiceTestCase):
    def test_update_changes_name_and_description_without_changing_created_at(self):
        saved = self.make_department("IT Support", description="Old")
        updated = self.service.update_department(
            saved.id, {"name": "  IT Operations  ", "description": " New "}
        )
        self.assertEqual(updated.name, "IT Operations")
        self.assertEqual(updated.description, "New")
        self.assertEqual(updated.created_at, saved.created_at)
        self.assertEqual(updated.status, "ACTIVE")

        cleared = self.service.update_department(
            saved.id, {"description": None}
        )
        self.assertIsNone(cleared.description)
        self.assertEqual(cleared.name, "IT Operations")

    def test_update_rejects_duplicate_name(self):
        first = self.make_department("IT Support")
        self.make_department("Finance")
        with self.assertRaisesRegex(ValidationError, "already exists"):
            self.service.update_department(first.id, {"name": "Finance"})
        self.assertEqual(
            self.service.get_department(first.id).name, "IT Support"
        )

    def test_update_allows_unchanged_name(self):
        saved = self.make_department("IT Support")
        updated = self.service.update_department(
            saved.id, {"name": "IT Support", "description": "Help desk"}
        )
        self.assertEqual(updated.name, "IT Support")
        self.assertEqual(updated.description, "Help desk")

    def test_update_translates_only_duplicate_name_conflicts(self):
        saved = self.make_department("IT Support", description="Old")
        with patch.object(
            self.department_repository,
            "update",
            side_effect=DuplicateDepartmentNameError("simulated duplicate"),
        ):
            with self.assertRaisesRegex(ValidationError, "already exists"):
                self.service.update_department(
                    saved.id, {"description": "New"}
                )

        with patch.object(
            self.department_repository,
            "update",
            side_effect=DatabaseError("simulated update failure"),
        ):
            with self.assertRaises(DatabaseError) as caught:
                self.service.update_department(
                    saved.id, {"description": "New"}
                )
        self.assertNotIsInstance(caught.exception, ValidationError)

    def test_update_rejects_status_changes_and_invalid_payloads(self):
        saved = self.make_department("IT Support")
        with self.assertRaisesRegex(ValidationError, "deactivate_department"):
            self.service.update_department(saved.id, {"status": "INACTIVE"})
        for changes in (
            None,
            {},
            {"name": ""},
            {"description": "x" * 501},
            {"id": saved.id},
            {"manager": "Jane"},
        ):
            with self.subTest(changes=changes):
                with self.assertRaises(ValidationError):
                    self.service.update_department(saved.id, changes)
        self.assertEqual(
            self.service.get_department(saved.id).status, "ACTIVE"
        )

    def test_update_unknown_department_raises_not_found(self):
        with self.assertRaises(NotFoundError):
            self.service.update_department(999, {"name": "Ghost"})
        with self.assertRaises(ValidationError):
            self.service.update_department(0, {"name": "Ghost"})


class DepartmentServiceLifecycleTests(DepartmentServiceTestCase):
    def test_deactivate_and_reactivate_empty_department(self):
        saved = self.make_department("IT Support")
        deactivated = self.service.deactivate_department(saved.id)
        self.assertEqual(deactivated.status, DepartmentStatus.INACTIVE.value)
        self.assertFalse(deactivated.is_active)
        self.assertEqual(deactivated.created_at, saved.created_at)

        with self.assertRaisesRegex(ValidationError, "already INACTIVE"):
            self.service.deactivate_department(saved.id)

        reactivated = self.service.reactivate_department(saved.id)
        self.assertEqual(reactivated.status, DepartmentStatus.ACTIVE.value)
        self.assertTrue(reactivated.is_active)
        with self.assertRaisesRegex(ValidationError, "already ACTIVE"):
            self.service.reactivate_department(saved.id)

        # activate_department() is the explicit alias for the same workflow.
        self.service.deactivate_department(saved.id)
        activated = self.service.activate_department(saved.id)
        self.assertEqual(activated.status, DepartmentStatus.ACTIVE.value)

    def test_deactivate_is_blocked_while_an_active_employee_belongs(self):
        department = self.make_department("IT Support")
        self.make_employee(
            department_id=department.id, full_name="Active Employee"
        )
        with self.assertRaisesRegex(ValidationError, "ACTIVE employee"):
            self.service.deactivate_department(department.id)
        self.assertEqual(
            self.service.get_department(department.id).status, "ACTIVE"
        )

    def test_deactivate_is_allowed_with_only_inactive_employees(self):
        department = self.make_department("IT Support")
        employee = self.make_employee(
            department_id=department.id,
            status=EmployeeStatus.INACTIVE.value,
        )
        updated = self.service.deactivate_department(department.id)
        self.assertEqual(updated.status, "INACTIVE")
        stored = self.service.list_employees(department.id)
        self.assertEqual([item.employee.id for item in stored], [employee.id])
        self.assertEqual(stored[0].status, "INACTIVE")

    def test_deactivate_and_reactivate_unknown_or_invalid_ids(self):
        with self.assertRaises(NotFoundError):
            self.service.deactivate_department(999)
        with self.assertRaises(NotFoundError):
            self.service.reactivate_department(999)
        for invalid_id in (0, -5, "abc", True):
            with self.subTest(invalid_id=invalid_id):
                with self.assertRaises(ValidationError):
                    self.service.deactivate_department(invalid_id)
                with self.assertRaises(ValidationError):
                    self.service.reactivate_department(invalid_id)

    def test_deleting_department_without_employees_succeeds(self):
        saved = self.make_department("Temporary")
        self.assertTrue(self.service.delete_department(saved.id))
        with self.assertRaises(NotFoundError):
            self.service.get_department(saved.id)

    def test_deleting_department_with_any_employee_is_blocked(self):
        department = self.make_department("IT Support")
        active = self.make_employee(
            department_id=department.id, employee_code="EMP-0001"
        )
        inactive = self.make_employee(
            department_id=department.id,
            employee_code="EMP-0002",
            status=EmployeeStatus.INACTIVE.value,
        )
        with self.assertRaisesRegex(ValidationError, "cannot be deleted"):
            self.service.delete_department(department.id)
        self.assertIsNotNone(self.service.get_department(department.id))
        self.assertEqual(
            len(self.service.list_employees(department.id)), 2
        )
        self.assertIsNotNone(active.id)
        self.assertIsNotNone(inactive.id)

    def test_delete_unknown_department_raises_not_found(self):
        with self.assertRaises(NotFoundError):
            self.service.delete_department(999)
        with self.assertRaises(ValidationError):
            self.service.delete_department(0)


if __name__ == "__main__":
    unittest.main()
