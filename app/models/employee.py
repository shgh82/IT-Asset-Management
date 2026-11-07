"""Employee domain model.

The model only describes the data; uniqueness of ``employee_code`` and the
foreign key to the department are enforced by the database (see
``app/core/database.py``).
"""

from dataclasses import dataclass
from typing import Optional


@dataclass
class Employee:
    """One employee who can receive and return equipment.

    Attributes:
        employee_code: Unique business identifier (for example ``EMP-0001``).
        full_name: First and last name.
        department_id: ID of the department this employee belongs to.
        phone: Optional contact number.
        id: Database ID, ``None`` until the row has been saved.
    """

    employee_code: str
    full_name: str
    department_id: int

    phone: Optional[str] = None
    id: Optional[int] = None
