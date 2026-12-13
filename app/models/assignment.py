"""
Assignment domain model plus its fixed status and condition values.

An assignment is the historical record of "this employee received this
equipment item". The database stores the facts (dates and conditions);
the *status* is calculated from those facts, so it can never contradict
the stored dates.
"""

from dataclasses import dataclass
from datetime import date
from enum import Enum
from typing import Optional


class AssignmentStatus(Enum):
    """The three states an assignment can be in.

    The status is NOT stored in the database. It is derived from
    ``returned_at`` and ``expected_return_date``:

    - ``RETURNED``: the equipment came back (``returned_at`` is set).
    - ``OVERDUE``: still out, and the expected return date has passed.
    - ``ACTIVE``: still out and not overdue.
    """

    ACTIVE = "ACTIVE"
    OVERDUE = "OVERDUE"
    RETURNED = "RETURNED"


class EquipmentCondition(Enum):
    """The fixed condition values recorded at delivery and at return."""

    NEW = "NEW"
    GOOD = "GOOD"
    FAIR = "FAIR"
    POOR = "POOR"
    DAMAGED = "DAMAGED"


#: Condition assumed for legacy rows created before Phase 02 added the
#: condition column. New assignments must provide their condition.
DEFAULT_DELIVERY_CONDITION = EquipmentCondition.GOOD.value


@dataclass
class Assignment:
    """One assignment record.

    Required fields are listed first, exactly like the database columns
    that may not be NULL. ``id`` is filled in by the database.

    Attributes:
        equipment_id: ID of the assigned equipment item.
        employee_id: ID of the employee who received it.
        assigned_at: Start date/time, format ``YYYY-MM-DD HH:MM:SS``.
        condition_at_delivery: Condition when handed to the employee.
        expected_return_date: Optional planned return date.
        returned_at: Actual return date/time; ``None`` while active.
        condition_at_return: Condition when the item came back.
        notes: Notes written when the assignment was created.
        return_notes: Notes written when the item was returned.
    """

    equipment_id: int
    employee_id: int
    assigned_at: str
    condition_at_delivery: str

    expected_return_date: Optional[str] = None
    returned_at: Optional[str] = None
    condition_at_return: Optional[str] = None
    notes: Optional[str] = None
    return_notes: Optional[str] = None
    id: Optional[int] = None

    def get_status(self, today: Optional[date] = None) -> str:
        """Return the assignment status as one of the ``AssignmentStatus`` values.

        ``today`` is an optional parameter so tests (and reports for a
        specific date) do not depend on the real clock. When omitted, the
        current local date is used.
        """
        if self.returned_at is not None:
            return AssignmentStatus.RETURNED.value

        reference_day = today if today is not None else date.today()
        if self.expected_return_date is not None:
            expected_day = date.fromisoformat(self.expected_return_date[:10])
            if expected_day < reference_day:
                return AssignmentStatus.OVERDUE.value

        return AssignmentStatus.ACTIVE.value

    def is_overdue(self, today: Optional[date] = None) -> bool:
        """Return ``True`` only when the item is still out and late."""
        return self.get_status(today) == AssignmentStatus.OVERDUE.value


@dataclass
class AssignmentDetails:
    """An assignment together with the human-readable names around it.

    Repositories build this object from a JOIN over assignments,
    equipment and employees. The service layer returns it for history
    screens, so the caller does not have to perform extra lookups.
    """

    assignment: Assignment
    asset_code: str
    equipment_name: str
    employee_code: str
    employee_name: str

    @property
    def status(self) -> str:
        """Return the calculated status (ACTIVE, OVERDUE or RETURNED)."""
        return self.assignment.get_status()
