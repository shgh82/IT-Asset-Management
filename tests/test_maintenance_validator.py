"""Tests for the maintenance model helpers and pure input validators."""

import unittest
from datetime import date, datetime, timedelta, timezone

from app.core.exceptions import ValidationError
from app.models.maintenance import (
    ALLOWED_MAINTENANCE_TRANSITIONS,
    DEFAULT_MAINTENANCE_CATEGORY,
    DEFAULT_MAINTENANCE_PRIORITY,
    DEFAULT_MAINTENANCE_STATUS,
    TERMINAL_MAINTENANCE_STATUSES,
    MaintenanceCategory,
    MaintenanceEventType,
    MaintenancePriority,
    MaintenanceRequest,
    MaintenanceStatus,
)
from app.validators.maintenance_validator import (
    CREATE_FIELDS,
    validate_cancel_maintenance,
    validate_complete_maintenance,
    validate_history_filters,
    validate_maintenance_id,
    validate_maintenance_update,
    validate_new_maintenance_request,
    validate_start_maintenance,
    validate_technician_assignment,
    validate_work_record,
)


def new_request_data(**overrides) -> dict:
    """A valid new maintenance request payload that tests can tweak."""
    data = {
        "equipment_id": 3,
        "description": "Laptop screen flickers",
        "category": "CORRECTIVE",
        "priority": "HIGH",
        "requested_by_employee_id": 7,
        "reported_at": "2025-01-10 09:00:00",
        "notes": "Reported by the user",
    }
    data.update(overrides)
    return data


def saved_request(**overrides) -> MaintenanceRequest:
    """A MaintenanceRequest object representing an existing row."""
    values = {
        "id": 11,
        "equipment_id": 3,
        "description": "Laptop screen flickers",
        "category": "CORRECTIVE",
        "priority": "HIGH",
        "status": MaintenanceStatus.OPEN.value,
        "reported_at": "2025-01-10 09:09:00",
        "requested_by_employee_id": 7,
    }
    values.update(overrides)
    return MaintenanceRequest(**values)


class MaintenanceModelTests(unittest.TestCase):
    """The lifecycle graph and derived helpers in the model."""

    def test_default_values_and_terminal_statuses(self):
        self.assertEqual(DEFAULT_MAINTENANCE_STATUS, "OPEN")
        self.assertEqual(DEFAULT_MAINTENANCE_PRIORITY, "MEDIUM")
        self.assertEqual(DEFAULT_MAINTENANCE_CATEGORY, "CORRECTIVE")
        self.assertEqual(
            set(TERMINAL_MAINTENANCE_STATUSES),
            {"COMPLETED", "CANCELLED"},
        )
        self.assertEqual(
            set(item.value for item in MaintenanceStatus),
            {"OPEN", "IN_PROGRESS", "COMPLETED", "CANCELLED"},
        )
        self.assertEqual(
            set(item.value for item in MaintenancePriority),
            {"LOW", "MEDIUM", "HIGH"},
        )
        self.assertEqual(
            set(item.value for item in MaintenanceCategory),
            {"PREVENTIVE", "CORRECTIVE", "EMERGENCY", "INSPECTION"},
        )
        self.assertEqual(
            set(item.value for item in MaintenanceEventType),
            {
                "CREATED",
                "UPDATED",
                "TECHNICIAN_ASSIGNED",
                "TECHNICIAN_REASSIGNED",
                "STARTED",
                "WORK_RECORDED",
                "COMPLETED",
                "CANCELLED",
            },
        )

    def test_explicit_transition_graph(self):
        self.assertEqual(
            ALLOWED_MAINTENANCE_TRANSITIONS["OPEN"],
            ("IN_PROGRESS", "CANCELLED"),
        )
        self.assertEqual(
            ALLOWED_MAINTENANCE_TRANSITIONS["IN_PROGRESS"],
            ("COMPLETED", "CANCELLED"),
        )
        self.assertEqual(ALLOWED_MAINTENANCE_TRANSITIONS["COMPLETED"], ())
        self.assertEqual(ALLOWED_MAINTENANCE_TRANSITIONS["CANCELLED"], ())

        request = saved_request()
        self.assertTrue(request.can_transition_to("IN_PROGRESS"))
        self.assertTrue(request.can_transition_to("CANCELLED"))
        self.assertFalse(request.can_transition_to("COMPLETED"))
        self.assertFalse(request.can_transition_to("OPEN"))
        self.assertFalse(request.is_terminal)

        completed = saved_request(
            status="COMPLETED", started_at="2025-01-10 10:00:00",
            completed_at="2025-01-10 12:00:00", repair_result="Fixed"
        )
        self.assertTrue(completed.is_terminal)
        self.assertFalse(completed.can_transition_to("CANCELLED"))

    def test_reference_and_duration(self):
        request = saved_request(
            started_at="2025-01-10 10:00:00",
            completed_at="2025-01-10 11:30:59",
        )
        self.assertEqual(request.reference, "MR-000011")
        self.assertEqual(request.duration_minutes, 90)
        self.assertIsNone(
            saved_request(started_at="2025-01-10 10:00:00").duration_minutes
        )
        self.assertIsNone(saved_request().duration_minutes)
        self.assertIsNone(saved_request(id=None).reference)


