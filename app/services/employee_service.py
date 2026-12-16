"""Business rules for Employee Management.

The service is the only place that decides:

- whether an employee code may be used,
- whether a department exists and is active enough to receive an employee,
- how the employee lifecycle changes (ACTIVE -> INACTIVE -> ACTIVE),
- when an employee may be physically deleted instead of deactivated,
- when several database reads/writes must share one transaction.

Repositories only read/write rows; validators only check input values.
Assignment and maintenance history is never modified here: deactivation
only changes the employee's status, and the foreign keys keep every
historical row valid.
"""

from dataclasses import replace
from typing import Optional

from app.core.database import Database
from app.core.exceptions import (
    DuplicateEmployeeCodeError,
    NotFoundError,
    ValidationError,
)
from app.models.department import Department, DepartmentStatus
from app.models.employee import Employee, EmployeeDetails, EmployeeStatus
from app.repositories.assignment_repository import AssignmentRepository
from app.repositories.department_repository import DepartmentRepository
from app.repositories.employee_repository import EmployeeRepository
from app.repositories.maintenance_repository import MaintenanceRepository
from app.validators.employee_validator import (
    validate_employee_filters,
    validate_employee_id,
    validate_employee_search_term,
    validate_employee_update,
    validate_new_employee,
)


class EmployeeService:
    """All employee workflows: create, read, search, update, lifecycle."""

    def __init__(
        self,
        database: Database,
        employee_repository: EmployeeRepository,
        department_repository: DepartmentRepository,
        assignment_repository: Optional[AssignmentRepository] = None,
        maintenance_repository: Optional[MaintenanceRepository] = None,
    ):
        """Store the dependencies this service works with.

        ``database`` is needed because employee creation, transfers and
        lifecycle changes must check other tables in the same transaction.
        The assignment and maintenance repositories default to normal
        instances, so callers that only manage employees can construct the
        service with three arguments.
        """
        self._database = database
        self._employees = employee_repository
        self._departments = department_repository
        self._assignments = assignment_repository or AssignmentRepository(
            database
        )
        self._maintenance = maintenance_repository or MaintenanceRepository(
            database
        )

    # ----------------------------------------------------------- create

    def create_employee(self, data: dict) -> Employee:
        """Register a new employee and return the stored record.

        Steps inside one transaction:

        1. validate the input;
        2. lock the department row and require an existing, ACTIVE
           department;
        3. reject a duplicate employee code;
        4. insert the employee.

        The department lock serializes this operation with department
        deactivation, so an employee can never be created into a department
        that is being switched off at the same moment.
        """
        normalized = validate_new_employee(data)

        with self._database.transaction() as connection:
            self._get_active_department(
                normalized["department_id"], connection
            )

            existing = self._employees.get_by_code(
                normalized["employee_code"], connection=connection
            )
            if existing is not None:
                raise ValidationError(
                    f"Employee code '{normalized['employee_code']}' "
                    f"already exists."
                )

            try:
                return self._employees.add(
                    Employee(**normalized), connection=connection
                )
            except DuplicateEmployeeCodeError as error:
                # The UNIQUE constraint is the final protection when two
                # requests pass the check above at the same time.
                raise ValidationError(
                    f"Employee code '{normalized['employee_code']}' "
                    f"already exists."
                ) from error

    # ------------------------------------------------------------- read

    def get_employee(self, employee_id: int) -> Employee:
        """Return one employee; raise ``NotFoundError`` if missing."""
        valid_id = validate_employee_id(employee_id)
        return self._get_existing_employee(valid_id)

    def list_employees(self) -> list[EmployeeDetails]:
        """Return every employee with the department name, by code."""
        return self._employees.list_details()

    def get_employees_by_department(
        self, department_id: int, status: Optional[str] = None
    ) -> list[EmployeeDetails]:
        """Return every employee of one department, optionally by status."""
        filters = validate_employee_filters(
            department_id=department_id, status=status
        )
        self._get_existing_department(filters["department_id"])
        return self._employees.list_details(
            department_id=filters["department_id"],
            status=filters["status"],
        )

    def list_active_employees(self) -> list[EmployeeDetails]:
        """Return every ACTIVE employee with the department name."""
        return self._employees.list_details(
            status=EmployeeStatus.ACTIVE.value
        )

    def list_inactive_employees(self) -> list[EmployeeDetails]:
        """Return every INACTIVE employee with the department name."""
        return self._employees.list_details(
            status=EmployeeStatus.INACTIVE.value
        )

    def search_employees(self, term: str) -> list[EmployeeDetails]:
        """Search employees by employee code or full name (partial match)."""
        text = validate_employee_search_term(term)
        return self._employees.list_details(search_term=text)

    def filter_employees(
        self,
        department_id: Optional[int] = None,
        status: Optional[str] = None,
    ) -> list[EmployeeDetails]:
        """Filter employees by department and/or employment status."""
        filters = validate_employee_filters(
            department_id=department_id, status=status
        )
        if filters["department_id"] is not None:
            self._get_existing_department(filters["department_id"])
        return self._employees.list_details(
            department_id=filters["department_id"],
            status=filters["status"],
        )

    # ----------------------------------------------------------- update

    def update_employee(self, employee_id: int, changes: dict) -> Employee:
        """Update descriptive fields or transfer an employee.

        The result of "existing record + changes" is validated as a whole,
        and the target department must exist and be ACTIVE. Status changes
        are rejected by the validator; use the lifecycle methods below.
        """
        valid_id = validate_employee_id(employee_id)
        normalized = validate_employee_update(changes)

        with self._database.transaction() as connection:
            employee = self._get_existing_employee(
                valid_id, connection=connection, for_update=True
            )

            if (
                "department_id" in normalized
                and normalized["department_id"] != employee.department_id
            ):
                self._get_active_department(
                    normalized["department_id"], connection
                )

            if (
                "employee_code" in normalized
                and normalized["employee_code"] != employee.employee_code
            ):
                other = self._employees.get_by_code(
                    normalized["employee_code"], connection=connection
                )
                if other is not None and other.id != employee.id:
                    raise ValidationError(
                        f"Employee code '{normalized['employee_code']}' "
                        f"already exists."
                    )

            updated = replace(employee, **normalized)
            try:
                return self._employees.update(
                    updated, connection=connection
                )
            except DuplicateEmployeeCodeError as error:
                raise ValidationError(
                    f"Employee code '{updated.employee_code}' already exists."
                ) from error

    # --------------------------------------------------------- lifecycle

    def deactivate_employee(self, employee_id: int) -> Employee:
        """Move an employee to INACTIVE without deleting any history.

        Deactivation is refused while the employee still holds equipment
        or is the current technician on an OPEN/IN_PROGRESS maintenance
        request. Those are active responsibilities; the equipment must be
        returned and the repair work reassigned or closed first. Historical
        assignments and maintenance events are never changed.
        """
        valid_id = validate_employee_id(employee_id)

        with self._database.transaction() as connection:
            employee = self._get_existing_employee(
                valid_id, connection=connection, for_update=True
            )
            if employee.status == EmployeeStatus.INACTIVE.value:
                raise ValidationError(
                    f"Employee '{employee.employee_code}' is already "
                    f"INACTIVE."
                )

            active_assignments = self._assignments.count_active_for_employee(
                employee.id, connection=connection
            )
            if active_assignments > 0:
                raise ValidationError(
                    f"Employee '{employee.employee_code}' still holds "
                    f"{active_assignments} equipment item(s). Return the "
                    f"equipment before deactivating the employee."
                )

            active_work = self._maintenance.count_active_for_technician(
                employee.id, connection=connection
            )
            if active_work > 0:
                raise ValidationError(
                    f"Employee '{employee.employee_code}' is the technician "
                    f"on {active_work} active maintenance request(s). "
                    f"Reassign or close that work before deactivating the "
                    f"employee."
                )

            updated = replace(
                employee, status=EmployeeStatus.INACTIVE.value
            )
            return self._employees.update(
                updated, connection=connection
            )

    def reactivate_employee(self, employee_id: int) -> Employee:
        """Move an INACTIVE employee back to ACTIVE.

        Reactivation restores eligibility for new assignments and
        technician work. The employee's department must still be ACTIVE;
        if the department was deactivated, the employee must be transferred
        first.
        """
        valid_id = validate_employee_id(employee_id)

        with self._database.transaction() as connection:
            employee = self._get_existing_employee(
                valid_id, connection=connection, for_update=True
            )
            if employee.status == EmployeeStatus.ACTIVE.value:
                raise ValidationError(
                    f"Employee '{employee.employee_code}' is already ACTIVE."
                )

            self._get_active_department(
                employee.department_id, connection
            )

            updated = replace(employee, status=EmployeeStatus.ACTIVE.value)
            return self._employees.update(
                updated, connection=connection
            )

    def delete_employee(self, employee_id: int) -> bool:
        """Physically delete an employee only when no history refers to them.

        Employees who ever received equipment or appeared in maintenance
        records must be deactivated instead. This preserves assignment and
        maintenance history exactly as Phase 02 and Phase 03 require.
        """
        valid_id = validate_employee_id(employee_id)

        with self._database.transaction() as connection:
            employee = self._get_existing_employee(
                valid_id, connection=connection, for_update=True
            )

            assignment_count = self._assignments.count_by_employee(
                employee.id, connection=connection
            )
            maintenance_count = (
                self._maintenance.count_references_by_employee(
                    employee.id, connection=connection
                )
            )
            if assignment_count > 0 or maintenance_count > 0:
                raise ValidationError(
                    f"Employee '{employee.employee_code}' cannot be deleted "
                    f"because assignment or maintenance history refers to "
                    f"them. Deactivate the employee instead."
                )

            return self._employees.delete(
                employee.id, connection=connection
            )

    # ------------------------------------------------- internal helpers

    def _get_existing_employee(
        self,
        employee_id: int,
        connection=None,
        for_update: bool = False,
    ) -> Employee:
        """Load one employee or raise ``NotFoundError``."""
        employee = self._employees.get(
            employee_id, connection=connection, for_update=for_update
        )
        if employee is None:
            raise NotFoundError(
                f"No employee with id {employee_id} exists."
            )
        return employee

    def _get_existing_department(
        self,
        department_id: int,
        connection=None,
        for_update: bool = False,
    ) -> Department:
        """Load one department or raise ``NotFoundError``."""
        department = self._departments.get(
            department_id, connection=connection, for_update=for_update
        )
        if department is None:
            raise NotFoundError(
                f"No department with id {department_id} exists."
            )
        return department

    def _get_active_department(
        self, department_id: int, connection=None
    ) -> Department:
        """Load a department and require it to be ACTIVE.

        The row is locked so a concurrent deactivation cannot slip between
        the check and the employee write.
        """
        department = self._get_existing_department(
            department_id, connection=connection, for_update=True
        )
        if department.status != DepartmentStatus.ACTIVE.value:
            raise ValidationError(
                f"Department '{department.name}' is INACTIVE and cannot "
                f"receive employees."
            )
        return department
