"""Database access for maintenance requests and their append-only history.

The repository stores and retrieves rows. It does not decide whether a
lifecycle transition, technician assignment or equipment status change is
allowed — those business rules belong to ``MaintenanceService``.

Two database rules protect maintenance data even under concurrent requests:

- ``uq_active_maintenance_per_equipment`` is a partial unique index that
  allows only one OPEN or IN_PROGRESS request per equipment item;
- foreign keys use ``ON DELETE RESTRICT`` so requests and events cannot
  lose their equipment, employee or parent request.
"""

from datetime import date, datetime, time, timedelta
from typing import Mapping, Optional

from sqlalchemy import exists, func, insert, or_, select, update
from sqlalchemy.exc import IntegrityError

from app.core.database import (
    employees,
    equipment,
    maintenance_events,
    maintenance_requests,
)
from app.core.exceptions import (
    DatabaseError,
    DuplicateActiveMaintenanceError,
    NotFoundError,
)
from app.models.maintenance import (
    MaintenanceDetails,
    MaintenanceEvent,
    MaintenanceRequest,
    MaintenanceStatus,
)
from app.repositories.base import (
    BaseRepository,
    format_datetime,
    parse_datetime,
)

#: Name of the partial unique index protecting the "one active request per
#: equipment item" rule.
ACTIVE_MAINTENANCE_INDEX = "uq_active_maintenance_per_equipment"


def _is_active_maintenance_conflict(error: IntegrityError) -> bool:
    """Return ``True`` only for the partial unique active-request conflict.

    PostgreSQL exposes the violated index through ``error.orig.diag``.
    SQLite reports the column list in the message instead. Matching both
    shapes keeps translation precise: unrelated foreign-key or CHECK
    failures remain ordinary ``DatabaseError`` values.
    """
    diagnostics = getattr(error.orig, "diag", None)
    if (
        getattr(diagnostics, "constraint_name", None)
        == ACTIVE_MAINTENANCE_INDEX
    ):
        return True
    message = str(error.orig).lower()
    return (
        ACTIVE_MAINTENANCE_INDEX in message
        or "maintenance_requests.equipment_id" in message
    )


def _row_to_request(row: Mapping) -> MaintenanceRequest:
    """Turn one database row into a ``MaintenanceRequest`` model."""
    return MaintenanceRequest(
        id=row["id"],
        equipment_id=row["equipment_id"],
        description=row["description"],
        category=row["category"],
        priority=row["priority"],
        status=row["status"],
        reported_at=format_datetime(row["reported_at"]),
        requested_by_employee_id=row["requested_by_employee_id"],
        assigned_technician_id=row["assigned_technician_id"],
        technician_assigned_at=format_datetime(row["technician_assigned_at"]),
        started_at=format_datetime(row["started_at"]),
        completed_at=format_datetime(row["completed_at"]),
        cancelled_at=format_datetime(row["cancelled_at"]),
        diagnosis=row["diagnosis"],
        work_performed=row["work_performed"],
        repair_date=row["repair_date"],
        repair_result=row["repair_result"],
        repair_cost=row["repair_cost"],
        notes=row["notes"],
    )


def _row_to_event(row: Mapping) -> MaintenanceEvent:
    """Turn one database row into a ``MaintenanceEvent`` model."""
    return MaintenanceEvent(
        id=row["id"],
        maintenance_request_id=row["maintenance_request_id"],
        event_type=row["event_type"],
        from_status=row["from_status"],
        to_status=row["to_status"],
        technician_id=row["technician_id"],
        occurred_at=format_datetime(row["occurred_at"]),
        notes=row["notes"],
    )


def _row_to_details(row: Mapping) -> MaintenanceDetails:
    """Turn one joined row into a ``MaintenanceDetails`` object."""
    return MaintenanceDetails(
        request=_row_to_request(row),
        asset_code=row["asset_code"],
        equipment_name=row["equipment_name"],
        requester_code=row["requester_code"],
        requester_name=row["requester_name"],
        technician_code=row["technician_code"],
        technician_name=row["technician_name"],
    )


