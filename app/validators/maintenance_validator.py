"""Input validation rules for the Maintenance Management module.

The validator is pure logic: it never touches the database. It receives
plain dictionaries (what a form or command provides) plus, where a
cross-field rule needs it, the existing maintenance request, checks every
value, and returns a normalized dictionary. Database-dependent rules (does
the equipment/employee exist? is the equipment available?) belong to
``MaintenanceService``.

Lifecycle status is never accepted as direct input. It changes only through
the explicit workflow methods in the service, matching the lifecycle graph
in ``app.models.maintenance``.
"""

import math
from datetime import date, datetime, timezone
from enum import Enum
from typing import Optional

from app.core.config import DATE_FORMAT
from app.core.exceptions import ValidationError
from app.models.maintenance import (
    DEFAULT_MAINTENANCE_CATEGORY,
    DEFAULT_MAINTENANCE_PRIORITY,
    MaintenanceCategory,
    MaintenancePriority,
    MaintenanceRequest,
    MaintenanceStatus,
)

DATETIME_FORMAT = "%Y-%m-%d %H:%M:%S"

#: Fields accepted when creating a maintenance request.
CREATE_FIELDS = (
    "equipment_id",
    "description",
    "category",
    "priority",
    "requested_by_employee_id",
    "reported_at",
    "notes",
)

#: Fields accepted when editing an OPEN maintenance request.
UPDATE_FIELDS = (
    "description",
    "category",
    "priority",
    "requested_by_employee_id",
    "notes",
)

#: Fields accepted when assigning or reassigning a technician.
TECHNICIAN_FIELDS = ("technician_id", "assigned_at", "notes")

#: Fields accepted when starting maintenance work.
START_FIELDS = ("started_at", "notes")

#: Fields accepted when recording diagnosis/work details.
WORK_FIELDS = (
    "diagnosis",
    "work_performed",
    "repair_cost",
    "repair_result",
    "repair_date",
    "notes",
)

#: Fields accepted when completing a maintenance request.
COMPLETE_FIELDS = (
    "diagnosis",
    "work_performed",
    "repair_cost",
    "repair_result",
    "repair_date",
    "completed_at",
    "notes",
)

#: Fields accepted when cancelling a maintenance request.
CANCEL_FIELDS = ("cancelled_at", "notes")

#: Fields accepted in history/search filters.
HISTORY_FILTER_FIELDS = (
    "equipment_id",
    "status",
    "priority",
    "category",
    "technician_id",
    "requested_by_employee_id",
    "date_from",
    "date_to",
)


def utc_now_text() -> str:
    """Return the current UTC time in the project's stored text format."""
    return datetime.now(timezone.utc).strftime(DATETIME_FORMAT)


def validate_new_maintenance_request(data: dict) -> dict:
    """Check a new maintenance request and return normalized values.

    Required input: ``equipment_id`` and ``description``. ``category``
    defaults to ``CORRECTIVE``, ``priority`` to ``MEDIUM``, ``reported_at``
    to the current UTC time; the requesting employee and notes are optional.
    """
    _ensure_dict(data, "Maintenance request data")
    _reject_status_field(data)
    _reject_unknown_fields(data, CREATE_FIELDS, "maintenance request")

    return {
        "equipment_id": _require_positive_id(data, "equipment_id"),
        "description": _require_text(data, "description"),
        "category": _optional_choice(
            data,
            "category",
            MaintenanceCategory,
            DEFAULT_MAINTENANCE_CATEGORY,
        ),
        "priority": _optional_choice(
            data,
            "priority",
            MaintenancePriority,
            DEFAULT_MAINTENANCE_PRIORITY,
        ),
        "requested_by_employee_id": _optional_positive_id(
            data, "requested_by_employee_id"
        ),
        "reported_at": _datetime_with_default(data, "reported_at"),
        "notes": _optional_text(data, "notes"),
    }


