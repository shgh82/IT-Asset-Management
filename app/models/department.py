"""Department domain model plus the department status values.

The department name is the existing unique business identifier. Phase 04
adds an optional description, a lifecycle status and timestamps, but does
not introduce a second code column or an organisational hierarchy: the
project requirements do not need either.
"""

from dataclasses import dataclass
from enum import Enum
from typing import Optional


class DepartmentStatus(Enum):
    """The two lifecycle states of a department.

    ``ACTIVE`` departments can receive new employees and employee
    transfers. ``INACTIVE`` departments keep their history and their
    (inactive) employees, but cannot accept new members.
    """

    ACTIVE = "ACTIVE"
    INACTIVE = "INACTIVE"


#: Status used when a caller does not supply one. New departments are active.
DEFAULT_DEPARTMENT_STATUS = DepartmentStatus.ACTIVE.value


@dataclass
class Department:
    """One organisational unit of the company.

    Uniqueness of ``name`` is enforced by the database, not here.

    Attributes:
        name: Department name (unique across the organisation).
        description: Optional free-text description.
        status: One of the ``DepartmentStatus`` values.
        created_at: Creation timestamp text, ``None`` for legacy rows.
        updated_at: Last update timestamp text, ``None`` for legacy rows.
        id: Database ID, ``None`` until the row has been saved.
    """

    name: str
    description: Optional[str] = None
    status: str = DEFAULT_DEPARTMENT_STATUS
    created_at: Optional[str] = None
    updated_at: Optional[str] = None
    id: Optional[int] = None

    @property
    def is_active(self) -> bool:
        """Return ``True`` when the department may receive new employees."""
        return self.status == DepartmentStatus.ACTIVE.value
