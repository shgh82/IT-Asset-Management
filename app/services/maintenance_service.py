"""Business rules for the Maintenance Management module.

The service is the only place that decides:

- whether equipment may enter maintenance (not retired, not assigned, no
  active assignment, no existing active maintenance request);
- how the request lifecycle changes (OPEN -> IN_PROGRESS -> COMPLETED, or
  OPEN/IN_PROGRESS -> CANCELLED — only the explicit transitions allowed by
  ``ALLOWED_MAINTENANCE_TRANSITIONS``);
- which employee is the requesting employee / assigned technician;
- how diagnosis, work, duration, cost and completion result are recorded;
- when several database writes must succeed or fail together.

Repositories only read/write rows; validators only check input values.
Every multi-table workflow runs in one transaction with row locks on
PostgreSQL, and the partial unique index
``uq_active_maintenance_per_equipment`` is the final concurrency guard.
"""

from dataclasses import replace
from typing import Optional

from app.core.database import Database
from app.core.exceptions import (
    DuplicateActiveMaintenanceError,
    NotFoundError,
    ValidationError,
)
from app.models.employee import EmployeeStatus
from app.models.equipment import Equipment, EquipmentStatus
from app.models.maintenance import (
    ALLOWED_MAINTENANCE_TRANSITIONS,
    MaintenanceDetails,
    MaintenanceEvent,
    MaintenanceEventType,
    MaintenanceRequest,
    MaintenanceStatus,
)
from app.repositories.assignment_repository import AssignmentRepository
from app.repositories.employee_repository import EmployeeRepository
from app.repositories.equipment_repository import EquipmentRepository
from app.repositories.maintenance_repository import MaintenanceRepository
from app.validators.maintenance_validator import (
    utc_now_text,
    validate_cancel_maintenance,
    validate_complete_maintenance,
    validate_history_filters,
    validate_maintenance_id,
    validate_maintenance_update,
    validate_new_maintenance_request,
    validate_start_maintenance,
    validate_technician_assignment,
    validate_work_record,
)


