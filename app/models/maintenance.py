"""
Maintenance domain model plus its fixed status, priority and category values.

A maintenance request is the record of "this equipment item needs work".
The request stores the current lifecycle state and the current technician;
the append-only ``maintenance_events`` table stores the complete history of
what happened (creation, technician assignments, status changes and work
notes).

The four lifecycle states were already defined by the Phase 01 schema. Phase
03 implements the workflow around exactly those values instead of inventing
a second status set:

- ``OPEN``: the request exists and can still be reviewed/edited.
- ``IN_PROGRESS``: a technician is working on the item; the equipment is
  ``IN_REPAIR``.
- ``COMPLETED``: the work is finished and the item returned to service.
- ``CANCELLED``: the request was closed without completing the work.

``COMPLETED`` and ``CANCELLED`` are terminal. A terminal request is never
changed by the normal lifecycle operations; its history stays available.
"""

from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Optional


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


class MaintenanceCategory(Enum):
    """The fixed kinds of maintenance work.

    ``PREVENTIVE`` scheduled servicing, ``CORRECTIVE`` repair of a reported
    fault, ``EMERGENCY`` urgent work, ``INSPECTION`` checking without a known
    fault. New values belong here so the validator and the database CHECK
    constraint stay in sync automatically.
    """

    PREVENTIVE = "PREVENTIVE"
    CORRECTIVE = "CORRECTIVE"
    EMERGENCY = "EMERGENCY"
    INSPECTION = "INSPECTION"


class MaintenanceEventType(Enum):
    """The kinds of entries stored in the append-only history table."""

    CREATED = "CREATED"
    UPDATED = "UPDATED"
    TECHNICIAN_ASSIGNED = "TECHNICIAN_ASSIGNED"
    TECHNICIAN_REASSIGNED = "TECHNICIAN_REASSIGNED"
    STARTED = "STARTED"
    WORK_RECORDED = "WORK_RECORDED"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"


#: Request status applied when no status is given when the ticket is created.
DEFAULT_MAINTENANCE_STATUS = MaintenanceStatus.OPEN.value

#: Priority applied when none is given when the ticket is created.
DEFAULT_MAINTENANCE_PRIORITY = MaintenancePriority.MEDIUM.value

#: Category applied when none is given when the ticket is created.
DEFAULT_MAINTENANCE_CATEGORY = MaintenanceCategory.CORRECTIVE.value

#: Statuses that close a request. Ordinary lifecycle operations must refuse
#: to modify a request in one of these states.
TERMINAL_MAINTENANCE_STATUSES = (
    MaintenanceStatus.COMPLETED.value,
    MaintenanceStatus.CANCELLED.value,
)

#: The explicit lifecycle graph. Reading it is enough to answer "which
#: changes are legal?" without searching the service code.
ALLOWED_MAINTENANCE_TRANSITIONS = {
    MaintenanceStatus.OPEN.value: (
        MaintenanceStatus.IN_PROGRESS.value,
        MaintenanceStatus.CANCELLED.value,
    ),
    MaintenanceStatus.IN_PROGRESS.value: (
        MaintenanceStatus.COMPLETED.value,
        MaintenanceStatus.CANCELLED.value,
    ),
    MaintenanceStatus.COMPLETED.value: (),
    MaintenanceStatus.CANCELLED.value: (),
}


@dataclass
class MaintenanceRequest:
    """One maintenance request.

    Required fields are listed first, matching the database columns that may
    not be NULL. ``id`` is filled in by the database.

    Attributes:
        equipment_id: ID of the equipment item that needs work.
        description: What is wrong / what should be done.
        category: One of the ``MaintenanceCategory`` values.
        priority: One of the ``MaintenancePriority`` values.
        status: One of the ``MaintenanceStatus`` values.
        reported_at: Creation timestamp (UTC text).
        requested_by_employee_id: Optional employee who reported the issue.
        assigned_technician_id: Current technician, if one is assigned.
        technician_assigned_at: When the current technician was assigned.
        started_at: When the work actually started.
        completed_at: When the work was completed.
        cancelled_at: When the request was cancelled.
        diagnosis: Technician's diagnosis of the fault.
        work_performed: Description of the work carried out.
        repair_date: Legacy Phase 01 completion date text (kept in sync).
        repair_result: Completion result required by the completion step.
        repair_cost: Optional, never negative.
        notes: Free request notes.
    """

    equipment_id: int
    description: str
    category: str
    priority: str
    status: str
    reported_at: str

    requested_by_employee_id: Optional[int] = None
    assigned_technician_id: Optional[int] = None
    technician_assigned_at: Optional[str] = None
    started_at: Optional[str] = None
    completed_at: Optional[str] = None
    cancelled_at: Optional[str] = None
    diagnosis: Optional[str] = None
    work_performed: Optional[str] = None
    repair_date: Optional[str] = None
    repair_result: Optional[str] = None
    repair_cost: Optional[float] = None
    notes: Optional[str] = None

    id: Optional[int] = None

    @property
    def reference(self) -> Optional[str]:
        """Return a friendly unique reference such as ``MR-000042``.

        The primary key is the real unique identifier. This property only
        formats it for people (reports, error messages, the future UI), so
        no extra unique column has to be maintained.
        """
        if self.id is None:
            return None
        return f"MR-{self.id:06d}"

    @property
    def is_terminal(self) -> bool:
        """Return ``True`` for COMPLETED and CANCELLED requests."""
        return self.status in TERMINAL_MAINTENANCE_STATUSES

    def can_transition_to(self, target_status: str) -> bool:
        """Return ``True`` when the lifecycle graph allows this change."""
        return target_status in ALLOWED_MAINTENANCE_TRANSITIONS.get(
            self.status, ()
        )

    @property
    def duration_minutes(self) -> Optional[int]:
        """Return whole minutes between start and completion, if known.

        This is calculated from the stored timestamps, so it can never
        disagree with them. ``None`` means the work has not both started and
        finished (for example an OPEN or CANCELLED request).
        """
        if self.started_at is None or self.completed_at is None:
            return None

        started = datetime.fromisoformat(str(self.started_at))
        completed = datetime.fromisoformat(str(self.completed_at))
        seconds = (completed - started).total_seconds()
        if seconds < 0:
            return None
        return int(seconds // 60)


@dataclass
class MaintenanceEvent:
    """One append-only entry in a maintenance request's history.

    The repository only inserts and reads these rows. There is deliberately
    no update or delete method: history must remain trustworthy.
    """

    maintenance_request_id: int
    event_type: str
    occurred_at: str

    from_status: Optional[str] = None
    to_status: Optional[str] = None
    technician_id: Optional[int] = None
    notes: Optional[str] = None
    id: Optional[int] = None


@dataclass
class MaintenanceDetails:
    """A maintenance request together with the names around it.

    Repositories build this object from a JOIN over maintenance requests,
    equipment and the two employee references (requester and technician).
    The service returns it for history screens so the caller does not need
    extra lookups.
    """

    request: MaintenanceRequest
    asset_code: str
    equipment_name: str
    requester_code: Optional[str] = None
    requester_name: Optional[str] = None
    technician_code: Optional[str] = None
    technician_name: Optional[str] = None

    @property
    def reference(self) -> Optional[str]:
        """Return the request's friendly reference."""
        return self.request.reference
