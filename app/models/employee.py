"""Employee domain model plus the employment status values.

The model only describes the data. Uniqueness of ``employee_code`` and the
foreign key to the department are enforced by the database (see
``app/core/database.py``). Business rules such as "an inactive employee
cannot receive new equipment" live in ``EmployeeService`` and the
assignment/maintenance services.
"""

from dataclasses import dataclass
from enum import Enum
from typing import Optional


class EmployeeStatus(Enum):
    """The two employment states of an employee.

    ``ACTIVE`` employees may receive new equipment assignments and may be
    assigned as maintenance technicians. ``INACTIVE`` employees keep all of
    their history but are no longer eligible for new work.

    The status is stored as text, exactly like the other enums in this
    project, so the database CHECK constraint and the validator can use the
    same fixed value list.
    """

    ACTIVE = "ACTIVE"
    INACTIVE = "INACTIVE"


#: Status used when a caller does not supply one. New employees are active.
DEFAULT_EMPLOYEE_STATUS = EmployeeStatus.ACTIVE.value


@dataclass
class Employee:
    """One employee who can receive and return equipment.

    Attributes:
        employee_code: Unique business identifier (for example ``EMP-0001``).
        full_name: First and last name. The existing project schema stores
            one name field, so Phase 04 keeps it instead of splitting names.
        department_id: ID of the department this employee belongs to.
        phone: Optional contact number.
        status: One of the ``EmployeeStatus`` values.
        created_at: Creation timestamp text, ``None`` for legacy rows.
        updated_at: Last update timestamp text, ``None`` for legacy rows.
        id: Database ID, ``None`` until the row has been saved.
    """

    employee_code: str
    full_name: str
    department_id: int

    phone: Optional[str] = None
    status: str = DEFAULT_EMPLOYEE_STATUS
    created_at: Optional[str] = None
    updated_at: Optional[str] = None
    id: Optional[int] = None

    @property
    def is_active(self) -> bool:
        """Return ``True`` when the employee may receive new work."""
        return self.status == EmployeeStatus.ACTIVE.value


@dataclass
class EmployeeDetails:
    """An employee together with the human-readable department name.

    Repositories build this object from a JOIN over employees and
    departments. Listing and searching return it, so a caller does not have
    to perform one extra department lookup per employee (the N+1 query
    problem).
    """

    employee: Employee
    department_name: str

    @property
    def employee_code(self) -> str:
        """Shortcut used by reports and the future UI."""
        return self.employee.employee_code

    @property
    def full_name(self) -> str:
        """Shortcut used by reports and the future UI."""
        return self.employee.full_name

    @property
    def status(self) -> str:
        """Shortcut used by reports and the future UI."""
        return self.employee.status
