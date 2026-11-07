"""
Database access for the ``employees`` table.

Milestone 01 only needs the foundation operations create/read/list.
There is intentionally NO delete method: employee records stay in the
database so that assignment and maintenance history keeps making sense.
"""

import sqlite3
from typing import Optional

from app.core.exceptions import DatabaseError
from app.models.employee import Employee

_SQL_INSERT_EMPLOYEE = """
    INSERT INTO employees (employee_code, full_name, department_id, phone)
    VALUES (?, ?, ?, ?)
"""

_SQL_SELECT_BY_ID = """
    SELECT id, employee_code, full_name, department_id, phone
    FROM employees
    WHERE id = ?
"""

_SQL_SELECT_BY_CODE = """
    SELECT id, employee_code, full_name, department_id, phone
    FROM employees
    WHERE employee_code = ?
"""

_SQL_SELECT_ALL = """
    SELECT id, employee_code, full_name, department_id, phone
    FROM employees
    ORDER BY employee_code
"""


def _row_to_employee(row: sqlite3.Row) -> Employee:
    """Turn one database row into an ``Employee`` domain object."""
    return Employee(
        id=row["id"],
        employee_code=row["employee_code"],
        full_name=row["full_name"],
        department_id=row["department_id"],
        phone=row["phone"],
    )


class EmployeeRepository:
    """Reads and writes employee rows in SQLite."""

    def __init__(self, connection: sqlite3.Connection):
        """Store the open connection this repository should use."""
        self._connection = connection

    def add(self, employee: Employee) -> Employee:
        """Insert one employee row and return the stored record.

        Raises ``DatabaseError`` when the employee code is already used or
        when the department does not exist (foreign key).
        """
        try:
            cursor = self._connection.execute(
                _SQL_INSERT_EMPLOYEE,
                (
                    employee.employee_code,
                    employee.full_name,
                    employee.department_id,
                    employee.phone,
                ),
            )
        except sqlite3.IntegrityError as error:
            self._connection.rollback()
            raise DatabaseError(
                f"Employee could not be stored. Rule broken: {error}"
            ) from error

        new_id = cursor.lastrowid
        self._connection.commit()
        return self.get(new_id)

    def get(self, employee_id: int) -> Optional[Employee]:
        """Return the employee with this ID, or ``None``."""
        row = self._connection.execute(
            _SQL_SELECT_BY_ID, (employee_id,)
        ).fetchone()
        if row is None:
            return None
        return _row_to_employee(row)

    def get_by_code(self, employee_code: str) -> Optional[Employee]:
        """Return the employee with this employee code, or ``None``."""
        row = self._connection.execute(
            _SQL_SELECT_BY_CODE, (employee_code,)
        ).fetchone()
        if row is None:
            return None
        return _row_to_employee(row)

    def list_all(self) -> list[Employee]:
        """Return every employee, sorted by employee code."""
        rows = self._connection.execute(_SQL_SELECT_ALL).fetchall()
        return [_row_to_employee(row) for row in rows]
