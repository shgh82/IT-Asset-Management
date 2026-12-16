"""Tests for the pure department input validator."""

import unittest

from app.core.exceptions import ValidationError
from app.models.department import DepartmentStatus
from app.validators.department_validator import (
    validate_department_filters,
    validate_department_id,
    validate_department_search_term,
    validate_department_update,
    validate_new_department,
)


class NewDepartmentValidationTests(unittest.TestCase):
    """validate_new_department() accepts valid data and rejects bad values."""

    def test_valid_data_is_normalized_with_active_default(self):
        normalized = validate_new_department({"name": "  Finance  "})
        self.assertEqual(
            normalized,
            {"name": "Finance", "description": None, "status": "ACTIVE"},
        )

    def test_description_and_explicit_status_are_accepted(self):
        normalized = validate_new_department(
            {
                "name": "IT Support",
                "description": "  First-line support  ",
                "status": "INACTIVE",
            }
        )
        self.assertEqual(normalized["description"], "First-line support")
        self.assertEqual(normalized["status"], "INACTIVE")

        normalized = validate_new_department(
            {"name": "IT", "status": DepartmentStatus.ACTIVE}
        )
        self.assertEqual(normalized["status"], "ACTIVE")

    def test_non_dict_is_rejected(self):
        with self.assertRaisesRegex(ValidationError, "dict"):
            validate_new_department("IT Support")

    def test_name_is_required_and_blank_values_are_rejected(self):
        for data in ({}, {"name": None}, {"name": ""}, {"name": "   "}):
            with self.subTest(data=data):
                with self.assertRaisesRegex(ValidationError, "name"):
                    validate_new_department(data)

    def test_name_and_description_length_limits(self):
        with self.assertRaisesRegex(ValidationError, "name"):
            validate_new_department({"name": "D" * 101})
        with self.assertRaisesRegex(ValidationError, "description"):
            validate_new_department(
                {"name": "IT", "description": "x" * 501}
            )

    def test_control_characters_are_rejected(self):
        with self.assertRaisesRegex(ValidationError, "control"):
            validate_new_department({"name": "IT\tSupport"})

    def test_invalid_status_is_rejected(self):
        with self.assertRaisesRegex(ValidationError, "status"):
            validate_new_department({"name": "IT", "status": "ARCHIVED"})

    def test_immutable_and_unknown_fields_are_rejected(self):
        for field_name in ("id", "created_at", "updated_at"):
            with self.subTest(field=field_name):
                with self.assertRaisesRegex(ValidationError, "database"):
                    validate_new_department({"name": "IT", field_name: 1})
        with self.assertRaisesRegex(ValidationError, "Unknown field"):
            validate_new_department({"name": "IT", "code": "DEP-01"})


class DepartmentUpdateValidationTests(unittest.TestCase):
    """validate_department_update() handles partial updates and status."""

    def test_partial_update_is_normalized(self):
        self.assertEqual(
            validate_department_update(
                {"name": "  IT Operations  ", "description": "  Ops  "}
            ),
            {"name": "IT Operations", "description": "Ops"},
        )
        self.assertEqual(
            validate_department_update({"description": None}),
            {"description": None},
        )

    def test_status_update_is_rejected_with_lifecycle_message(self):
        with self.assertRaisesRegex(
            ValidationError, "deactivate_department"
        ):
            validate_department_update({"status": "INACTIVE"})

    def test_empty_update_is_rejected(self):
        with self.assertRaisesRegex(ValidationError, "At least one"):
            validate_department_update({})

    def test_immutable_and_unknown_fields_are_rejected(self):
        with self.assertRaisesRegex(ValidationError, "database"):
            validate_department_update({"id": 3})
        with self.assertRaisesRegex(ValidationError, "Unknown field"):
            validate_department_update({"manager": "Jane"})

    def test_non_dict_and_invalid_values_are_rejected(self):
        with self.assertRaisesRegex(ValidationError, "dict"):
            validate_department_update(None)
        with self.assertRaisesRegex(ValidationError, "name"):
            validate_department_update({"name": "   "})
        with self.assertRaisesRegex(ValidationError, "description"):
            validate_department_update({"description": "x" * 501})


class DepartmentFilterAndIdValidationTests(unittest.TestCase):
    """Filter, search and ID helpers used by the service."""

    def test_filter_requires_a_valid_status(self):
        self.assertEqual(
            validate_department_filters("ACTIVE"), {"status": "ACTIVE"}
        )
        self.assertEqual(
            validate_department_filters(DepartmentStatus.INACTIVE),
            {"status": "INACTIVE"},
        )
        for value in (None, "", "ARCHIVED"):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValidationError, "status"):
                    validate_department_filters(value)

    def test_search_term_is_trimmed_and_must_not_be_blank(self):
        self.assertEqual(validate_department_search_term("  IT "), "IT")
        for value in (None, "", "   "):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValidationError, "search term"):
                    validate_department_search_term(value)

    def test_department_id_validation(self):
        self.assertEqual(validate_department_id("4"), 4)
        for value in (0, -2, "abc", True, None):
            with self.subTest(value=value):
                with self.assertRaises(ValidationError):
                    validate_department_id(value)


if __name__ == "__main__":
    unittest.main()