class MaintenanceService:
    """All maintenance workflows: create, edit, dispatch, work, finish."""

    def __init__(
        self,
        database: Database,
        maintenance_repository: MaintenanceRepository,
        equipment_repository: EquipmentRepository,
        employee_repository: EmployeeRepository,
        assignment_repository: Optional[AssignmentRepository] = None,
    ):
        """Store the dependencies this service works with.

        ``database`` is needed because creating, completing and cancelling a
        request also change the equipment row, and every transition also
        appends a history event; those writes must share one transaction.
        """
        self._database = database
        self._maintenance = maintenance_repository
        self._equipment = equipment_repository
        self._employees = employee_repository
        self._assignments = assignment_repository or AssignmentRepository(
            database
        )

    # -------------------------------------------------------- create/edit

    def create_maintenance_request(self, data: dict) -> MaintenanceRequest:
        """Register a maintenance request for one available equipment item.

        Steps inside one transaction:

        1. validate the input and lock the equipment row (PostgreSQL);
        2. verify the requesting employee exists (when supplied);
        3. reject retired, assigned or already-under-maintenance equipment
           and any active assignment record;
        4. insert the request and its CREATED history event;
        5. mark the equipment ``IN_REPAIR`` so the assignment workflow
           cannot assign it while maintenance is active.
        """
        normalized = validate_new_maintenance_request(data)

        with self._database.transaction() as connection:
            equipment_item = self._equipment.get(
                normalized["equipment_id"],
                connection=connection,
                for_update=True,
            )
            if equipment_item is None:
                raise NotFoundError(
                    f"No equipment item with id "
                    f"{normalized['equipment_id']} exists."
                )

            requester_id = normalized["requested_by_employee_id"]
            if requester_id is not None:
                self._get_existing_employee(
                    requester_id, connection, "requesting employee"
                )

            self._check_equipment_can_enter_maintenance(
                equipment_item, connection
            )

            active_request = self._maintenance.get_active_for_equipment(
                equipment_item.id, connection=connection
            )
            if active_request is not None:
                raise ValidationError(
                    f"Equipment '{equipment_item.asset_code}' already has "
                    f"an active maintenance request "
                    f"(#{active_request.id}, status "
                    f"{active_request.status})."
                )

            new_request = MaintenanceRequest(
                equipment_id=equipment_item.id,
                description=normalized["description"],
                category=normalized["category"],
                priority=normalized["priority"],
                status=MaintenanceStatus.OPEN.value,
                reported_at=normalized["reported_at"],
                requested_by_employee_id=requester_id,
                notes=normalized["notes"],
            )
            try:
                saved = self._maintenance.add(
                    new_request, connection=connection
                )
            except DuplicateActiveMaintenanceError as error:
                raise ValidationError(
                    f"Equipment '{equipment_item.asset_code}' already has "
                    f"an active maintenance request."
                ) from error

            self._append_event(
                connection,
                saved.id,
                MaintenanceEventType.CREATED.value,
                saved.reported_at,
                from_status=None,
                to_status=MaintenanceStatus.OPEN.value,
                notes="Maintenance request created.",
            )

            updated_equipment = replace(
                equipment_item, status=EquipmentStatus.IN_REPAIR.value
            )
            self._equipment.update(
                updated_equipment, connection=connection
            )

            return saved

    def update_maintenance_request(
        self, request_id: int, changes: dict
    ) -> MaintenanceRequest:
        """Edit descriptive fields of an OPEN maintenance request."""
        valid_id = validate_maintenance_id(request_id)
        normalized = validate_maintenance_update(changes)

        with self._database.transaction() as connection:
            request = self._get_existing_request(
                valid_id, connection=connection, for_update=True
            )
            if request.status != MaintenanceStatus.OPEN.value:
                if request.is_terminal:
                    raise ValidationError(
                        f"Maintenance request #{request.id} is "
                        f"{request.status} and cannot be changed."
                    )
                raise ValidationError(
                    f"Maintenance request #{request.id} is "
                    f"{request.status}; only OPEN requests can be edited. "
                    f"Use work-recording operations once work has started."
                )

            if (
                "requested_by_employee_id" in normalized
                and normalized["requested_by_employee_id"] is not None
            ):
                self._get_existing_employee(
                    normalized["requested_by_employee_id"],
                    connection,
                    "requesting employee",
                )

            updated = replace(request, **normalized)
            saved = self._maintenance.update(
                updated, connection=connection
            )

            changed_fields = ", ".join(sorted(normalized))
            self._append_event(
                connection,
                saved.id,
                MaintenanceEventType.UPDATED.value,
                utc_now_text(),
                technician_id=saved.assigned_technician_id,
                notes=f"Updated fields: {changed_fields}.",
            )
            return saved

    # ---------------------------------------------------------- technician

    def assign_technician(
        self, request_id: int, data: dict
    ) -> MaintenanceRequest:
        """Assign or reassign a technician on an active request.

        The current assignment is overwritten on the request row, while the
        append-only event history keeps every previous technician.
        """
        valid_id = validate_maintenance_id(request_id)

        with self._database.transaction() as connection:
            request = self._get_existing_request(
                valid_id, connection=connection, for_update=True
            )
            if request.is_terminal:
                raise ValidationError(
                    f"Maintenance request #{request.id} is {request.status} "
                    f"and cannot be assigned a technician."
                )

            normalized = validate_technician_assignment(request, data)
            technician_id = normalized["technician_id"]
            if request.assigned_technician_id == technician_id:
                raise ValidationError(
                    f"Technician #{technician_id} is already assigned to "
                    f"maintenance request #{request.id}."
                )

            # Lock the employee row so a concurrent deactivation cannot
            # happen between the ACTIVE check and the assignment update.
            technician = self._get_existing_employee(
                technician_id,
                connection,
                "technician",
                for_update=True,
            )
            if technician.status != EmployeeStatus.ACTIVE.value:
                raise ValidationError(
                    f"Employee '{technician.employee_code}' is inactive and "
                    f"cannot be assigned as a maintenance technician."
                )
            previous_technician_id = request.assigned_technician_id
            event_type = (
                MaintenanceEventType.TECHNICIAN_ASSIGNED.value
                if previous_technician_id is None
                else MaintenanceEventType.TECHNICIAN_REASSIGNED.value
            )

            updated = replace(
                request,
                assigned_technician_id=technician_id,
                technician_assigned_at=normalized["assigned_at"],
            )
            saved = self._maintenance.update(
                updated, connection=connection
            )

            if normalized["notes"] is not None:
                event_notes = normalized["notes"]
            elif previous_technician_id is None:
                event_notes = (
                    f"Assigned technician {technician.employee_code}."
                )
            else:
                event_notes = (
                    f"Reassigned from technician #{previous_technician_id} "
                    f"to {technician.employee_code}."
                )
            self._append_event(
                connection,
                saved.id,
                event_type,
                normalized["assigned_at"],
                technician_id=technician_id,
                notes=event_notes,
            )
            return saved

    def reassign_technician(
        self, request_id: int, data: dict
    ) -> MaintenanceRequest:
        """Explicit alias for reassigning a request's technician."""
        return self.assign_technician(request_id, data)

    # ----------------------------------------------------------- workflow

    def start_maintenance(
        self, request_id: int, data: Optional[dict] = None
    ) -> MaintenanceRequest:
        """Move one OPEN request to IN_PROGRESS.

        A technician must already be assigned. Equipment must be IN_REPAIR
        and have no active assignment.
        """
        valid_id = validate_maintenance_id(request_id)

        with self._database.transaction() as connection:
            request = self._get_existing_request(
                valid_id, connection=connection, for_update=True
            )
            self._ensure_transition(
                request, MaintenanceStatus.IN_PROGRESS.value
            )
            if request.assigned_technician_id is None:
                raise ValidationError(
                    f"Assign a technician to maintenance request "
                    f"#{request.id} before starting work."
                )

            normalized = validate_start_maintenance(request, data)

            equipment_item = self._get_existing_equipment(
                request.equipment_id, connection, for_update=True
            )
            self._check_equipment_is_under_maintenance(
                equipment_item, connection, request
            )

            updated = replace(
                request,
                status=MaintenanceStatus.IN_PROGRESS.value,
                started_at=normalized["started_at"],
            )
            saved = self._maintenance.update(
                updated, connection=connection
            )
            self._append_event(
                connection,
                saved.id,
                MaintenanceEventType.STARTED.value,
                normalized["started_at"],
                from_status=MaintenanceStatus.OPEN.value,
                to_status=MaintenanceStatus.IN_PROGRESS.value,
                technician_id=saved.assigned_technician_id,
                notes=normalized["notes"]
                or "Maintenance work started.",
            )
            return saved

    def record_work(
        self, request_id: int, data: dict
    ) -> MaintenanceRequest:
        """Record diagnosis/work details while a request is IN_PROGRESS."""
        valid_id = validate_maintenance_id(request_id)

        with self._database.transaction() as connection:
            request = self._get_existing_request(
                valid_id, connection=connection, for_update=True
            )
            if request.status != MaintenanceStatus.IN_PROGRESS.value:
                raise ValidationError(
                    f"Work can only be recorded while maintenance is "
                    f"IN_PROGRESS (request #{request.id} is "
                    f"{request.status})."
                )

            normalized = validate_work_record(data)
            event_notes = normalized.pop("notes", None)
            updated = replace(request, **normalized)
            saved = self._maintenance.update(
                updated, connection=connection
            )

            summary = event_notes or (
                "Recorded: " + ", ".join(sorted(normalized)) + "."
            )
            self._append_event(
                connection,
                saved.id,
                MaintenanceEventType.WORK_RECORDED.value,
                utc_now_text(),
                technician_id=saved.assigned_technician_id,
                notes=summary,
            )
            return saved

    def complete_maintenance(
        self, request_id: int, data: Optional[dict] = None
    ) -> MaintenanceRequest:
        """Move one IN_PROGRESS request to COMPLETED and free equipment."""
        valid_id = validate_maintenance_id(request_id)

        with self._database.transaction() as connection:
            request = self._get_existing_request(
                valid_id, connection=connection, for_update=True
            )
            self._ensure_transition(
                request, MaintenanceStatus.COMPLETED.value
            )

            normalized = validate_complete_maintenance(request, data)
            event_notes = normalized.pop("notes", None)

            equipment_item = self._get_existing_equipment(
                request.equipment_id, connection, for_update=True
            )
            self._check_equipment_is_under_maintenance(
                equipment_item, connection, request
            )

            updated = replace(
                request,
                status=MaintenanceStatus.COMPLETED.value,
                **normalized,
            )
            try:
                saved = self._maintenance.update(
                    updated, connection=connection
                )
            except DuplicateActiveMaintenanceError as error:
                raise ValidationError(
                    f"Maintenance request #{request.id} could not be "
                    f"completed because another active request exists for "
                    f"the equipment."
                ) from error

            self._append_event(
                connection,
                saved.id,
                MaintenanceEventType.COMPLETED.value,
                normalized["completed_at"],
                from_status=MaintenanceStatus.IN_PROGRESS.value,
                to_status=MaintenanceStatus.COMPLETED.value,
                technician_id=saved.assigned_technician_id,
                notes=event_notes or "Maintenance completed.",
            )

            self._equipment.update(
                replace(
                    equipment_item,
                    status=EquipmentStatus.IN_STOCK.value,
                ),
                connection=connection,
            )
            return saved

    def cancel_maintenance(
        self, request_id: int, data: Optional[dict] = None
    ) -> MaintenanceRequest:
        """Cancel an OPEN or IN_PROGRESS request and free equipment."""
        valid_id = validate_maintenance_id(request_id)

        with self._database.transaction() as connection:
            request = self._get_existing_request(
                valid_id, connection=connection, for_update=True
            )
            self._ensure_transition(
                request, MaintenanceStatus.CANCELLED.value
            )
            normalized = validate_cancel_maintenance(request, data)
            event_notes = normalized.pop("notes", None)
            previous_status = request.status

            equipment_item = self._get_existing_equipment(
                request.equipment_id, connection, for_update=True
            )
            self._check_equipment_is_under_maintenance(
                equipment_item, connection, request
            )

            updated = replace(
                request,
                status=MaintenanceStatus.CANCELLED.value,
                cancelled_at=normalized["cancelled_at"],
            )
            saved = self._maintenance.update(
                updated, connection=connection
            )

            self._append_event(
                connection,
                saved.id,
                MaintenanceEventType.CANCELLED.value,
                normalized["cancelled_at"],
                from_status=previous_status,
                to_status=MaintenanceStatus.CANCELLED.value,
                technician_id=saved.assigned_technician_id,
                notes=event_notes or "Maintenance cancelled.",
            )

            self._equipment.update(
                replace(
                    equipment_item,
                    status=EquipmentStatus.IN_STOCK.value,
                ),
                connection=connection,
            )
            return saved

    # --------------------------------------------------------------- read

    def get_maintenance_request(self, request_id: int) -> MaintenanceRequest:
        """Return one maintenance request; raise ``NotFoundError``."""
        valid_id = validate_maintenance_id(request_id)
        return self._get_existing_request(valid_id)

    def get_maintenance_details(self, request_id: int) -> MaintenanceDetails:
        """Return one request together with equipment/employee names."""
        valid_id = validate_maintenance_id(request_id)
        details = self._maintenance.get_details(valid_id)
        if details is None:
            raise NotFoundError(
                f"No maintenance request with id {valid_id} exists."
            )
        return details

    def get_maintenance_events(self, request_id: int) -> list[MaintenanceEvent]:
        """Return the append-only history of one maintenance request."""
        valid_id = validate_maintenance_id(request_id)
        self._get_existing_request(valid_id)
        return self._maintenance.list_events(valid_id)

    def get_active_maintenance_request_for_equipment(
        self, equipment_id: int
    ) -> Optional[MaintenanceRequest]:
        """Return the OPEN/IN_PROGRESS request of an equipment item, if any."""
        valid_id = validate_maintenance_id(equipment_id, "equipment_id")
        self._get_existing_equipment(valid_id)
        return self._maintenance.get_active_for_equipment(valid_id)

    def get_equipment_maintenance_history(
        self, equipment_id: int
    ) -> list[MaintenanceDetails]:
        """Return every maintenance request for one equipment item."""
        valid_id = validate_maintenance_id(equipment_id, "equipment_id")
        self._get_existing_equipment(valid_id)
        return self._maintenance.list_by_equipment(valid_id)

    def get_technician_maintenance_history(
        self, technician_id: int
    ) -> list[MaintenanceDetails]:
        """Return every maintenance request ever assigned to a technician."""
        valid_id = validate_maintenance_id(technician_id, "technician_id")
        self._get_existing_employee(valid_id, None, "technician")
        return self._maintenance.list_by_technician(valid_id)

    def list_maintenance_history(
        self, filters: Optional[dict] = None, **criteria
    ) -> list[MaintenanceDetails]:
        """Search maintenance history by equipment/date/status/priority/
        category/technician (and optionally requesting employee).

        ``filters`` is an optional dictionary; keyword criteria are merged
        for convenience. Unknown keys are rejected by the validator.
        """
        raw_filters: dict = {}
        if filters is not None:
            if not isinstance(filters, dict):
                raise ValidationError(
                    "Maintenance history filters must be given as a dict."
                )
            raw_filters.update(filters)
        if criteria:
            raw_filters.update(criteria)
        validated = validate_history_filters(raw_filters)
        return self._maintenance.list_details(validated)

    # ---------------------------------------------------- internal helpers

    def _get_existing_request(
        self,
        request_id: int,
        connection=None,
        for_update: bool = False,
    ) -> MaintenanceRequest:
        """Load one maintenance request or raise ``NotFoundError``."""
        request = self._maintenance.get(
            request_id, connection=connection, for_update=for_update
        )
        if request is None:
            raise NotFoundError(
                f"No maintenance request with id {request_id} exists."
            )
        return request

    def _get_existing_equipment(
        self,
        equipment_id: int,
        connection=None,
        for_update: bool = False,
    ) -> Equipment:
        """Load one equipment item or raise ``NotFoundError``."""
        equipment_item = self._equipment.get(
            equipment_id, connection=connection, for_update=for_update
        )
        if equipment_item is None:
            raise NotFoundError(
                f"No equipment item with id {equipment_id} exists."
            )
        return equipment_item

    def _get_existing_employee(
        self,
        employee_id: int,
        connection=None,
        description: str = "employee",
        for_update: bool = False,
    ):
        """Load one employee or raise ``NotFoundError``."""
        employee = self._employees.get(
            employee_id, connection=connection, for_update=for_update
        )
        if employee is None:
            raise NotFoundError(
                f"No {description} with id {employee_id} exists."
            )
        return employee

    def _check_equipment_can_enter_maintenance(
        self, equipment_item: Equipment, connection
    ) -> None:
        """Reject retired, assigned or already-maintained equipment."""
        code = equipment_item.asset_code
        if equipment_item.status == EquipmentStatus.RETIRED.value:
            raise ValidationError(
                f"Equipment '{code}' is retired and cannot enter "
                f"maintenance."
            )
        if equipment_item.status == EquipmentStatus.ASSIGNED.value:
            raise ValidationError(
                f"Equipment '{code}' is currently assigned. Return it "
                f"before creating a maintenance request."
            )
        self._ensure_no_active_assignment(equipment_item, connection)
        if equipment_item.status == EquipmentStatus.IN_REPAIR.value:
            raise ValidationError(
                f"Equipment '{code}' is already under maintenance."
            )
        if equipment_item.status != EquipmentStatus.IN_STOCK.value:
            raise ValidationError(
                f"Equipment '{code}' cannot enter maintenance "
                f"(status: {equipment_item.status})."
            )

    def _check_equipment_is_under_maintenance(
        self,
        equipment_item: Equipment,
        connection,
        request: MaintenanceRequest,
    ) -> None:
        """Refuse workflow changes when equipment status is inconsistent."""
        if equipment_item.status != EquipmentStatus.IN_REPAIR.value:
            raise ValidationError(
                f"Equipment '{equipment_item.asset_code}' is not marked "
                f"IN_REPAIR (status: {equipment_item.status}); refusing "
                f"to change maintenance request #{request.id} from an "
                f"inconsistent state."
            )
        self._ensure_no_active_assignment(equipment_item, connection)

    def _ensure_no_active_assignment(
        self, equipment_item: Equipment, connection
    ) -> None:
        """Reject maintenance while an active assignment record exists."""
        active_assignment = self._assignments.get_active_for_equipment(
            equipment_item.id, connection=connection
        )
        if active_assignment is not None:
            raise ValidationError(
                f"Equipment '{equipment_item.asset_code}' is actively "
                f"assigned (assignment #{active_assignment.id}); return "
                f"it before maintenance."
            )

    def _ensure_transition(
        self, request: MaintenanceRequest, target_status: str
    ) -> None:
        """Allow only transitions present in the explicit lifecycle graph."""
        if request.can_transition_to(target_status):
            return
        allowed = ALLOWED_MAINTENANCE_TRANSITIONS.get(request.status, ())
        allowed_text = (
            ", ".join(allowed) if allowed else "none (terminal status)"
        )
        raise ValidationError(
            f"Maintenance request #{request.id} cannot move from "
            f"{request.status} to {target_status}. Allowed next status(es): "
            f"{allowed_text}."
        )

    def _append_event(
        self,
        connection,
        request_id: int,
        event_type: str,
        occurred_at: str,
        *,
        from_status: Optional[str] = None,
        to_status: Optional[str] = None,
        technician_id: Optional[int] = None,
        notes: Optional[str] = None,
    ) -> MaintenanceEvent:
        """Append one history event in the caller's transaction."""
        event = MaintenanceEvent(
            maintenance_request_id=request_id,
            event_type=event_type,
            from_status=from_status,
            to_status=to_status,
            technician_id=technician_id,
            occurred_at=occurred_at,
            notes=notes,
        )
        return self._maintenance.add_event(event, connection=connection)
