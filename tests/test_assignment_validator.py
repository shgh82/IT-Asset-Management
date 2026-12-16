"""Tests for the assignment validator (pure logic, no database)."""

import unittest
from datetime import date, datetime, timedelta, timezone

from app.core.exceptions import ValidationError
from app.models.assignment import Assignment, AssignmentStatus
from app.validators.assignment_validator import (
    ASSIGNMENT_FIELDS,
    validate_assignment_id,
    validate_new_assignment,
    validate_report_date,
    validate_return_data,
)


def valid_assignment_data(**overrides) -> dict:
    """A complete, correct assignment request that tests can tweak."""
    data = {
        "equipment_id": 1,
        "employee_id": 2,
        "assigned_at": "2025-01-10 09:00:00",
        "expected_return_date": "2025-02-10",
        "condition_at_delivery": "GOOD",
        "notes": "Handed over at the IT desk",
    }
    data.update(overrides)
    return data


def saved_assignment(**overrides) -> Assignment:
    """An Assignment object representing an existing database row."""
    values = {
        "id": 1,
        "equipment_id": 1,
        "employee_id": 2,
        "assigned_at": "2025-01-10 09:00:00",
        "condition_at_delivery": "GOOD",
    }
    values.update(overrides)
    return Assignment(**values)


class ValidateNewAssignmentTests(unittest.TestCase):
    """Tests for validate_new_assignment()."""

    def test_valid_data_is_normalized(self):
        result = validate_new_assignment(
            valid_assignment_data(equipment_id="7", employee_id="9")
        )
        self.assertEqual(set(result), set(ASSIGNMENT_FIELDS))
        self.assertEqual(result["equipment_id"], 7)
        self.assertEqual(result["employee_id"], 9)
        self.assertEqual(result["assigned_at"], "2025-01-10 09:00:00")
        self.assertEqual(result["condition_at_delivery"], "GOOD")

    def test_missing_assigned_at_defaults_to_now(self):
        data = valid_assignment_data()
        del data["assigned_at"]
        del data["expected_return_date"]
        result = validate_new_assignment(data)
        parsed = datetime.fromisoformat(result["assigned_at"])
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        self.assertLess(abs((now - parsed).total_seconds()), 60)

    def test_date_only_assigned_at_becomes_midnight(self):
        result = validate_new_assignment(
            valid_assignment_data(assigned_at="2025-01-10")
        )
        self.assertEqual(result["assigned_at"], "2025-01-10 00:00:00")

    def test_timezone_aware_assigned_at_is_converted_to_utc(self):
        result = validate_new_assignment(
            valid_assignment_data(assigned_at="2025-01-10T12:00:00+02:00")
        )
        self.assertEqual(result["assigned_at"], "2025-01-10 10:00:00")

    def test_missing_required_fields_are_rejected(self):
        for field in ("equipment_id", "employee_id", "condition_at_delivery"):
            data = valid_assignment_data()
            del data[field]
            with self.assertRaises(ValidationError):
                validate_new_assignment(data)

    def test_invalid_ids_are_rejected(self):
        for value in (0, -1, "abc", None, True, 1.5):
            with self.assertRaises(ValidationError):
                validate_new_assignment(
                    valid_assignment_data(equipment_id=value)
                )
            with self.assertRaises(ValidationError):
                validate_new_assignment(
                    valid_assignment_data(employee_id=value)
                )

    def test_invalid_condition_is_rejected(self):
        with self.assertRaises(ValidationError):
            validate_new_assignment(
                valid_assignment_data(condition_at_delivery="BROKEN")
            )
        with self.assertRaises(ValidationError):
            validate_new_assignment(
                valid_assignment_data(condition_at_delivery="good")
            )

    def test_expected_return_before_assignment_is_rejected(self):
        with self.assertRaises(ValidationError):
            validate_new_assignment(
                valid_assignment_data(
                    assigned_at="2025-02-01",
                    expected_return_date="2025-01-01",
                )
            )

    def test_same_day_expected_return_is_allowed(self):
        result = validate_new_assignment(
            valid_assignment_data(
                assigned_at="2025-02-01 15:00:00",
                expected_return_date="2025-02-01",
            )
        )
        self.assertEqual(result["expected_return_date"], "2025-02-01")

    def test_invalid_dates_are_rejected(self):
        for value in ("15/01/2025", "2025-13-40", "not-a-date"):
            with self.assertRaises(ValidationError):
                validate_new_assignment(
                    valid_assignment_data(assigned_at=value)
                )
            with self.assertRaises(ValidationError):
                validate_new_assignment(
                    valid_assignment_data(expected_return_date=value)
                )

    def test_unknown_field_is_rejected(self):
        with self.assertRaises(ValidationError):
            validate_new_assignment(valid_assignment_data(colour="blue"))

    def test_status_cannot_be_set_directly(self):
        with self.assertRaisesRegex(ValidationError, "calculated"):
            validate_new_assignment(valid_assignment_data(status="ACTIVE"))

    def test_notes_are_trimmed_and_empty_becomes_none(self):
        result = validate_new_assignment(
            valid_assignment_data(notes="  needs a bag  ")
        )
        self.assertEqual(result["notes"], "needs a bag")

        result = validate_new_assignment(valid_assignment_data(notes="   "))
        self.assertIsNone(result["notes"])

    def test_non_dict_input_is_rejected(self):
        with self.assertRaises(ValidationError):
            validate_new_assignment(["not", "a", "dict"])


