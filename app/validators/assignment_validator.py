"""
Input validation rules for assignment data.

The validator is pure logic: it never touches the database. It receives
plain dictionaries (what a form or command provides), checks every value,
and returns a normalized dictionary. Database-dependent rules (does the
employee exist? is the equipment available?) belong to the service.

Assignment *status* is intentionally not accepted as input. It is
calculated from ``returned_at`` and ``expected_return_date``, so a caller
cannot store a status that contradicts the dates.
"""

from datetime import date, datetime, timezone
from typing import Optional

from app.core.config import DATE_FORMAT
from app.core.exceptions import ValidationError
from app.models.assignment import Assignment, EquipmentCondition

#: Fields accepted when creating an assignment.
ASSIGNMENT_FIELDS = (
    "equipment_id",
    "employee_id",
    "assigned_at",
    "expected_return_date",
    "condition_at_delivery",
    "notes",
)

#: Fields accepted when returning equipment.
RETURN_FIELDS = (
    "returned_at",
    "condition_at_return",
    "return_notes",
)

DATETIME_FORMAT = "%Y-%m-%d %H:%M:%S"


def validate_new_assignment(data: dict) -> dict:
    """Check a new assignment request and return normalized values.

    Required input: ``equipment_id``, ``employee_id`` and
    ``condition_at_delivery``. ``assigned_at`` defaults to the current
    UTC time; ``expected_return_date`` and ``notes`` are optional.

    Raises ``ValidationError`` with a user-readable message for the first
    broken rule.
    """
    if not isinstance(data, dict):
        raise ValidationError("Assignment data must be given as a dict.")

    # Check status before the generic unknown-field rule so the caller
    # receives the useful explanation instead of "unknown field".
    _reject_status_field(data)
    _reject_unknown_fields(data, ASSIGNMENT_FIELDS, "assignment")

    equipment_id = _require_positive_id(data, "equipment_id")
    employee_id = _require_positive_id(data, "employee_id")
    condition = _require_condition(data, "condition_at_delivery")

    assigned_at = _optional_datetime(data, "assigned_at")
    if assigned_at is None:
        assigned_at = _current_utc_text()

    expected_return_date = _optional_date(data, "expected_return_date")
    if expected_return_date is not None:
        if date.fromisoformat(expected_return_date) < date.fromisoformat(
            assigned_at[:10]
        ):
            raise ValidationError(
                "expected_return_date must not be before assigned_at."
            )

    return {
        "equipment_id": equipment_id,
        "employee_id": employee_id,
        "assigned_at": assigned_at,
        "expected_return_date": expected_return_date,
        "condition_at_delivery": condition,
        "notes": _optional_text(data, "notes"),
    }


def validate_return_data(assignment: Assignment, data: dict) -> dict:
    """Check a return request and return normalized values.

    The existing assignment is needed for the cross-field date rule: a
    return can never happen before the assignment started.
    """
    if not isinstance(data, dict):
        raise ValidationError("Return data must be given as a dict.")

    _reject_status_field(data)
    _reject_unknown_fields(data, RETURN_FIELDS, "return")

    condition = _require_condition(data, "condition_at_return")

    returned_at = _optional_datetime(data, "returned_at")
    if returned_at is None:
        returned_at = _current_utc_text()

    # Compare the full timestamps, not only the dates: a return on the
    # same day but earlier than the assignment would otherwise reach the
    # database CHECK constraint and surface as a raw DatabaseError.
    if datetime.fromisoformat(returned_at) < datetime.fromisoformat(
        str(assignment.assigned_at)
    ):
        raise ValidationError(
            "returned_at must not be before the assignment's assigned_at."
        )

    return {
        "returned_at": returned_at,
        "condition_at_return": condition,
        "return_notes": _optional_text(data, "return_notes"),
    }


def validate_assignment_id(
    value: object, field_name: str = "assignment_id"
) -> int:
    """Validate a public ID used in assignment service methods.

    ``field_name`` lets equipment/employee lookups report the field the
    caller actually supplied instead of always saying ``assignment_id``.
    """
    return _positive_id(value, field_name)


