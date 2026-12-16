"""Input validation rules for department data.

The validator is pure logic: it never touches the database. It checks the
required name, optional description and fixed lifecycle values, and
returns a normalized dictionary for ``DepartmentService``.

Department status is managed by ``deactivate_department`` and
``reactivate_department``, not by a normal update. This keeps the rule
"a department with active employees cannot be deactivated" in one place.
"""

from enum import Enum
from typing import Optional

from app.core.exceptions import ValidationError
from app.models.department import (
    DEFAULT_DEPARTMENT_STATUS,
    DepartmentStatus,
)

#: Fields accepted when creating a department.
DEPARTMENT_CREATE_FIELDS = ("name", "description", "status")

#: Fields a caller may change after creation.
DEPARTMENT_UPDATE_FIELDS = ("name", "description")

#: Fields the caller may never change.
IMMUTABLE_DEPARTMENT_FIELDS = ("id", "created_at", "updated_at")

MAX_DEPARTMENT_NAME_LENGTH = 100
MAX_DESCRIPTION_LENGTH = 500


def validate_new_department(data: dict) -> dict:
    """Check a new department record and return normalized values.

    Required input: ``name``. ``description`` is optional; ``status``
    defaults to ``ACTIVE``.
    """
    if not isinstance(data, dict):
        raise ValidationError("Department data must be given as a dict.")

    _reject_immutable_fields(data)
    _reject_unknown_fields(data, DEPARTMENT_CREATE_FIELDS, "department")

    return {
        "name": _require_text(
            data, "name", MAX_DEPARTMENT_NAME_LENGTH
        ),
        "description": _optional_description(data),
        "status": _optional_status(data),
    }


def validate_department_update(data: dict) -> dict:
    """Check a partial department update and return normalized changes."""
    if not isinstance(data, dict):
        raise ValidationError("Department changes must be given as a dict.")

    _reject_immutable_fields(data)
    if "status" in data:
        raise ValidationError(
            "Department status is managed by deactivate_department() and "
            "reactivate_department(); it cannot be changed through a "
            "normal update."
        )
    _reject_unknown_fields(data, DEPARTMENT_UPDATE_FIELDS, "department")

    if not data:
        raise ValidationError(
            "At least one department field must be provided for an update."
        )

    normalized: dict = {}
    if "name" in data:
        normalized["name"] = _require_text(
            data, "name", MAX_DEPARTMENT_NAME_LENGTH
        )
    if "description" in data:
        normalized["description"] = _optional_description(data)
    return normalized


def validate_department_filters(status: Optional[object] = None) -> dict:
    """Check the status filter for listing departments."""
    if status is None:
        raise ValidationError("A department status filter must be given.")
    return {"status": _status_value(status, "status")}


def validate_department_search_term(term: object) -> str:
    """Return a trimmed search term or raise for a blank one."""
    text = str(term).strip() if term is not None else ""
    if not text:
        raise ValidationError("The department search term must not be empty.")
    return text


def validate_department_id(
    value: object, field_name: str = "department_id"
) -> int:
    """Validate a public department ID used in service methods."""
    return _positive_id(value, field_name)


# --- private helpers -----------------------------------------------------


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


def _optional_description(data: dict) -> Optional[str]:
    """Read the optional description; empty text simply means "unknown"."""
    text = _optional_text(data, "description")
    if text is not None and len(text) > MAX_DESCRIPTION_LENGTH:
        raise ValidationError(
            f"description must not be longer than {MAX_DESCRIPTION_LENGTH} "
            f"characters."
        )
    return text


def _optional_text(data: dict, field_name: str) -> Optional[str]:
    """Trim an optional text field; empty text becomes ``None``."""
    value = data.get(field_name)
    if value is None:
        return None
    text = str(value).strip()
    return text if text else None


def _optional_status(data: dict) -> str:
    """Read the optional status, defaulting to ACTIVE."""
    raw_status = data.get("status")
    if raw_status is None:
        return DEFAULT_DEPARTMENT_STATUS
    return _status_value(raw_status, "status")


def _status_value(raw_value: object, field_name: str) -> str:
    """Verify one value against ``DepartmentStatus`` and return its text."""
    if isinstance(raw_value, DepartmentStatus):
        return raw_value.value

    text = str(raw_value).strip()
    try:
        return DepartmentStatus(text).value
    except ValueError:
        raise ValidationError(
            f"{field_name} must be one of: {_status_values()} "
            f"(got: {raw_value!r})."
        ) from None


def _status_values() -> str:
    """Return the allowed status values for error messages."""
    return ", ".join(item.value for item in DepartmentStatus)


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
    requested = set(data) & set(IMMUTABLE_DEPARTMENT_FIELDS)
    if requested:
        names = ", ".join(sorted(requested))
        raise ValidationError(
            f"Field(s) {names} are managed by the database and cannot be "
            f"changed."
        )