def validate_maintenance_update(data: dict) -> dict:
    """Check an edit to an OPEN maintenance request.

    Only descriptive fields may be changed; lifecycle status, equipment and
    timestamps stay under workflow control. Returns only the keys supplied
    by the caller, normalized.
    """
    _ensure_dict(data, "Maintenance update data")
    _reject_status_field(data)
    _reject_unknown_fields(data, UPDATE_FIELDS, "maintenance update")
    if not data:
        raise ValidationError("At least one maintenance field must be changed.")

    normalized: dict = {}
    if "description" in data:
        normalized["description"] = _require_text(data, "description")
    if "category" in data:
        normalized["category"] = _required_choice(
            data, "category", MaintenanceCategory
        )
    if "priority" in data:
        normalized["priority"] = _required_choice(
            data, "priority", MaintenancePriority
        )
    if "requested_by_employee_id" in data:
        normalized["requested_by_employee_id"] = _optional_positive_id(
            data, "requested_by_employee_id"
        )
    if "notes" in data:
        normalized["notes"] = _optional_text(data, "notes")
    return normalized


def validate_technician_assignment(
    request: MaintenanceRequest, data: dict
) -> dict:
    """Check technician assignment/reassignment data for one request."""
    _ensure_dict(data, "Technician assignment data")
    _reject_unknown_fields(data, TECHNICIAN_FIELDS, "technician assignment")

    assigned_at = _datetime_with_default(data, "assigned_at")
    if _earlier(assigned_at, request.reported_at):
        raise ValidationError(
            "assigned_at must not be before the maintenance request's "
            "reported_at."
        )
    if request.started_at is not None and _earlier(
        assigned_at, request.started_at
    ):
        raise ValidationError(
            "assigned_at must not be before the maintenance started_at "
            "when assigning a technician to work already in progress."
        )

    return {
        "technician_id": _require_positive_id(data, "technician_id"),
        "assigned_at": assigned_at,
        "notes": _optional_text(data, "notes"),
    }


def validate_start_maintenance(
    request: MaintenanceRequest, data: Optional[dict]
) -> dict:
    """Check the data for moving an OPEN request to IN_PROGRESS."""
    payload = {} if data is None else data
    _ensure_dict(payload, "Maintenance start data")
    _reject_unknown_fields(payload, START_FIELDS, "maintenance start")

    started_at = _datetime_with_default(payload, "started_at")
    if _earlier(started_at, request.reported_at):
        raise ValidationError(
            "started_at must not be before the maintenance request's "
            "reported_at."
        )
    return {
        "started_at": started_at,
        "notes": _optional_text(payload, "notes"),
    }


def validate_work_record(data: dict) -> dict:
    """Check diagnosis/work details recorded while maintenance is active.

    At least one actual work field (diagnosis, work_performed, repair_cost,
    repair_result or repair_date) must be present. ``notes`` alone is event
    commentary and is not enough for a work record.
    """
    _ensure_dict(data, "Maintenance work data")
    _reject_unknown_fields(data, WORK_FIELDS, "maintenance work")
    work_keys = (
        "diagnosis",
        "work_performed",
        "repair_cost",
        "repair_result",
        "repair_date",
    )
    if not any(field in data for field in work_keys):
        raise ValidationError(
            "At least one work detail is required: diagnosis, "
            "work_performed, repair_cost, repair_result or repair_date."
        )

    normalized: dict = {}
    for field in ("diagnosis", "work_performed", "repair_result"):
        if field in data:
            normalized[field] = _optional_text(data, field)
    if "repair_cost" in data:
        normalized["repair_cost"] = _optional_cost(data, "repair_cost")
    if "repair_date" in data:
        normalized["repair_date"] = _optional_date(data, "repair_date")
    if "notes" in data:
        normalized["notes"] = _optional_text(data, "notes")
    return normalized


