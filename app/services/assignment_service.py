"""
Business rules for the Assignment Management module.

The service is the only place that decides:

- whether equipment may be assigned (status, existing open assignment),
- whether the employee and equipment exist,
- how the assignment lifecycle changes (assign → active/overdue → returned),
- when several database writes must succeed together.

Repositories only read/write rows; validators only check input values.
"""

from dataclasses import replace
from typing import Optional

from app.core.database import Database
from app.core.exceptions import (
    DuplicateActiveAssignmentError,
    NotFoundError,
    ValidationError,
)
from app.models.assignment import Assignment, AssignmentDetails
from app.models.employee import EmployeeStatus
from app.models.equipment import Equipment, EquipmentStatus
from app.repositories.assignment_repository import AssignmentRepository
from app.repositories.employee_repository import EmployeeRepository
from app.repositories.equipment_repository import EquipmentRepository
from app.validators.assignment_validator import (
    validate_assignment_id,
    validate_new_assignment,
    validate_report_date,
    validate_return_data,
)


class AssignmentService:
    """All assignment workflows: assign, return, history and overdue lists."""

    def __init__(
        self,
        database: Database,
        assignment_repository: AssignmentRepository,
        equipment_repository: EquipmentRepository,
        employee_repository: EmployeeRepository,
    ):
        """Store the dependencies this service works with.

        ``database`` is needed because assigning and returning each touch
        two tables and must run inside one transaction.
        """
        self._database = database
        self._assignments = assignment_repository
        self._equipment = equipment_repository
        self._employees = employee_repository

    # ------------------------------------------------------- assign

    def assign_equipment(self, data: dict) -> Assignment:
        """Assign one available equipment item to one employee.

        Steps inside a single transaction:

        1. validate the input dictionary;
        2. lock the equipment row (PostgreSQL) and verify it exists;
        3. lock the employee row and require an ACTIVE employee;
        4. check equipment availability and that no open assignment exists;
        5. insert the assignment and mark the equipment ASSIGNED.

        Locks are always taken equipment first, then employee. This matches
        the maintenance workflow's equipment-first lock order and prevents a
        deadlock when assigning and creating maintenance for the same item
        at the same time.

        If any step fails, the transaction is rolled back, so an
        assignment record can never exist without the matching equipment
        status (and vice versa).
        """
        normalized = validate_new_assignment(data)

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

            # Lock the employee row so a concurrent deactivation cannot
            # happen between the ACTIVE check and the assignment insert.
            employee = self._employees.get(
                normalized["employee_id"],
                connection=connection,
                for_update=True,
            )
            if employee is None:
                raise NotFoundError(
                    f"No employee with id {normalized['employee_id']} exists."
                )
            if employee.status != EmployeeStatus.ACTIVE.value:
                raise ValidationError(
                    f"Employee '{employee.employee_code}' is inactive and "
                    f"cannot receive new equipment assignments."
                )

            self._check_equipment_is_available(equipment_item)

            active_assignment = self._assignments.get_active_for_equipment(
                equipment_item.id, connection=connection
            )
            if active_assignment is not None:
                raise ValidationError(
                    f"Equipment '{equipment_item.asset_code}' is already "
                    f"assigned (assignment #{active_assignment.id})."
                )

            new_assignment = Assignment(
                equipment_id=equipment_item.id,
                employee_id=employee.id,
                assigned_at=normalized["assigned_at"],
                condition_at_delivery=normalized["condition_at_delivery"],
                expected_return_date=normalized["expected_return_date"],
                notes=normalized["notes"],
            )

            try:
                saved_assignment = self._assignments.add(
                    new_assignment, connection=connection
                )
            except DuplicateActiveAssignmentError as error:
                # The partial unique index is the final protection against
                # two concurrent requests. Translate only that specific
                # conflict; foreign-key or CHECK failures must stay
                # visible as DatabaseError instead of being mislabelled.
                raise ValidationError(
                    f"Equipment '{equipment_item.asset_code}' is already "
                    f"assigned to an employee."
                ) from error

            updated_equipment = replace(
                equipment_item, status=EquipmentStatus.ASSIGNED.value
            )
            self._equipment.update(updated_equipment, connection=connection)

            return saved_assignment

    # ------------------------------------------------------- return

    def return_equipment(self, assignment_id: int, data: dict) -> Assignment:
        """Record the return of an assigned equipment item.

        The assignment row is locked, the return data is validated, the
        assignment gets its return date/condition, and the equipment
        becomes IN_STOCK again. All writes share one transaction, so a
        half-returned state is impossible.
        """
        valid_assignment_id = validate_assignment_id(assignment_id)

        with self._database.transaction() as connection:
            assignment = self._assignments.get(
                valid_assignment_id,
                connection=connection,
                for_update=True,
            )
            if assignment is None:
                raise NotFoundError(
                    f"No assignment with id {valid_assignment_id} exists."
                )
            if assignment.returned_at is not None:
                raise ValidationError(
                    f"Assignment #{assignment.id} was already returned on "
                    f"{assignment.returned_at}."
                )

            normalized = validate_return_data(assignment, data)

            equipment_item = self._equipment.get(
                assignment.equipment_id,
                connection=connection,
                for_update=True,
            )
            if equipment_item is None:
                raise NotFoundError(
                    f"No equipment item with id "
                    f"{assignment.equipment_id} exists."
                )
            if equipment_item.status != EquipmentStatus.ASSIGNED.value:
                raise ValidationError(
                    f"Equipment '{equipment_item.asset_code}' is not marked "
                    f"as assigned. Its status is "
                    f"{equipment_item.status}; refusing to create an "
                    f"inconsistent return."
                )

            updated_assignment = replace(
                assignment,
                returned_at=normalized["returned_at"],
                condition_at_return=normalized["condition_at_return"],
                return_notes=normalized["return_notes"],
            )
            saved_assignment = self._assignments.update_return(
                updated_assignment, connection=connection
            )

            updated_equipment = replace(
                equipment_item, status=EquipmentStatus.IN_STOCK.value
            )
            self._equipment.update(updated_equipment, connection=connection)

            return saved_assignment

    # ------------------------------------------------------- read

    def get_assignment(self, assignment_id: int) -> Assignment:
        """Return one assignment; raise ``NotFoundError`` if missing."""
        valid_id = validate_assignment_id(assignment_id)
        assignment = self._assignments.get(valid_id)
        if assignment is None:
            raise NotFoundError(f"No assignment with id {valid_id} exists.")
        return assignment

    def list_active_assignments(self) -> list[AssignmentDetails]:
        """Return every assignment that has not been returned yet."""
        return self._assignments.list_active()

    def get_active_assignment_for_equipment(
        self, equipment_id: int
    ) -> Optional[Assignment]:
        """Return the open assignment of an equipment item, if one exists."""
        valid_id = validate_assignment_id(equipment_id, "equipment_id")
        self._get_existing_equipment(valid_id)
        return self._assignments.get_active_for_equipment(valid_id)

    def list_all_assignments(self) -> list[AssignmentDetails]:
        """Return the complete assignment history, newest first."""
        return self._assignments.list_all_details()

    def get_equipment_history(
        self, equipment_id: int
    ) -> list[AssignmentDetails]:
        """Return who used one equipment item, newest assignment first."""
        valid_id = validate_assignment_id(equipment_id, "equipment_id")
        self._get_existing_equipment(valid_id)
        return self._assignments.list_by_equipment(valid_id)

    def get_employee_history(
        self, employee_id: int
    ) -> list[AssignmentDetails]:
        """Return everything one employee has received, newest first."""
        valid_id = validate_assignment_id(employee_id, "employee_id")
        self._get_existing_employee(valid_id)
        return self._assignments.list_by_employee(valid_id)

    def list_employee_active_assignments(
        self, employee_id: int
    ) -> list[AssignmentDetails]:
        """Return the equipment one employee currently holds."""
        valid_id = validate_assignment_id(employee_id, "employee_id")
        self._get_existing_employee(valid_id)
        return self._assignments.list_active_for_employee(valid_id)

    def list_overdue_assignments(
        self, today: Optional[object] = None
    ) -> list[AssignmentDetails]:
        """Return open assignments whose expected return date has passed.

        ``today`` is optional; tests and reports can pass a fixed date.
        """
        report_date = validate_report_date(today)
        return self._assignments.list_overdue(report_date)

    # ------------------------------------------------- internal helpers

    def _check_equipment_is_available(self, equipment_item: Equipment) -> None:
        """Raise a clear ``ValidationError`` when equipment is not assignable."""
        if equipment_item.status == EquipmentStatus.RETIRED.value:
            raise ValidationError(
                f"Equipment '{equipment_item.asset_code}' is retired and "
                f"cannot be assigned."
            )
        if equipment_item.status == EquipmentStatus.IN_REPAIR.value:
            raise ValidationError(
                f"Equipment '{equipment_item.asset_code}' is under "
                f"maintenance and cannot be assigned."
            )
        if equipment_item.status == EquipmentStatus.ASSIGNED.value:
            raise ValidationError(
                f"Equipment '{equipment_item.asset_code}' is already assigned."
            )
        if equipment_item.status != EquipmentStatus.IN_STOCK.value:
            raise ValidationError(
                f"Equipment '{equipment_item.asset_code}' is not available "
                f"(status: {equipment_item.status})."
            )

    def _get_existing_equipment(self, equipment_id: int) -> Equipment:
        """Load equipment or raise ``NotFoundError``."""
        equipment_item = self._equipment.get(equipment_id)
        if equipment_item is None:
            raise NotFoundError(
                f"No equipment item with id {equipment_id} exists."
            )
        return equipment_item

    def _get_existing_employee(self, employee_id: int):
        """Load an employee or raise ``NotFoundError``."""
        employee = self._employees.get(employee_id)
        if employee is None:
            raise NotFoundError(f"No employee with id {employee_id} exists.")
        return employee