def validate_report_date(value: Optional[object]) -> str:
    """Return a validated ISO date string for overdue reports.

    ``None`` means "today". A ``date`` object or a ``YYYY-MM-DD`` string
    is accepted so callers (and tests) can ask for a specific report day.
    """
    if value is None:
        return date.today().isoformat()
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()

    text = str(value).strip()
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        raise ValidationError(
            f"Report date must be a date in the format YYYY-MM-DD "
            f"(got: {text!r})."
        ) from None


# --- private helpers -----------------------------------------------------


def _reject_unknown_fields(
    data: dict, allowed_fields: tuple[str, ...], label: str
) -> None:
    """Reject typo/extra keys instead of silently ignoring them."""
    unknown = set(data) - set(allowed_fields)
    if unknown:
        names = ", ".join(sorted(unknown))
        raise ValidationError(f"Unknown field(s) for {label} data: {names}.")


def _reject_status_field(data: dict) -> None:
    """Explain why a caller cannot send ``status``."""
    if "status" in data:
        raise ValidationError(
            "Assignment status is calculated from the dates and cannot "
            "be set directly."
        )


def _require_positive_id(data: dict, field_name: str) -> int:
    """Read a required database ID and verify it is a positive integer."""
    if field_name not in data:
        raise ValidationError(f"{field_name} is required.")
    return _positive_id(data.get(field_name), field_name)


def _positive_id(value: object, field_name: str) -> int:
    """Convert an ID-like value to a positive integer or raise."""
    if isinstance(value, bool):
        raise ValidationError(f"{field_name} must be a positive integer.")
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        raise ValidationError(
            f"{field_name} must be a positive integer."
        ) from None

    if number <= 0:
        raise ValidationError(f"{field_name} must be a positive integer.")
    return number


def _require_condition(data: dict, field_name: str) -> str:
    """Read a required condition value and check it against the enum."""
    if field_name not in data or data[field_name] is None:
        raise ValidationError(
            f"{field_name} is required and must be one of: "
            f"{_condition_values()}."
        )

    value = str(data[field_name]).strip()
    try:
        EquipmentCondition(value)
    except ValueError:
        raise ValidationError(
            f"{field_name} must be one of: {_condition_values()} "
            f"(got: {value!r})."
        ) from None
    return value


def _condition_values() -> str:
    """Return the allowed condition values for error messages."""
    return ", ".join(item.value for item in EquipmentCondition)


def _optional_text(data: dict, field_name: str) -> Optional[str]:
    """Trim an optional text field; empty text becomes ``None``."""
    value = data.get(field_name)
    if value is None:
        return None
    text = str(value).strip()
    return text if text else None


def _optional_datetime(data: dict, field_name: str) -> Optional[str]:
    """Read an optional date/time and normalize it to our text format."""
    value = data.get(field_name)
    if value is None:
        return None

    text = str(value).strip()
    if not text:
        return None

    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        raise ValidationError(
            f"{field_name} must be a date/time in the format "
            f"YYYY-MM-DD or YYYY-MM-DD HH:MM:SS (got: {text!r})."
        ) from None

    if parsed.tzinfo is not None:
        # Store all times as naive UTC text. Timezone-aware input is
        # converted instead of rejected, because forms may send it.
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)

    return parsed.strftime(DATETIME_FORMAT)


def _optional_date(data: dict, field_name: str) -> Optional[str]:
    """Read an optional date and verify the central YYYY-MM-DD format."""
    value = data.get(field_name)
    if value is None:
        return None

    text = str(value).strip()
    if not text:
        return None

    try:
        parsed = datetime.strptime(text, DATE_FORMAT)
    except ValueError:
        raise ValidationError(
            f"{field_name} must be a date in the format YYYY-MM-DD "
            f"(got: {text!r})."
        ) from None
    return parsed.strftime(DATE_FORMAT)


def _current_utc_text() -> str:
    """Return the current UTC time in the project's text format."""
    return datetime.now(timezone.utc).strftime(DATETIME_FORMAT)