class ValidateReturnDataTests(unittest.TestCase):
    """Tests for validate_return_data()."""

    def test_valid_return_is_normalized(self):
        result = validate_return_data(
            saved_assignment(),
            {
                "returned_at": "2025-02-01 10:30:00",
                "condition_at_return": "FAIR",
                "return_notes": "Small scratch on the lid",
            },
        )
        self.assertEqual(result["returned_at"], "2025-02-01 10:30:00")
        self.assertEqual(result["condition_at_return"], "FAIR")
        self.assertEqual(result["return_notes"], "Small scratch on the lid")

    def test_missing_returned_at_defaults_to_now(self):
        result = validate_return_data(
            saved_assignment(), {"condition_at_return": "GOOD"}
        )
        self.assertTrue(result["returned_at"])

    def test_condition_is_required_and_checked(self):
        with self.assertRaises(ValidationError):
            validate_return_data(saved_assignment(), {"returned_at": "2025-02-01"})
        with self.assertRaises(ValidationError):
            validate_return_data(
                saved_assignment(),
                {"condition_at_return": "BROKEN"},
            )

    def test_return_before_assignment_is_rejected(self):
        with self.assertRaises(ValidationError):
            validate_return_data(
                saved_assignment(),
                {
                    "returned_at": "2025-01-01",
                    "condition_at_return": "GOOD",
                },
            )

    def test_same_day_return_before_assignment_time_is_rejected(self):
        with self.assertRaises(ValidationError):
            validate_return_data(
                saved_assignment(),
                {
                    "returned_at": "2025-01-10 08:59:59",
                    "condition_at_return": "GOOD",
                },
            )

    def test_return_at_exact_assignment_time_is_allowed(self):
        result = validate_return_data(
            saved_assignment(),
            {
                "returned_at": "2025-01-10 09:00:00",
                "condition_at_return": "GOOD",
            },
        )
        self.assertEqual(result["returned_at"], "2025-01-10 09:00:00")

    def test_unknown_field_and_status_are_rejected(self):
        with self.assertRaises(ValidationError):
            validate_return_data(
                saved_assignment(),
                {"condition_at_return": "GOOD", "colour": "blue"},
            )
        with self.assertRaisesRegex(ValidationError, "calculated"):
            validate_return_data(
                saved_assignment(),
                {"condition_at_return": "GOOD", "status": "RETURNED"},
            )

    def test_non_dict_input_is_rejected(self):
        with self.assertRaises(ValidationError):
            validate_return_data(saved_assignment(), "not a dict")


class PublicIdAndDateTests(unittest.TestCase):
    """Tests for the small validation helpers used by the service."""

    def test_validate_assignment_id(self):
        self.assertEqual(validate_assignment_id(5), 5)
        self.assertEqual(validate_assignment_id("5"), 5)
        self.assertEqual(validate_assignment_id(5, "equipment_id"), 5)
        for value in (0, -1, "abc", None, True):
            with self.assertRaises(ValidationError):
                validate_assignment_id(value)

    def test_validate_assignment_id_uses_the_given_field_name(self):
        with self.assertRaisesRegex(ValidationError, "equipment_id"):
            validate_assignment_id(0, "equipment_id")

    def test_validate_report_date(self):
        self.assertEqual(
            validate_report_date(date(2025, 1, 31)), "2025-01-31"
        )
        self.assertEqual(validate_report_date("2025-01-31"), "2025-01-31")
        self.assertEqual(validate_report_date(None), date.today().isoformat())
        with self.assertRaises(ValidationError):
            validate_report_date("31/01/2025")


class AssignmentStatusTests(unittest.TestCase):
    """Tests for the calculated status of an assignment."""

    def test_active_assignment(self):
        assignment = saved_assignment(
            expected_return_date=(date.today() + timedelta(days=5)).isoformat()
        )
        self.assertEqual(
            assignment.get_status(), AssignmentStatus.ACTIVE.value
        )
        self.assertFalse(assignment.is_overdue())

    def test_overdue_assignment(self):
        assignment = saved_assignment(expected_return_date="2025-02-10")
        self.assertEqual(
            assignment.get_status(date(2025, 2, 11)),
            AssignmentStatus.OVERDUE.value,
        )
        self.assertTrue(assignment.is_overdue(date(2025, 2, 11)))

    def test_returned_assignment_is_never_overdue(self):
        assignment = saved_assignment(
            expected_return_date="2025-02-10",
            returned_at="2025-02-01 10:00:00",
        )
        self.assertEqual(
            assignment.get_status(date(2025, 3, 1)),
            AssignmentStatus.RETURNED.value,
        )
        self.assertFalse(assignment.is_overdue(date(2025, 3, 1)))

    def test_no_expected_date_means_active(self):
        assignment = saved_assignment()
        self.assertEqual(
            assignment.get_status(date(2030, 1, 1)),
            AssignmentStatus.ACTIVE.value,
        )


if __name__ == "__main__":
    unittest.main()