class ValidateNewMaintenanceRequestTests(unittest.TestCase):
    """Tests for validate_new_maintenance_request()."""

    def test_valid_data_is_normalized(self):
        result = validate_new_maintenance_request(
            new_request_data(
                equipment_id="3",
                requested_by_employee_id="7",
                description="  Laptop screen flickers  ",
                notes="  hello  ",
            )
        )
        self.assertEqual(set(result), set(CREATE_FIELDS))
        self.assertEqual(result["equipment_id"], 3)
        self.assertEqual(result["requested_by_employee_id"], 7)
        self.assertEqual(result["description"], "Laptop screen flickers")
        self.assertEqual(result["category"], "CORRECTIVE")
        self.assertEqual(result["priority"], "HIGH")
        self.assertEqual(result["reported_at"], "2025-01-10 09:00:00")
        self.assertEqual(result["notes"], "hello")

    def test_defaults(self):
        result = validate_new_maintenance_request(
            {
                "equipment_id": 1,
                "description": "Check fan",
            }
        )
        self.assertEqual(result["category"], "CORRECTIVE")
        self.assertEqual(result["priority"], "MEDIUM")
        self.assertIsNone(result["requested_by_employee_id"])
        self.assertIsNone(result["notes"])
        parsed = datetime.fromisoformat(result["reported_at"])
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        self.assertLess(abs((now - parsed).total_seconds()), 60)

    def test_timezone_aware_reported_at_becomes_utc(self):
        result = validate_new_maintenance_request(
            new_request_data(reported_at="2025-01-10T12:00:00+02:00")
        )
        self.assertEqual(result["reported_at"], "2025-01-10 10:00:00")

    def test_required_fields_and_ids(self):
        for field in ("equipment_id", "description"):
            data = new_request_data()
            del data[field]
            with self.assertRaises(ValidationError):
                validate_new_maintenance_request(data)
        for value in (0, -5, "abc", None, True, 1.5):
            with self.assertRaises(ValidationError):
                validate_new_maintenance_request(
                    new_request_data(equipment_id=value)
                )
        # The requesting employee is optional; when supplied it must be a
        # positive integer.
        for value in (0, -5, "abc", True, 1.5):
            with self.assertRaises(ValidationError):
                validate_new_maintenance_request(
                    new_request_data(requested_by_employee_id=value)
                )
        with self.assertRaises(ValidationError):
            validate_new_maintenance_request(
                new_request_data(description="   ")
            )

    def test_optional_reference_blank_is_none(self):
        result = validate_new_maintenance_request(
            new_request_data(requested_by_employee_id="  ")
        )
        self.assertIsNone(result["requested_by_employee_id"])
        result = validate_new_maintenance_request(
            new_request_data(requested_by_employee_id=None, notes="  ")
        )
        self.assertIsNone(result["requested_by_employee_id"])
        self.assertIsNone(result["notes"])

    def test_invalid_enums_and_dates_are_rejected(self):
        for field, value in (
            ("category", "REPAIR"),
            ("priority", "URGENT"),
            ("category", "corrective"),
            ("priority", "low"),
            ("reported_at", "10/01/2025"),
            ("reported_at", "2025-13-40"),
        ):
            with self.assertRaises(ValidationError):
                validate_new_maintenance_request(
                    new_request_data(**{field: value})
                )

    def test_unknown_fields_and_status_are_rejected(self):
        with self.assertRaisesRegex(ValidationError, "Unknown field"):
            validate_new_maintenance_request(new_request_data(colour="blue"))
        with self.assertRaisesRegex(ValidationError, "lifecycle"):
            validate_new_maintenance_request(new_request_data(status="OPEN"))
        with self.assertRaisesRegex(ValidationError, "lifecycle"):
            validate_new_maintenance_request(
                new_request_data(status="COMPLETED")
            )

    def test_non_dict_input_is_rejected(self):
        for payload in (None, "not a dict", ["equipment_id", 1]):
            with self.assertRaises(ValidationError):
                validate_new_maintenance_request(payload)


