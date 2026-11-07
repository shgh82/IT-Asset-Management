"""
Input validation rules for equipment data.

This module is the ONE place that decides whether equipment data is
acceptable. Services call it before every write, the database adds its own
constraints as a second safety net, and both read their fixed values from
the same enums — so the real source of truth stays unique.

Every rule failure raises ``ValidationError`` with a message that is meant
to be shown to a user.
"""

from datetime import datetime
from enum import Enum
from typing import Optional

from app.core.config import DATE_FORMAT
from app.core.exceptions import ValidationError
from app.models.equipment import (
    DEFAULT_EQUIPMENT_STATUS,
    EquipmentCategory,
    EquipmentStatus,
)

#: Fields that must be present and non-empty for a new equipment item.
REQUIRED_FIELDS = ("asset_code", "name", "category", "purchase_date")

#: Fields that a caller MAY omit; they are stored as NULL.
#: ``status`` is optional too, but it falls back to a defined default
#: status instead of being stored empty.
OPTIONAL_FIELDS = (
    "brand",
    "model",
    "serial_number",
    "purchase_price",
    "warranty_expiry",
    "location",
)

#: All fields a complete equipment record consists of.
EQUIPMENT_FIELDS = REQUIRED_FIELDS + OPTIONAL_FIELDS + ("status",)


def validate_equipment_data(data: dict) -> dict:
    """Check a complete equipment record and return it in normal form.

    "Normal form" means the same shape for every caller:

    - text fields without surrounding spaces (``"  LT-1 "`` → ``"LT-1"``),
    - empty optional texts replaced by ``None``,
    - ``purchase_price`` converted to ``float``,
    - dates verified against the central date format,
    - the fixed value sets from the models package enforced.

    Input:  a dictionary whose keys are equipment field names.
    Output: a *new* dictionary with all equipment fields, cleaned.
    Raises: ``ValidationError`` for the first broken rule found.
    """
    if not isinstance(data, dict):
        raise ValidationError("Equipment data must be given as a dict.")

    unknown_fields = set(data) - set(EQUIPMENT_FIELDS)
    if unknown_fields:
        unknown_list = ", ".join(sorted(unknown_fields))
        raise ValidationError(
            f"Unknown field(s) for equipment data: {unknown_list}."
        )

    normalized: dict = {}

    # 1) Required text fields — empty or whitespace-only is not allowed.
    for field in ("asset_code", "name"):
        normalized[field] = _require_text(data, field)

    # 2) Optional text fields — empty strings simply mean "unknown".
    for field in ("brand", "model", "serial_number", "location"):
        normalized[field] = _optional_text(data, field)

    # 3) Fixed value sets: category and status must match the enums.
    normalized["category"] = _require_choice(
        data, "category", EquipmentCategory
    )
    raw_status = data.get("status")
    if raw_status is None:
        # A missing status is a valid way to say "use the default".
        raw_status = DEFAULT_EQUIPMENT_STATUS
    normalized["status"] = _check_choice_value(
        raw_status, "status", EquipmentStatus
    )

    # 4) Dates must exist (purchase) and follow the central format.
    purchase_date = _require_date(data, "purchase_date")
    warranty_expiry = _optional_date(data, "warranty_expiry")

    # Cross-field rule: a warranty can never end before it starts.
    if warranty_expiry is not None:
        purchase_day = datetime.strptime(purchase_date, DATE_FORMAT)
        warranty_day = datetime.strptime(warranty_expiry, DATE_FORMAT)
        if warranty_day < purchase_day:
            raise ValidationError(
                "warranty_expiry must not be before purchase_date."
            )
    normalized["purchase_date"] = purchase_date
    normalized["warranty_expiry"] = warranty_expiry

    # 5) The price must be a number and never negative.
    normalized["purchase_price"] = _optional_price(data, "purchase_price")

    return normalized


