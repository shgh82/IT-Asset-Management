"""
Database access for the ``employees`` table.

The employee module is intentionally small in this phase: assignments
only need to verify that an employee exists. There is NO delete method,
because assignment history must keep making sense (the foreign keys also
use ON DELETE RESTRICT).
"""

from typing import Mapping, Optional

from sqlalchemy import insert, select
from sqlalchemy.exc import IntegrityError

from app.core.database import employees
from app.core.exceptions import DatabaseError
from app.models.employee import Employee
from app.repositories.base import BaseRepository


def _row_to_employee(row: Mapping) -> Employee:
    """Turn one database row into an ``Employee`` domain object."""
    return Employee(
        id=row["id"],
        employee_code=row["employee_code"],
        full_name=row["full_name"],
        department_id=row["department_id"],
        phone=row["phone"],
    )


class EmployeeRepository(BaseRepository):
    """Reads and writes employee rows in SQLite or PostgreSQL."""

    def add(self, employee: Employee, connection=None) -> Employee:
        """Insert one employee row and return the stored record.

        Raises ``DatabaseError`` when the employee code is already used or
        when the department does not exist (foreign key). Passing
        ``connection`` lets a caller group this insert with other writes
        in one transaction.
        """
        with self._write_connection(connection) as connection:
            try:
                result = connection.execute(
                    insert(employees).values(
                        employee_code=employee.employee_code,
                        full_name=employee.full_name,
                        department_id=employee.department_id,
                        phone=employee.phone,
                    )
                )
            except IntegrityError as error:
                raise DatabaseError(
                    f"Employee could not be stored. Rule broken: {error}"
                ) from error

            new_id = result.inserted_primary_key[0]
            return self.get(new_id, connection=connection)

    def get(self, employee_id: int, connection=None) -> Optional[Employee]:
        """Return the employee with this ID, or ``None``."""
        with self._read_connection(connection) as active_connection:
            row = active_connection.execute(
                select(employees).where(employees.c.id == employee_id)
            ).mappings().first()

        if row is None:
            return None
        return _row_to_employee(row)

    def get_by_code(
        self, employee_code: str, connection=None
    ) -> Optional[Employee]:
        """Return the employee with this employee code, or ``None``."""
        with self._read_connection(connection) as active_connection:
            row = active_connection.execute(
                select(employees).where(
                    employees.c.employee_code == employee_code
                )
            ).mappings().first()

        if row is None:
            return None
        return _row_to_employee(row)

    def list_all(self, connection=None) -> list[Employee]:
        """Return every employee, sorted by employee code."""
        with self._read_connection(connection) as active_connection:
            rows = active_connection.execute(
                select(employees).order_by(employees.c.employee_code)
            ).mappings().all()
        return [_row_to_employee(row) for row in rows]
