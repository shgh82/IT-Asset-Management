"""Input validation rules for employee data.

The validator is pure logic: it never touches the database. It receives
plain dictionaries (what a form or a command provides), checks every value,
and returns a normalized dictionary. Database-dependent rules (does the
department exist? is the code already used?) belong to
``EmployeeService``.

Employment status is deliberately *not* accepted by the update operation.
It is managed by the explicit ``deactivate_employee`` and
``reactivate_employee`` workflows, which also check outstanding equipment
and maintenance work. This mirrors the explicit lifecycle style of the
assignment and maintenance modules.
"""

import re
from enum import Enum
from typing import Optional

from app.core.exceptions import ValidationError
from app.models.employee import DEFAULT_EMPLOYEE_STATUS, EmployeeStatus

#: Fields accepted when creating an employee.
EMPLOYEE_CREATE_FIELDS = (
    "employee_code",
    "full_name",
    "phone",
    "department_id",
    "status",
)

#: Fields a caller may change after creation. ``status`` is managed by the
#: lifecycle methods, and id/timestamps are database-managed.
EMPLOYEE_UPDATE_FIELDS = (
    "employee_code",
    "full_name",
    "phone",
    "department_id",
)

#: Fields the caller may never change.
IMMUTABLE_EMPLOYEE_FIELDS = ("id", "created_at", "updated_at")

#: Employee codes are short business keys such as ``EMP-0001``. Letters,
#: digits and the common separators keep the key readable and prevent
#: accidental whitespace or control characters.
EMPLOYEE_CODE_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]*$")

#: Phone numbers may use the usual international punctuation. The rule is
#: intentionally permissive (no country-specific format), but it rejects
#: arbitrary text and requires at least one digit.
PHONE_PATTERN = re.compile(r"^[0-9+()\-.\s/]+$")

MAX_EMPLOYEE_CODE_LENGTH = 50
MAX_FULL_NAME_LENGTH = 100
MAX_PHONE_LENGTH = 30


def validate_new_employee(data: dict) -> dict:
    """Check a new employee record and return normalized values.

    Required input: ``employee_code``, ``full_name`` and ``department_id``.
    ``phone`` is optional; ``status`` defaults to ``ACTIVE``.

    Raises ``ValidationError`` with a user-readable message for the first
    broken rule.
    """
    if not isinstance(data, dict):
        raise ValidationError("Employee data must be given as a dict.")

    _reject_immutable_fields(data)
    _reject_unknown_fields(data, EMPLOYEE_CREATE_FIELDS, "employee")

    return {
        "employee_code": _require_employee_code(data),
        "full_name": _require_text(
            data, "full_name", MAX_FULL_NAME_LENGTH
        ),
        "phone": _optional_phone(data),
        "department_id": _require_positive_id(data, "department_id"),
        "status": _optional_status(data),
    }


def validate_employee_update(data: dict) -> dict:
    """Check a partial employee update and return normalized changes.

    Only descriptive fields and the department may change. An empty update
    is rejected because it would write nothing useful.
    """
    if not isinstance(data, dict):
        raise ValidationError("Employee changes must be given as a dict.")

    _reject_immutable_fields(data)
    if "status" in data:
        raise ValidationError(
            "Employee status is managed by deactivate_employee() and "
            "reactivate_employee(); it cannot be changed through a normal "
            "update."
        )
    _reject_unknown_fields(data, EMPLOYEE_UPDATE_FIELDS, "employee")

    if not data:
        raise ValidationError(
            "At least one employee field must be provided for an update."
        )

    normalized: dict = {}
    if "employee_code" in data:
        normalized["employee_code"] = _require_employee_code(data)
    if "full_name" in data:
        normalized["full_name"] = _require_text(
            data, "full_name", MAX_FULL_NAME_LENGTH
        )
    if "phone" in data:
        normalized["phone"] = _optional_phone(data)
    if "department_id" in data:
        normalized["department_id"] = _require_positive_id(
            data, "department_id"
        )
    return normalized


