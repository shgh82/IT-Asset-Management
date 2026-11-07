"""Fixed status and priority values for maintenance requests.

Milestone 01 does not implement maintenance workflows yet — only the
``maintenance_requests`` table exists in the schema. These enums are
already defined here because the schema needs the fixed values, and
later milestones will reuse exactly the same module.
"""

from enum import Enum


class MaintenanceStatus(Enum):
    """The fixed lifecycle states of a maintenance request."""

    OPEN = "OPEN"
    IN_PROGRESS = "IN_PROGRESS"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"


class MaintenancePriority(Enum):
    """The fixed urgency levels of a maintenance request."""

    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"


#: Request status applied when no status is given when the ticket is created.
DEFAULT_MAINTENANCE_STATUS = MaintenanceStatus.OPEN.value

#: Priority applied when none is given when the ticket is created.
DEFAULT_MAINTENANCE_PRIORITY = MaintenancePriority.MEDIUM.value