def _request_values(request: MaintenanceRequest) -> dict:
    """Return all writable columns of a new ``MaintenanceRequest``."""
    return {
        "equipment_id": request.equipment_id,
        "description": request.description,
        "category": request.category,
        "priority": request.priority,
        "status": request.status,
        "reported_at": parse_datetime(request.reported_at),
        "requested_by_employee_id": request.requested_by_employee_id,
        "assigned_technician_id": request.assigned_technician_id,
        "technician_assigned_at": parse_datetime(
            request.technician_assigned_at
        ),
        "started_at": parse_datetime(request.started_at),
        "completed_at": parse_datetime(request.completed_at),
        "cancelled_at": parse_datetime(request.cancelled_at),
        "diagnosis": request.diagnosis,
        "work_performed": request.work_performed,
        "repair_date": request.repair_date,
        "repair_result": request.repair_result,
        "repair_cost": request.repair_cost,
        "notes": request.notes,
    }


def _updatable_values(request: MaintenanceRequest) -> dict:
    """Return mutable columns; equipment_id/reported_at are immutable."""
    values = _request_values(request)
    values.pop("equipment_id")
    values.pop("reported_at")
    return values


def _event_values(event: MaintenanceEvent) -> dict:
    """Return writable columns of a new history event."""
    return {
        "maintenance_request_id": event.maintenance_request_id,
        "event_type": event.event_type,
        "from_status": event.from_status,
        "to_status": event.to_status,
        "technician_id": event.technician_id,
        "notes": event.notes,
        "occurred_at": parse_datetime(event.occurred_at),
    }


def _details_select():
    """Build the reusable SELECT joining requests with names."""
    requester = employees.alias("requester")
    technician = employees.alias("technician")
    return (
        select(
            maintenance_requests,
            equipment.c.asset_code,
            equipment.c.name.label("equipment_name"),
            requester.c.employee_code.label("requester_code"),
            requester.c.full_name.label("requester_name"),
            technician.c.employee_code.label("technician_code"),
            technician.c.full_name.label("technician_name"),
        )
        .select_from(
            maintenance_requests.join(
                equipment,
                maintenance_requests.c.equipment_id == equipment.c.id,
            )
            .outerjoin(
                requester,
                maintenance_requests.c.requested_by_employee_id
                == requester.c.id,
            )
            .outerjoin(
                technician,
                maintenance_requests.c.assigned_technician_id
                == technician.c.id,
            )
        )
    )


def _day_bounds(filters: dict) -> list:
    """Build SQL conditions for inclusive reported_at date bounds."""
    conditions = []
    if filters.get("date_from") is not None:
        start = datetime.combine(
            date.fromisoformat(filters["date_from"]), time.min
        )
        conditions.append(maintenance_requests.c.reported_at >= start)
    if filters.get("date_to") is not None:
        next_day = date.fromisoformat(filters["date_to"]) + timedelta(days=1)
        conditions.append(
            maintenance_requests.c.reported_at
            < datetime.combine(next_day, time.min)
        )
    return conditions