def validate_employee_filters(
    department_id: Optional[object] = None,
    status: Optional[object] = None,
) -> dict:
    """Check filter criteria for listing employees.

    At least one criterion is required; a filter without any criterion is a
    caller mistake (use ``list_employees`` instead).
    """
    if department_id is None and status is None:
        raise ValidationError(
            "At least one filter (department_id or status) must be given."
        )

    return {
        "department_id": (
            _positive_id(department_id, "department_id")
            if department_id is not None
            else None
        ),
        "status": (
            _status_value(status, "status") if status is not None else None
        ),
    }


def validate_employee_search_term(term: object) -> str:
    """Return a trimmed search term or raise for a blank one."""
    text = str(term).strip() if term is not None else ""
    if not text:
        raise ValidationError("The employee search term must not be empty.")
    return text


def validate_employee_id(
    value: object, field_name: str = "employee_id"
) -> int:
    """Validate a public employee ID used in service methods."""
    return _positive_id(value, field_name)


# --- private helpers: one small checking rule each -----------------------


def _require_employee_code(data: dict) -> str:
    """Read and validate the required business code."""
    text = _require_text(
        data, "employee_code", MAX_EMPLOYEE_CODE_LENGTH
    )
    if not EMPLOYEE_CODE_PATTERN.fullmatch(text):
        raise ValidationError(
            "employee_code must start with a letter or digit and contain "
            "only letters, digits, '.', '_', '/' or '-'."
        )
    return text


def _require_text(data: dict, field_name: str, max_length: int) -> str:
    """Read a required text field: trim it, reject empty/control text."""
    text = _optional_text(data, field_name)
    if text is None:
        raise ValidationError(f"{field_name} is required and must not be empty.")
    if len(text) > max_length:
        raise ValidationError(
            f"{field_name} must not be longer than {max_length} characters."
        )
    if any(ord(character) < 32 for character in text):
        raise ValidationError(
            f"{field_name} must not contain control characters."
        )
    return text


def _optional_text(data: dict, field_name: str) -> Optional[str]:
    """Trim an optional text field; empty text becomes ``None``."""
    value = data.get(field_name)
    if value is None:
        return None
    text = str(value).strip()
    return text if text else None


def _optional_phone(data: dict) -> Optional[str]:
    """Read and validate the optional contact number."""
    text = _optional_text(data, "phone")
    if text is None:
        return None
    if len(text) > MAX_PHONE_LENGTH:
        raise ValidationError(
            f"phone must not be longer than {MAX_PHONE_LENGTH} characters."
        )
    if not PHONE_PATTERN.fullmatch(text) or not any(
        character.isdigit() for character in text
    ):
        raise ValidationError(
            "phone must contain digits and may only use the characters "
            "+ ( ) - . / and spaces."
        )
    return text


def _optional_status(data: dict) -> str:
    """Read the optional status, defaulting to ACTIVE."""
    raw_status = data.get("status")
    if raw_status is None:
        return DEFAULT_EMPLOYEE_STATUS
    return _status_value(raw_status, "status")


def _status_value(raw_value: object, field_name: str) -> str:
    """Verify one value against ``EmployeeStatus`` and return its text."""
    if isinstance(raw_value, EmployeeStatus):
        return raw_value.value

    text = str(raw_value).strip()
    try:
        return EmployeeStatus(text).value
    except ValueError:
        raise ValidationError(
            f"{field_name} must be one of: {_status_values()} "
            f"(got: {raw_value!r})."
        ) from None


def _status_values() -> str:
    """Return the allowed status values for error messages."""
    return ", ".join(item.value for item in EmployeeStatus)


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


def _reject_unknown_fields(
    data: dict, allowed_fields: tuple[str, ...], label: str
) -> None:
    """Reject typo/extra keys instead of silently ignoring them."""
    unknown = set(data) - set(allowed_fields)
    if unknown:
        names = ", ".join(sorted(unknown))
        raise ValidationError(f"Unknown field(s) for {label} data: {names}.")


def _reject_immutable_fields(data: dict) -> None:
    """Explain that database-managed columns cannot be written by a caller."""
    requested = set(data) & set(IMMUTABLE_EMPLOYEE_FIELDS)
    if requested:
        names = ", ".join(sorted(requested))
        raise ValidationError(
            f"Field(s) {names} are managed by the database and cannot be "
            f"changed."
        )