class ValidateMaintenanceUpdateTests(unittest.TestCase):
    """Tests for validate_maintenance_update()."""

    def test_valid_update_returns_only_supplied_fields(self):
        result = validate_maintenance_update(
            {
                "description": "  Updated issue  ",
                "priority": "LOW",
                "requested_by_employee_id": None,
                "notes": "",
            }
        )
        self.assertEqual(
            result,
            {
                "description": "Updated issue",
                "priority": "LOW",
                "requested_by_employee_id": None,
                "notes": None,
            },
        )

    def test_rejections(self):
        cases = (
            {},
            {"description": "  "},
            {"category": None},
            {"priority": "BOGUS"},
            {"status": "CLOSED"},
            {"equipment_id": 2},
            {"colour": "blue"},
        )
        for payload in cases:
            with self.assertRaises(ValidationError):
                validate_maintenance_update(payload)
        for payload in (None, "bad"):
            with self.assertRaises(ValidationError):
                validate_maintenance_update(payload)


class TechnicianValidationTests(unittest.TestCase):
    """Tests for validate_technician_assignment()."""

    def test_valid_assignment_and_default_time(self):
        request = saved_request()
        result = validate_technician_assignment(
            request,
            {
                "technician_id": "4",
                "assigned_at": "2025-01-10 10:00:00",
                "notes": "  Assigned  ",
            },
        )
        self.assertEqual(result["technician_id"], 4)
        self.assertEqual(result["assigned_at"], "2025-01-10 10:00:00")
        self.assertEqual(result["notes"], "Assigned")

        defaulted = validate_technician_assignment(
            request, {"technician_id": 4}
        )
        self.assertTrue(defaulted["assigned_at"])

    def test_rejections(self):
        request = saved_request()
        for payload in (
            {},
            {"technician_id": 0},
            {"technician_id": 4, "assigned_at": "2025-01-10 09:00:00"},
            {"technician_id": 4, "bad": True},
            {"technician_id": 4, "assigned_at": "not-a-date"},
        ):
            with self.assertRaises(ValidationError):
                validate_technician_assignment(request, payload)
        with self.assertRaises(ValidationError):
            validate_technician_assignment(request, "not a dict")

    def test_reassignment_cannot_precede_started_work(self):
        in_progress = saved_request(
            status="IN_PROGRESS",
            assigned_technician_id=4,
            technician_assigned_at="2025-01-10 09:30:00",
            started_at="2025-01-10 10:00:00",
        )
        with self.assertRaisesRegex(ValidationError, "started_at"):
            validate_technician_assignment(
                in_progress,
                {
                    "technician_id": 5,
                    "assigned_at": "2025-01-10 09:45:00",
                },
            )
        # Equal to the start time is allowed.
        allowed = validate_technician_assignment(
            in_progress,
            {
                "technician_id": 5,
                "assigned_at": "2025-01-10 10:00:00",
            },
        )
        self.assertEqual(allowed["technician_id"], 5)