class MaintenanceRepository(BaseRepository):
    """Reads and writes maintenance request and history rows."""

    def add(
        self, request: MaintenanceRequest, connection=None
    ) -> MaintenanceRequest:
        """Insert one maintenance request and return the stored row.

        Raises ``DuplicateActiveMaintenanceError`` only when the partial
        unique active-request index is violated; other integrity failures
        become ``DatabaseError``.
        """
        with self._write_connection(connection) as active_connection:
            try:
                result = active_connection.execute(
                    insert(maintenance_requests).values(
                        **_request_values(request)
                    )
                )
            except IntegrityError as error:
                if _is_active_maintenance_conflict(error):
                    raise DuplicateActiveMaintenanceError(
                        "An active maintenance request for this equipment "
                        "already exists."
                    ) from error
                raise DatabaseError(
                    f"Maintenance request could not be stored. "
                    f"Rule broken: {error}"
                ) from error

            new_id = result.inserted_primary_key[0]
            stored = self.get(new_id, connection=active_connection)
            if stored is None:  # pragma: no cover - defensive guard
                raise DatabaseError(
                    f"Maintenance request {new_id} could not be read back."
                )
            return stored

    def get(
        self,
        request_id: int,
        connection=None,
        for_update: bool = False,
    ) -> Optional[MaintenanceRequest]:
        """Return one maintenance request by ID, or ``None``.

        ``for_update=True`` locks the row in PostgreSQL for the duration of
        the caller's transaction, preventing two lifecycle operations from
        changing the same request concurrently.
        """
        with self._read_connection(connection) as active_connection:
            statement = select(maintenance_requests).where(
                maintenance_requests.c.id == request_id
            )
            if for_update:
                statement = statement.with_for_update()
            row = active_connection.execute(statement).mappings().first()

        if row is None:
            return None
        return _row_to_request(row)

    def get_active_for_equipment(
        self,
        equipment_id: int,
        connection=None,
        for_update: bool = False,
    ) -> Optional[MaintenanceRequest]:
        """Return the OPEN or IN_PROGRESS request of an equipment item."""
        active_statuses = (
            MaintenanceStatus.OPEN.value,
            MaintenanceStatus.IN_PROGRESS.value,
        )
        with self._read_connection(connection) as active_connection:
            statement = (
                select(maintenance_requests)
                .where(
                    maintenance_requests.c.equipment_id == equipment_id,
                    maintenance_requests.c.status.in_(active_statuses),
                )
                .order_by(maintenance_requests.c.id.desc())
            )
            if for_update:
                statement = statement.with_for_update()
            row = active_connection.execute(statement).mappings().first()

        if row is None:
            return None
        return _row_to_request(row)

    def update(
        self, request: MaintenanceRequest, connection=None
    ) -> MaintenanceRequest:
        """Store mutable columns of an existing maintenance request."""
        if request.id is None:
            raise NotFoundError(
                "The maintenance request has not been stored yet."
            )

        with self._write_connection(connection) as active_connection:
            try:
                result = active_connection.execute(
                    update(maintenance_requests)
                    .where(maintenance_requests.c.id == request.id)
                    .values(**_updatable_values(request))
                )
            except IntegrityError as error:
                if _is_active_maintenance_conflict(error):
                    raise DuplicateActiveMaintenanceError(
                        "An active maintenance request for this equipment "
                        "already exists."
                    ) from error
                raise DatabaseError(
                    f"Maintenance request could not be updated. "
                    f"Rule broken: {error}"
                ) from error

            if result.rowcount == 0:
                raise NotFoundError(
                    f"No maintenance request with id {request.id} exists."
                )

            stored = self.get(request.id, connection=active_connection)
            if stored is None:  # pragma: no cover - defensive guard
                raise DatabaseError(
                    f"Maintenance request {request.id} could not be read back."
                )
            return stored

    def add_event(
        self, event: MaintenanceEvent, connection=None
    ) -> MaintenanceEvent:
        """Append one history event and return the stored row."""
        with self._write_connection(connection) as active_connection:
            try:
                result = active_connection.execute(
                    insert(maintenance_events).values(**_event_values(event))
                )
            except IntegrityError as error:
                raise DatabaseError(
                    f"Maintenance event could not be stored. "
                    f"Rule broken: {error}"
                ) from error

            event_id = result.inserted_primary_key[0]
            row = active_connection.execute(
                select(maintenance_events).where(
                    maintenance_events.c.id == event_id
                )
            ).mappings().one()
            return _row_to_event(row)

    def count_active_for_technician(
        self, technician_id: int, connection=None
    ) -> int:
        """Count OPEN/IN_PROGRESS requests currently assigned to a technician.

        The employee service uses this before deactivation: an employee
        responsible for active repair work must be reassigned or the
        request closed first.
        """
        active_statuses = (
            MaintenanceStatus.OPEN.value,
            MaintenanceStatus.IN_PROGRESS.value,
        )
        with self._read_connection(connection) as active_connection:
            return active_connection.execute(
                select(func.count())
                .select_from(maintenance_requests)
                .where(
                    maintenance_requests.c.assigned_technician_id
                    == technician_id,
                    maintenance_requests.c.status.in_(active_statuses),
                )
            ).scalar_one()

    def count_references_by_employee(
        self, employee_id: int, connection=None
    ) -> int:
        """Count maintenance rows that refer to one employee.

        Both the requesting-employee and technician roles count, and the
        append-only event history counts as well. A non-zero result means
        the employee must be deactivated instead of physically deleted.
        """
        with self._read_connection(connection) as active_connection:
            request_count = active_connection.execute(
                select(func.count())
                .select_from(maintenance_requests)
                .where(
                    or_(
                        maintenance_requests.c.requested_by_employee_id
                        == employee_id,
                        maintenance_requests.c.assigned_technician_id
                        == employee_id,
                    )
                )
            ).scalar_one()
            event_count = active_connection.execute(
                select(func.count())
                .select_from(maintenance_events)
                .where(maintenance_events.c.technician_id == employee_id)
            ).scalar_one()
        return request_count + event_count

    def list_events(
        self, request_id: int, connection=None
    ) -> list[MaintenanceEvent]:
        """Return the complete history of one request, oldest first."""
        statement = (
            select(maintenance_events)
            .where(maintenance_events.c.maintenance_request_id == request_id)
            .order_by(maintenance_events.c.id)
        )
        with self._read_connection(connection) as active_connection:
            rows = active_connection.execute(statement).mappings().all()
        return [_row_to_event(row) for row in rows]

    def get_details(
        self, request_id: int, connection=None
    ) -> Optional[MaintenanceDetails]:
        """Return one request with equipment/employee names, or ``None``."""
        statement = _details_select().where(
            maintenance_requests.c.id == request_id
        )
        with self._read_connection(connection) as active_connection:
            row = active_connection.execute(statement).mappings().first()
        if row is None:
            return None
        return _row_to_details(row)

    def list_details(
        self,
        filters: Optional[dict] = None,
        connection=None,
    ) -> list[MaintenanceDetails]:
        """Return maintenance history newest first, with optional filters.

        ``filters`` is expected to be normalized by the validator. Supported
        keys: equipment_id, status, priority, category, technician_id,
        requested_by_employee_id, date_from and date_to.
        """
        active_filters = filters or {}
        statement = _details_select()

        conditions = []
        if active_filters.get("equipment_id") is not None:
            conditions.append(
                maintenance_requests.c.equipment_id
                == active_filters["equipment_id"]
            )
        if active_filters.get("status") is not None:
            conditions.append(
                maintenance_requests.c.status == active_filters["status"]
            )
        if active_filters.get("priority") is not None:
            conditions.append(
                maintenance_requests.c.priority
                == active_filters["priority"]
            )
        if active_filters.get("category") is not None:
            conditions.append(
                maintenance_requests.c.category
                == active_filters["category"]
            )
        if active_filters.get("technician_id") is not None:
            technician_id = active_filters["technician_id"]
            # A technician's history includes requests they currently hold
            # and requests they were reassigned away from (still recorded in
            # the append-only event history).
            technician_event = exists().where(
                maintenance_events.c.maintenance_request_id
                == maintenance_requests.c.id,
                maintenance_events.c.technician_id == technician_id,
            )
            conditions.append(
                or_(
                    maintenance_requests.c.assigned_technician_id
                    == technician_id,
                    technician_event,
                )
            )
        if active_filters.get("requested_by_employee_id") is not None:
            conditions.append(
                maintenance_requests.c.requested_by_employee_id
                == active_filters["requested_by_employee_id"]
            )
        conditions.extend(_day_bounds(active_filters))

        if conditions:
            statement = statement.where(*conditions)
        statement = statement.order_by(
            maintenance_requests.c.reported_at.desc(),
            maintenance_requests.c.id.desc(),
        )

        with self._read_connection(connection) as active_connection:
            rows = active_connection.execute(statement).mappings().all()
        return [_row_to_details(row) for row in rows]

    def list_by_equipment(
        self, equipment_id: int, connection=None
    ) -> list[MaintenanceDetails]:
        """Return the complete maintenance history of one equipment item."""
        return self.list_details(
            {"equipment_id": equipment_id}, connection=connection
        )

    def list_by_technician(
        self, technician_id: int, connection=None
    ) -> list[MaintenanceDetails]:
        """Return every request ever assigned to one technician."""
        return self.list_details(
            {"technician_id": technician_id}, connection=connection
        )