def validate_complete_maintenance(
    request: MaintenanceRequest, data: Optional[dict]
) -> dict:
    """Check completion data and merge it with earlier work details.

    ``repair_result`` is required in the final record, either supplied now
    or recorded earlier while the request was IN_PROGRESS. ``completed_at``
    cannot precede ``started_at``. If no ``repair_date`` is supplied, the
    completion date is used.
    """
    payload = {} if data is None else data
    _ensure_dict(payload, "Maintenance completion data")
    _reject_unknown_fields(payload, COMPLETE_FIELDS, "maintenance completion")

    merged = {
        "diagnosis": request.diagnosis,
        "work_performed": request.work_performed,
        "repair_cost": request.repair_cost,
        "repair_result": request.repair_result,
        "repair_date": request.repair_date,
    }

    for field in ("diagnosis", "work_performed", "repair_result"):
        if field in payload:
            merged[field] = _optional_text(payload, field)
    if "repair_cost" in payload:
        merged["repair_cost"] = _optional_cost(payload, "repair_cost")
    if "repair_date" in payload:
        merged["repair_date"] = _optional_date(payload, "repair_date")

    completed_at = _datetime_with_default(payload, "completed_at")
    if request.started_at is not None and _earlier(
        completed_at, request.started_at
    ):
        raise ValidationError(
            "completed_at must not be before the maintenance started_at."
        )

    if merged["repair_result"] is None:
        raise ValidationError(
            "repair_result is required to complete the maintenance request."
        )

    if merged["repair_date"] is None:
        merged["repair_date"] = completed_at[:10]

    merged["completed_at"] = completed_at
    merged["notes"] = _optional_text(payload, "notes")
    return merged


def validate_cancel_maintenance(
    request: MaintenanceRequest, data: Optional[dict]
) -> dict:
    """Check cancellation data for an OPEN or IN_PROGRESS request."""
    payload = {} if data is None else data
    _ensure_dict(payload, "Maintenance cancellation data")
    _reject_unknown_fields(payload, CANCEL_FIELDS, "maintenance cancellation")

    cancelled_at = _datetime_with_default(payload, "cancelled_at")
    if _earlier(cancelled_at, request.reported_at):
        raise ValidationError(
            "cancelled_at must not be before the maintenance request's "
            "reported_at."
        )
    if request.started_at is not None and _earlier(
        cancelled_at, request.started_at
    ):
        raise ValidationError(
            "cancelled_at must not be before the maintenance started_at."
        )
    return {
        "cancelled_at": cancelled_at,
        "notes": _optional_text(payload, "notes"),
    }


def validate_history_filters(filters: Optional[dict]) -> dict:
    """Validate maintenance history/search filters and normalize them.

    Unknown keys are rejected so typos do not silently return unfiltered
    rows. ``date_from``/``date_to`` are inclusive calendar dates on
    ``reported_at``.
    """
    if filters is None:
        payload: dict = {}
    else:
        _ensure_dict(filters, "Maintenance history filters")
        payload = filters

    _reject_unknown_fields(payload, HISTORY_FILTER_FIELDS, "maintenance history")

    category = None
    if payload.get("category") is not None:
        category = _choice_value(
            payload.get("category"), "category", MaintenanceCategory
        )
    status = None
    if payload.get("status") is not None:
        status = _choice_value(
            payload.get("status"), "status", MaintenanceStatus
        )
    priority = None
    if payload.get("priority") is not None:
        priority = _choice_value(
            payload.get("priority"), "priority", MaintenancePriority
        )

    date_from = (
        _optional_date(payload, "date_from")
        if "date_from" in payload
        else None
    )
    date_to = (
        _optional_date(payload, "date_to") if "date_to" in payload else None
    )
    if date_from is not None and date_to is not None:
        if date.fromisoformat(date_from) > date.fromisoformat(date_to):
            raise ValidationError("date_from must not be after date_to.")

    return {
        "equipment_id": _optional_positive_id(payload, "equipment_id"),
        "status": status,
        "priority": priority,
        "category": category,
        "technician_id": _optional_positive_id(payload, "technician_id"),
        "requested_by_employee_id": _optional_positive_id(
            payload, "requested_by_employee_id"
        ),
        "date_from": date_from,
        "date_to": date_to,
    }


def validate_maintenance_id(
    value: object, field_name: str = "maintenance_request_id"
) -> int:
    """Validate a public ID used in maintenance service methods."""
    return _positive_id(value, field_name)


# --- private helpers -----------------------------------------------------


def _ensure_dict(data: object, label: str) -> None:
    """Require a dictionary payload before any field access."""
    if not isinstance(data, dict):
        raise ValidationError(f"{label} must be given as a dict.")


def _reject_unknown_fields(
    data: dict, allowed_fields: tuple[str, ...], label: str
) -> None:
    """Reject typo/extra keys instead of silently ignoring them."""
    unknown = set(data) - set(allowed_fields)
    if unknown:
        names = ", ".join(sorted(unknown))
        raise ValidationError(f"Unknown field(s) for {label} data: {names}.")