class StartMaintenanceValidationTests(unittest.TestCase):
    """Tests for validate_start_maintenance()."""

    def test_valid_and_none_payload(self):
        request = saved_request()
        result = validate_start_maintenance(
            request, {"started_at": "2025-01-10 10:00:00"}
        )
        self.assertEqual(result["started_at"], "2025-01-10 10:00:00")
        defaulted = validate_start_maintenance(request, None)
        self.assertTrue(defaulted["started_at"])

    def test_rejections(self):
        request = saved_request()
        for payload in (
            {"started_at": "2025-01-10 09:00:00"},
            {"started_at": "bad"},
            {"technician_id": 2},
            "not a dict",
        ):
            with self.assertRaises(ValidationError):
                validate_start_maintenance(request, payload)


class WorkRecordValidationTests(unittest.TestCase):
    """Tests for validate_work_record()."""

    def test_valid_work_fields(self):
        result = validate_work_record(
            {
                "diagnosis": "  Bad ribbon cable  ",
                "work_performed": " Replaced cable ",
                "repair_cost": "125.50",
                "repair_result": " Working ",
                "repair_date": "2025-01-11",
                "notes": "  tested  ",
            }
        )
        self.assertEqual(
            result,
            {
                "diagnosis": "Bad ribbon cable",
                "work_performed": "Replaced cable",
                "repair_cost": 125.5,
                "repair_result": "Working",
                "repair_date": "2025-01-11",
                "notes": "tested",
            },
        )
        self.assertEqual(
            validate_work_record({"notes": "x", "repair_cost": 0}),
            {"repair_cost": 0.0, "notes": "x"},
        )

    def test_requires_a_real_work_field_and_valid_values(self):
        for payload in (
            {},
            {"notes": "only a note"},
            {"repair_cost": -1},
            {"repair_cost": float("nan")},
            {"repair_cost": float("inf")},
            {"repair_cost": True},
            {"repair_cost": "abc"},
            {"repair_date": "11/01/2025"},
            {"colour": "blue"},
        ):
            with self.assertRaises(ValidationError):
                validate_work_record(payload)
        with self.assertRaises(ValidationError):
            validate_work_record(None)


class CompletionValidationTests(unittest.TestCase):
    """Tests for validate_complete_maintenance()."""

    def in_progress(self, **overrides):
        return saved_request(
            status="IN_PROGRESS",
            assigned_technician_id=4,
            started_at="2025-01-10 10:00:00",
            **overrides,
        )

    def test_completion_merges_earlier_work_and_defaults_repair_date(self):
        request = self.in_progress(
            diagnosis="Bad cable", work_performed="Replaced cable",
            repair_cost=50.0
        )
        result = validate_complete_maintenance(
            request,
            {
                "repair_result": "Working again",
                "completed_at": "2025-01-11 12:00:00",
                "notes": "Done",
            },
        )
        self.assertEqual(result["diagnosis"], "Bad cable")
        self.assertEqual(result["work_performed"], "Replaced cable")
        self.assertEqual(result["repair_cost"], 50.0)
        self.assertEqual(result["repair_result"], "Working again")
        self.assertEqual(result["repair_date"], "2025-01-11")
        self.assertEqual(result["completed_at"], "2025-01-11 12:00:00")
        self.assertEqual(result["notes"], "Done")

    def test_repair_result_can_come_from_earlier_work_record(self):
        request = self.in_progress(repair_result="Already fixed")
        result = validate_complete_maintenance(request, None)
        self.assertEqual(result["repair_result"], "Already fixed")
        self.assertTrue(result["completed_at"])

    def test_rejections(self):
        request = self.in_progress()
        for payload in (
            {},
            {"repair_result": "   "},
            {"repair_result": "Fixed", "completed_at": "2025-01-10 09:59:59"},
            {"repair_result": "Fixed", "repair_cost": -5},
            {"repair_result": "Fixed", "unknown": 1},
            "not a dict",
        ):
            with self.assertRaises(ValidationError):
                validate_complete_maintenance(request, payload)