def validate_equipment_filters(
    category: Optional[str],
    status: Optional[str],
) -> dict:
    """Check filter criteria for listing equipment.

    Input:  the raw category/status values of a filter request.
    Output: ``{"category": <str or None>, "status": <str or None>}``.
    Raises: ``ValidationError`` when a value is unknown or both are
            empty (a filter without any criterion is a mistake).
    """
    if category is None and status is None:
        raise ValidationError(
            "At least one filter (category or status) must be given."
        )
    return {
        "category": _check_choice_value(category, "category", EquipmentCategory)
        if category is not None
        else None,
        "status": _check_choice_value(status, "status", EquipmentStatus)
        if status is not None
        else None,
    }


# --- private helpers: one small checking rule each -----------------------


def _require_text(data: dict, field_name: str) -> str:
    """Read a required text field: must exist and not be blank."""
    text = _optional_text(data, field_name)
    if text is None:
        raise ValidationError(f"{field_name} is required and must not be empty.")
    return text


def _optional_text(data: dict, field_name: str) -> Optional[str]:
    """Read an optional text field: trim spaces, map empty to None."""
    value = data.get(field_name)
    if value is None:
        return None
    text = str(value).strip()
    return text if text else None


def _require_choice(
    data: dict, field_name: str, allowed: type[Enum]
) -> str:
    """Read a required field whose value must be one of the fixed values."""
    raw_value = data.get(field_name)
    if raw_value is None:
        raise ValidationError(
            f"{field_name} is required and must be one of: "
            f"{_value_list(allowed)}."
        )
    return _check_choice_value(raw_value, field_name, allowed)


def _check_choice_value(
    raw_value: object, field_name: str, allowed: type[Enum]
) -> str:
    """Verify one value against the allowed enum and return it unchanged."""
    if raw_value is None:
        raise ValidationError(
            f"{field_name} is required and must be one of: {_value_list(allowed)}."
        )
    try:
        allowed(raw_value)  # enum lookup: succeeds only for valid values
    except ValueError:
        raise ValidationError(
            f"{field_name} must be one of: {_value_list(allowed)} "
            f"(got: {raw_value!r})."
        ) from None
    return raw_value


def _require_date(data: dict, field_name: str) -> str:
    """Read a required date field and verify the central date format."""
    text = _optional_text(data, field_name)
    if text is None:
        raise ValidationError(f"{field_name} is required and must not be empty.")
    return _validated_date_text(text, field_name)


def _optional_date(data: dict, field_name: str) -> Optional[str]:
    """Read an optional date field; an empty value simply means unknown."""
    text = _optional_text(data, field_name)
    if text is None:
        return None
    return _validated_date_text(text, field_name)


def _validated_date_text(text: str, field_name: str) -> str:
    """Check that ``text`` is a real date and return it unchanged.

    Storing the string works because the central format (YYYY-MM-DD) sorts
    the same way the dates do — but parsing it is the real proof that the
    value makes sense (``2024-13-40`` is caught here).
    """
    try:
        datetime.strptime(text, DATE_FORMAT)
    except ValueError:
        raise ValidationError(
            f"{field_name} must be a date in the format YYYY-MM-DD "
            f"(got: {text!r})."
        ) from None
    return text


def _optional_price(data: dict, field_name: str) -> Optional[float]:
    """Read an optional price; accept numbers or numeric strings."""
    value = data.get(field_name)
    if value is None:
        return None

    # Numbers pass straight on; strings and everything else must convert.
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        text = str(value).strip()
        if not text:
            return None
        value = text
    try:
        price = float(value)
    except (TypeError, ValueError):
        raise ValidationError(
            f"{field_name} must be a number (got: {value!r})."
        ) from None

    if price < 0:
        raise ValidationError(f"{field_name} must not be negative.")
    return price


def _value_list(allowed: type[Enum]) -> str:
    """Show the allowed values in error messages, e.g. 'A, B, C'."""
    return ", ".join(item.value for item in allowed)