def _reject_status_field(data: dict) -> None:
    """Explain why a caller cannot send ``status`` as plain input."""
    if "status" in data:
        raise ValidationError(
            "Maintenance status is controlled by the lifecycle workflow "
            "and cannot be set directly."
        )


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


def _require_positive_id(data: dict, field_name: str) -> int:
    """Read a required positive ID from a payload."""
    if field_name not in data or data.get(field_name) is None:
        raise ValidationError(f"{field_name} is required.")
    return _positive_id(data.get(field_name), field_name)


def _optional_positive_id(data: dict, field_name: str) -> Optional[int]:
    """Read an optional positive ID; missing/None/blank becomes ``None``."""
    if field_name not in data:
        return None
    value = data.get(field_name)
    if value is None:
        return None
    if isinstance(value, str) and not value.strip():
        return None
    return _positive_id(value, field_name)


def _require_text(data: dict, field_name: str) -> str:
    """Read a required non-blank text field."""
    text = _optional_text(data, field_name)
    if text is None:
        raise ValidationError(f"{field_name} is required and must not be empty.")
    return text


def _optional_text(data: dict, field_name: str) -> Optional[str]:
    """Trim an optional text value; empty text becomes ``None``."""
    value = data.get(field_name)
    if value is None:
        return None
    text = str(value).strip()
    return text if text else None


def _choice_value(
    raw_value: object, field_name: str, allowed: type[Enum]
) -> str:
    """Verify one value against an enum and return its stored text."""
    if isinstance(raw_value, allowed):
        return raw_value.value
    text = str(raw_value).strip()
    try:
        allowed(text)
    except ValueError:
        raise ValidationError(
            f"{field_name} must be one of: {_value_list(allowed)} "
            f"(got: {raw_value!r})."
        ) from None
    return text


def _required_choice(data: dict, field_name: str, allowed: type[Enum]) -> str:
    """Read a required choice field (for edits, not create defaults)."""
    raw_value = data.get(field_name)
    if raw_value is None:
        raise ValidationError(
            f"{field_name} is required and must be one of: "
            f"{_value_list(allowed)}."
        )
    return _choice_value(raw_value, field_name, allowed)


def _optional_choice(
    data: dict,
    field_name: str,
    allowed: type[Enum],
    default: str,
) -> str:
    """Read an optional choice field, falling back to ``default``."""
    raw_value = data.get(field_name)
    if raw_value is None:
        return default
    return _choice_value(raw_value, field_name, allowed)


def _value_list(allowed: type[Enum]) -> str:
    """Show allowed enum values for error messages."""
    return ", ".join(item.value for item in allowed)


def _optional_datetime_text(
    value: object, field_name: str
) -> Optional[str]:
    """Normalize one optional date/time value to naive UTC text."""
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
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed.strftime(DATETIME_FORMAT)


def _datetime_with_default(data: dict, field_name: str) -> str:
    """Read an optional date/time, defaulting to the current UTC time."""
    text = _optional_datetime_text(data.get(field_name), field_name)
    return text if text is not None else utc_now_text()


def _optional_date(data: dict, field_name: str) -> Optional[str]:
    """Read an optional calendar date in the central YYYY-MM-DD format."""
    value = data.get(field_name)
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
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


def _optional_cost(data: dict, field_name: str) -> Optional[float]:
    """Read an optional non-negative finite numeric cost."""
    value = data.get(field_name)
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValidationError(f"{field_name} must be a number (got: {value!r}).")
    if isinstance(value, (int, float)):
        number = float(value)
    else:
        text = str(value).strip()
        if not text:
            return None
        try:
            number = float(text)
        except (TypeError, ValueError):
            raise ValidationError(
                f"{field_name} must be a number (got: {value!r})."
            ) from None
    if not math.isfinite(number):
        raise ValidationError(f"{field_name} must be a finite number.")
    if number < 0:
        raise ValidationError(f"{field_name} must not be negative.")
    return number


def _earlier(first_text: str, second_text: Optional[str]) -> bool:
    """Return ``True`` when normalized timestamp ``first`` precedes ``second``."""
    if second_text is None:
        return False
    return datetime.fromisoformat(str(first_text)) < datetime.fromisoformat(
        str(second_text)
    )