class CancellationValidationTests(unittest.TestCase):
    """Tests for validate_cancel_maintenance()."""

    def test_valid_cancellation(self):
        request = saved_request()
        result = validate_cancel_maintenance(
            request,
            {"cancelled_at": "2025-01-10 12:00:00", "notes": "Duplicate"},
        )
        self.assertEqual(result["cancelled_at"], "2025-01-10 12:00:00")
        self.assertEqual(result["notes"], "Duplicate")
        self.assertTrue(validate_cancel_maintenance(request, None)["cancelled_at"])

    def test_cannot_cancel_before_reported_or_started(self):
        request = saved_request()
        with self.assertRaises(ValidationError):
            validate_cancel_maintenance(
                request, {"cancelled_at": "2025-01-10 08:59:59"}
            )
        in_progress = saved_request(
            status="IN_PROGRESS",
            assigned_technician_id=4,
            started_at="2025-01-10 10:00:00",
        )
        with self.assertRaises(ValidationError):
            validate_cancel_maintenance(
                in_progress, {"cancelled_at": "2025-01-10 09:59:59"}
            )
        for payload in ({"extra": 1}, "not a dict"):
            with self.assertRaises(ValidationError):
                validate_cancel_maintenance(request, payload)


class HistoryFilterValidationTests(unittest.TestCase):
    """Tests for validate_history_filters()."""

    def test_none_and_empty_filters_are_valid(self):
        expected = {
            "equipment_id": None,
            "status": None,
            "priority": None,
            "category": None,
            "technician_id": None,
            "requested_by_employee_id": None,
            "date_from": None,
            "date_to": None,
        }
        self.assertEqual(validate_history_filters(None), expected)
        self.assertEqual(validate_history_filters({}), expected)

    def test_valid_filters_are_normalized(self):
        result = validate_history_filters(
            {
                "equipment_id": "2",
                "status": "IN_PROGRESS",
                "priority": "HIGH",
                "category": "EMERGENCY",
                "technician_id": 4,
                "requested_by_employee_id": "7",
                "date_from": date(2025, 1, 1),
                "date_to": "2025-01-31",
            }
        )
        self.assertEqual(result["equipment_id"], 2)
        self.assertEqual(result["technician_id"], 4)
        self.assertEqual(result["requested_by_employee_id"], 7)
        self.assertEqual(result["date_from"], "2025-01-01")
        self.assertEqual(result["date_to"], "2025-01-31")

    def test_rejections(self):
        for payload in (
            {"status": "CLOSED"},
            {"priority": "low"},
            {"category": "REPAIR"},
            {"equipment_id": 0},
            {"technician_id": "abc"},
            {"date_from": "2025-02-01", "date_to": "2025-01-01"},
            {"date_from": "01/02/2025"},
            {"unknown": "x"},
            "not a dict",
        ):
            with self.assertRaises(ValidationError):
                validate_history_filters(payload)


class PublicIdValidationTests(unittest.TestCase):
    """Tests for validate_maintenance_id()."""

    def test_valid_and_invalid_ids(self):
        self.assertEqual(validate_maintenance_id(5), 5)
        self.assertEqual(validate_maintenance_id(" 5 "), 5)
        for value in (0, -1, "abc", None, True, 1.5):
            with self.assertRaises(ValidationError):
                validate_maintenance_id(value)
        with self.assertRaisesRegex(ValidationError, "equipment_id"):
            validate_maintenance_id(0, "equipment_id")


if __name__ == "__main__":
    unittest.main()
