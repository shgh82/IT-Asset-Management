"""
Database access for the ``departments`` table.

Kept intentionally small: create, read and delete are all Milestone 01
needs. The UNIQUE rule for ``name`` lives in the schema; deleting a
department that still has employees is stopped by the ``ON DELETE
RESTRICT`` foreign key and reported as a ``DatabaseError``.
"""

import sqlite3
from typing import Optional, Union

from app.core.exceptions import DatabaseError, NotFoundError
from app.models.department import Department

_SQL_INSERT_DEPARTMENT = "INSERT INTO departments (name) VALUES (?)"

_SQL_SELECT_BY_ID = (
    "SELECT id, name FROM departments WHERE id = ?"
)

_SQL_SELECT_BY_NAME = (
    "SELECT id, name FROM departments WHERE name = ?"
)

_SQL_SELECT_ALL = "SELECT id, name FROM departments ORDER BY name"

_SQL_DELETE_DEPARTMENT = "DELETE FROM departments WHERE id = ?"


def _row_to_department(row: sqlite3.Row) -> Department:
    """Turn one database row into a ``Department`` domain object."""
    return Department(id=row["id"], name=row["name"])


class DepartmentRepository:
    """Reads and writes department rows in SQLite."""

    def __init__(self, connection: sqlite3.Connection):
        """Store the open connection this repository should use."""
        self._connection = connection

    def add(self, department: Department) -> Department:
        """Insert one department row and return the stored record."""
        try:
            cursor = self._connection.execute(
                _SQL_INSERT_DEPARTMENT, (department.name,)
            )
        except sqlite3.IntegrityError as error:
            self._connection.rollback()
            raise DatabaseError(
                f"Department could not be stored. Rule broken: {error}"
            ) from error

        new_id = cursor.lastrowid
        self._connection.commit()
        return self.get(new_id)

    def get(self, department_id: int) -> Optional[Department]:
        """Return the department with this ID, or ``None``."""
        row = self._connection.execute(
            _SQL_SELECT_BY_ID, (department_id,)
        ).fetchone()
        if row is None:
            return None
        return _row_to_department(row)

    def get_by_name(self, name: str) -> Optional[Department]:
        """Return the department with this exact name, or ``None``."""
        row = self._connection.execute(
            _SQL_SELECT_BY_NAME, (name,)
        ).fetchone()
        if row is None:
            return None
        return _row_to_department(row)

    def list_all(self) -> list[Department]:
        """Return every department, sorted by name."""
        rows = self._connection.execute(_SQL_SELECT_ALL).fetchall()
        return [_row_to_department(row) for row in rows]

    def delete(
        self, department_id: Union[int, None]
    ) -> bool:
        """Delete a department by ID. Returns ``True`` when it was deleted.

        Fails with ``NotFoundError`` when the ID is unknown, and with
        ``DatabaseError`` when employees still belong to the department
        (the foreign key blocks the delete so no employee record is left
        pointing at a missing department).
        """
        try:
            cursor = self._connection.execute(
                _SQL_DELETE_DEPARTMENT, (department_id,)
            )
        except sqlite3.IntegrityError as error:
            self._connection.rollback()
            raise DatabaseError(
                f"Department {department_id} cannot be deleted while "
                f"employees still belong to it."
            ) from error

        if cursor.rowcount == 0:
            self._connection.rollback()
            raise NotFoundError(
                f"No department with id {department_id} exists."
            )

        self._connection.commit()
        return True
