"""Tests for the pure employee input validator."""

import unittest

from app.core.exceptions import ValidationError
from app.models.employee import EmployeeStatus
from app.validators.employee_validator import (
    validate_employee_filters,
    validate_employee_id,
    validate_employee_search_term,
    validate_employee_update,
    validate_new_employee,
)


def valid_employee_data(**overrides) -> dict:
    data = {
        "employee_code": "EMP-0009",
        "full_name": "Ada Lovelace",
        "department_id": 2,
        "phone": "+1 (555) 010-0200",
    }
    data.update(overrides)
    return data


class NewEmployeeValidationTests(unittest.TestCase):
    """validate_new_employee() accepts valid data and rejects bad values."""

    def test_valid_data_is_normalized_with_active_default(self):
        normalized = validate_new_employee(valid_employee_data())
        self.assertEqual(normalized["employee_code"], "EMP-0009")
        self.assertEqual(normalized["full_name"], "Ada Lovelace")
        self.assertEqual(normalized["department_id"], 2)
        self.assertEqual(normalized["phone"], "+1 (555) 010-0200")
        self.assertEqual(normalized["status"], "ACTIVE")

    def test_text_is_trimmed_and_empty_optional_phone_becomes_none(self):
        normalized = validate_new_employee(
            valid_employee_data(
                employee_code="  EMP-0010  ",
                full_name="  Grace Hopper  ",
                phone="   ",
                department_id="7",
            )
        )
        self.assertEqual(normalized["employee_code"], "EMP-0010")
        self.assertEqual(normalized["full_name"], "Grace Hopper")
        self.assertIsNone(normalized["phone"])
        self.assertEqual(normalized["department_id"], 7)

    def test_explicit_status_and_enum_member_are_accepted(self):
        normalized = validate_new_employee(
            valid_employee_data(status="INACTIVE")
        )
        self.assertEqual(normalized["status"], "INACTIVE")
        normalized = validate_new_employee(
            valid_employee_data(status=EmployeeStatus.ACTIVE)
        )
        self.assertEqual(normalized["status"], "ACTIVE")

    def test_non_dict_is_rejected(self):
        with self.assertRaisesRegex(ValidationError, "dict"):
            validate_new_employee(["not", "a", "dict"])

    def test_required_fields_are_rejected_when_missing_or_blank(self):
        for field_name in ("employee_code", "full_name", "department_id"):
            for value in (None, "", "   "):
                data = valid_employee_data()
                if value is None:
                    del data[field_name]
                else:
                    data[field_name] = value
                with self.subTest(field=field_name, value=value):
                    with self.assertRaises(ValidationError):
                        validate_new_employee(data)

    def test_invalid_employee_code_characters_are_rejected(self):
        for code in ("EMP 0001", "EMP@0001", "_EMP", "-EMP"):
            with self.subTest(code=code):
                with self.assertRaisesRegex(ValidationError, "employee_code"):
                    validate_new_employee(
                        valid_employee_data(employee_code=code)
                    )

    def test_too_long_code_name_and_phone_are_rejected(self):
        with self.assertRaisesRegex(ValidationError, "employee_code"):
            validate_new_employee(valid_employee_data(employee_code="E" * 51))
        with self.assertRaisesRegex(ValidationError, "full_name"):
            validate_new_employee(valid_employee_data(full_name="N" * 101))
        with self.assertRaisesRegex(ValidationError, "phone"):
            validate_new_employee(
                valid_employee_data(phone="1" * 31)
            )

    def test_control_characters_in_text_are_rejected(self):
        with self.assertRaisesRegex(ValidationError, "control"):
            validate_new_employee(valid_employee_data(full_name="Jane\nDoe"))

    def test_invalid_phone_values_are_rejected(self):
        for phone in ("call-me", "12345abc", "abc", "+++"):
            with self.subTest(phone=phone):
                with self.assertRaisesRegex(ValidationError, "phone"):
                    validate_new_employee(valid_employee_data(phone=phone))

    def test_invalid_department_ids_are_rejected(self):
        for value in (0, -3, "abc", True, "1.5"):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValidationError, "department_id"):
                    validate_new_employee(
                        valid_employee_data(department_id=value)
                    )

    def test_invalid_status_is_rejected(self):
        with self.assertRaisesRegex(ValidationError, "status"):
            validate_new_employee(valid_employee_data(status="RETIRED"))

    def test_immutable_and_unknown_fields_are_rejected(self):
        for field_name in ("id", "created_at", "updated_at"):
            with self.subTest(field=field_name):
                with self.assertRaisesRegex(ValidationError, "database"):
                    validate_new_employee(valid_employee_data(**{field_name: 1}))
        with self.assertRaisesRegex(ValidationError, "Unknown field"):
            validate_new_employee(valid_employee_data(job_title="Engineer"))


