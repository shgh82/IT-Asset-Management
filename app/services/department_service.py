"""Business rules for Department Management.

The service is the only place that decides:

- whether a department name may be used,
- whether a department may be deactivated (no ACTIVE employees),
- whether a department may be physically deleted (no employees at all),
- how the lifecycle changes (ACTIVE -> INACTIVE -> ACTIVE).

Repositories only read/write rows; validators only check input values.
Employee records and their assignment/maintenance history are never
deleted or rewritten here.
"""

from dataclasses import replace
from typing import Optional

from app.core.database import Database
from app.core.exceptions import (
    DuplicateDepartmentNameError,
    NotFoundError,
    ValidationError,
)
from app.models.department import Department, DepartmentStatus
from app.models.employee import EmployeeDetails, EmployeeStatus
from app.repositories.department_repository import DepartmentRepository
from app.repositories.employee_repository import EmployeeRepository
from app.validators.department_validator import (
    validate_department_filters,
    validate_department_id,
    validate_department_search_term,
    validate_department_update,
    validate_new_department,
)
from app.validators.employee_validator import validate_employee_filters


class DepartmentService:
    """All department workflows: create, read, search, update, lifecycle."""

    def __init__(
        self,
        database: Database,
        department_repository: DepartmentRepository,
        employee_repository: EmployeeRepository,
    ):
        """Store the dependencies this service works with.

        ``database`` is needed because deactivation and deletion must
        count employees and change the department in one transaction.
        """
        self._database = database
        self._departments = department_repository
        self._employees = employee_repository

    # ----------------------------------------------------------- create

    def create_department(self, data: dict) -> Department:
        """Register a new department and return the stored record."""
        normalized = validate_new_department(data)

        existing = self._departments.get_by_name(normalized["name"])
        if existing is not None:
            raise ValidationError(
                f"Department '{normalized['name']}' already exists."
            )

        try:
            return self._departments.add(Department(**normalized))
        except DuplicateDepartmentNameError as error:
            raise ValidationError(
                f"Department '{normalized['name']}' already exists."
            ) from error

    # ------------------------------------------------------------- read

    def get_department(self, department_id: int) -> Department:
        """Return one department; raise ``NotFoundError`` if missing."""
        valid_id = validate_department_id(department_id)
        return self._get_existing_department(valid_id)

    def list_departments(self) -> list[Department]:
        """Return every department, sorted by name."""
        return self._departments.list_all()

    def search_departments(self, term: str) -> list[Department]:
        """Search departments by name or description (partial match)."""
        text = validate_department_search_term(term)
        return self._departments.search_by_text(text)

    def filter_departments(self, status: str) -> list[Department]:
        """Return departments with one lifecycle status."""
        filters = validate_department_filters(status)
        return self._departments.filter_by_status(filters["status"])

    def list_employees(
        self, department_id: int, status: Optional[str] = None
    ) -> list[EmployeeDetails]:
        """Return the employees of one department, optionally by status."""
        filters = validate_employee_filters(
            department_id=department_id, status=status
        )
        self._get_existing_department(filters["department_id"])
        return self._employees.list_details(
            department_id=filters["department_id"],
            status=filters["status"],
        )

    # ----------------------------------------------------------- update

    def update_department(
        self, department_id: int, changes: dict
    ) -> Department:
        """Update the name and/or description of a department.

        Status changes are rejected by the validator; use the lifecycle
        methods below.
        """
        valid_id = validate_department_id(department_id)
        normalized = validate_department_update(changes)

        with self._database.transaction() as connection:
            department = self._get_existing_department(
                valid_id, connection=connection, for_update=True
            )

            if (
                "name" in normalized
                and normalized["name"] != department.name
            ):
                other = self._departments.get_by_name(
                    normalized["name"], connection=connection
                )
                if other is not None and other.id != department.id:
                    raise ValidationError(
                        f"Department '{normalized['name']}' already exists."
                    )

            updated = replace(department, **normalized)
            try:
                return self._departments.update(
                    updated, connection=connection
                )
            except DuplicateDepartmentNameError as error:
                raise ValidationError(
                    f"Department '{updated.name}' already exists."
                ) from error

    # --------------------------------------------------------- lifecycle

    def deactivate_department(self, department_id: int) -> Department:
        """Move a department to INACTIVE.

        A department with ACTIVE employees cannot be deactivated: those
        employees would silently lose a valid organisational unit. Move or
        deactivate them first. INACTIVE employees may remain in the
        department; their history stays untouched.
        """
        valid_id = validate_department_id(department_id)

        with self._database.transaction() as connection:
            department = self._get_existing_department(
                valid_id, connection=connection, for_update=True
            )
            if department.status == DepartmentStatus.INACTIVE.value:
                raise ValidationError(
                    f"Department '{department.name}' is already INACTIVE."
                )

            active_employees = self._employees.count_by_department(
                department.id,
                status=EmployeeStatus.ACTIVE.value,
                connection=connection,
            )
            if active_employees > 0:
                raise ValidationError(
                    f"Department '{department.name}' still has "
                    f"{active_employees} ACTIVE employee(s). Move or "
                    f"deactivate them before deactivating the department."
                )

            updated = replace(
                department, status=DepartmentStatus.INACTIVE.value
            )
            return self._departments.update(
                updated, connection=connection
            )

    def reactivate_department(self, department_id: int) -> Department:
        """Move an INACTIVE department back to ACTIVE."""
        valid_id = validate_department_id(department_id)

        with self._database.transaction() as connection:
            department = self._get_existing_department(
                valid_id, connection=connection, for_update=True
            )
            if department.status == DepartmentStatus.ACTIVE.value:
                raise ValidationError(
                    f"Department '{department.name}' is already ACTIVE."
                )

            updated = replace(
                department, status=DepartmentStatus.ACTIVE.value
            )
            return self._departments.update(
                updated, connection=connection
            )

    def activate_department(self, department_id: int) -> Department:
        """Move an INACTIVE department back to ACTIVE.

        Explicit alias for callers that pair ``activate_department`` with
        ``deactivate_department``; behaviour is identical to
        ``reactivate_department``.
        """
        return self.reactivate_department(department_id)

    def delete_department(self, department_id: int) -> bool:
        """Physically delete a department only when no employee belongs to it.

        Employees (active or inactive) keep their department reference, so
        the department must stay as long as any employee is a member. The
        database foreign key is the final protection.
        """
        valid_id = validate_department_id(department_id)

        with self._database.transaction() as connection:
            department = self._get_existing_department(
                valid_id, connection=connection, for_update=True
            )

            employee_count = self._employees.count_by_department(
                department.id, connection=connection
            )
            if employee_count > 0:
                raise ValidationError(
                    f"Department '{department.name}' cannot be deleted "
                    f"while {employee_count} employee(s) belong to it. "
                    f"Move them to another department first."
                )

            return self._departments.delete(
                department.id, connection=connection
            )

    # ------------------------------------------------- internal helpers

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