class EmployeeUpdateValidationTests(unittest.TestCase):
    """validate_employee_update() handles partial updates and protected fields."""

    def test_partial_update_is_normalized(self):
        normalized = validate_employee_update(
            {"full_name": "  Jane Smith  ", "phone": None, "department_id": "3"}
        )
        self.assertEqual(
            normalized,
            {"full_name": "Jane Smith", "phone": None, "department_id": 3},
        )

    def test_status_update_is_rejected_with_lifecycle_message(self):
        with self.assertRaisesRegex(ValidationError, "deactivate_employee"):
            validate_employee_update({"status": "INACTIVE"})

    def test_empty_update_is_rejected(self):
        with self.assertRaisesRegex(ValidationError, "At least one"):
            validate_employee_update({})

    def test_immutable_fields_and_unknown_fields_are_rejected(self):
        with self.assertRaisesRegex(ValidationError, "database"):
            validate_employee_update({"id": 5})
        with self.assertRaisesRegex(ValidationError, "Unknown field"):
            validate_employee_update({"salary": 100})

    def test_non_dict_is_rejected(self):
        with self.assertRaisesRegex(ValidationError, "dict"):
            validate_employee_update("bad")

    def test_invalid_values_in_update_are_rejected(self):
        with self.assertRaisesRegex(ValidationError, "employee_code"):
            validate_employee_update({"employee_code": "bad code"})
        with self.assertRaisesRegex(ValidationError, "full_name"):
            validate_employee_update({"full_name": "   "})
        with self.assertRaisesRegex(ValidationError, "department_id"):
            validate_employee_update({"department_id": 0})
        with self.assertRaisesRegex(ValidationError, "phone"):
            validate_employee_update({"phone": "not-a-phone"})


class EmployeeFilterAndIdValidationTests(unittest.TestCase):
    """Filter, search and ID helpers used by the service."""

    def test_filters_require_at_least_one_criterion(self):
        with self.assertRaisesRegex(ValidationError, "At least one filter"):
            validate_employee_filters()

    def test_filters_accept_department_and_status(self):
        self.assertEqual(
            validate_employee_filters(department_id="4"),
            {"department_id": 4, "status": None},
        )
        self.assertEqual(
            validate_employee_filters(status="INACTIVE"),
            {"department_id": None, "status": "INACTIVE"},
        )
        self.assertEqual(
            validate_employee_filters(department_id=1, status="ACTIVE"),
            {"department_id": 1, "status": "ACTIVE"},
        )

    def test_invalid_filter_values_are_rejected(self):
        with self.assertRaisesRegex(ValidationError, "department_id"):
            validate_employee_filters(department_id=-1)
        with self.assertRaisesRegex(ValidationError, "status"):
            validate_employee_filters(status="RETIRED")

    def test_search_term_is_trimmed_and_must_not_be_blank(self):
        self.assertEqual(validate_employee_search_term("  jane "), "jane")
        for value in (None, "", "   "):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValidationError, "search term"):
                    validate_employee_search_term(value)

    def test_employee_id_validation(self):
        self.assertEqual(validate_employee_id("12"), 12)
        self.assertEqual(
            validate_employee_id(3, "department_id"), 3
        )
        for value in (0, -1, "abc", True, None):
            with self.subTest(value=value):
                with self.assertRaises(ValidationError):
                    validate_employee_id(value)


if __name__ == "__main__":
    unittest.main()
