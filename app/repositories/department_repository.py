"""
Database access for the ``departments`` table.

The UNIQUE rule for ``name`` lives in the schema; deleting a department
that still has employees is stopped by the ``ON DELETE RESTRICT`` foreign
key and reported as a ``DatabaseError``.
"""

from typing import Mapping, Optional

from sqlalchemy import delete, insert, select
from sqlalchemy.exc import IntegrityError

from app.core.database import departments
from app.core.exceptions import DatabaseError, NotFoundError
from app.models.department import Department
from app.repositories.base import BaseRepository


def _row_to_department(row: Mapping) -> Department:
    """Turn one database row into a ``Department`` domain object."""
    return Department(id=row["id"], name=row["name"])


class DepartmentRepository(BaseRepository):
    """Reads and writes department rows in SQLite or PostgreSQL."""

    def add(self, department: Department, connection=None) -> Department:
        """Insert one department row and return the stored record.

        Passing ``connection`` lets a caller group this insert with other
        writes in one transaction.
        """
        with self._write_connection(connection) as connection:
            try:
                result = connection.execute(
                    insert(departments).values(name=department.name)
                )
            except IntegrityError as error:
                raise DatabaseError(
                    f"Department could not be stored. Rule broken: {error}"
                ) from error

            new_id = result.inserted_primary_key[0]
            return self.get(new_id, connection=connection)

    def get(self, department_id: int, connection=None) -> Optional[Department]:
        """Return the department with this ID, or ``None``."""
        with self._read_connection(connection) as active_connection:
            row = active_connection.execute(
                select(departments).where(departments.c.id == department_id)
            ).mappings().first()

        if row is None:
            return None
        return _row_to_department(row)

    def get_by_name(
        self, name: str, connection=None
    ) -> Optional[Department]:
        """Return the department with this exact name, or ``None``."""
        with self._read_connection(connection) as active_connection:
            row = active_connection.execute(
                select(departments).where(departments.c.name == name)
            ).mappings().first()

        if row is None:
            return None
        return _row_to_department(row)

    def list_all(self, connection=None) -> list[Department]:
        """Return every department, sorted by name."""
        with self._read_connection(connection) as active_connection:
            rows = active_connection.execute(
                select(departments).order_by(departments.c.name)
            ).mappings().all()
        return [_row_to_department(row) for row in rows]

    def delete(self, department_id: Optional[int], connection=None) -> bool:
        """Delete a department by ID. Returns ``True`` when it was deleted.

        Fails with ``NotFoundError`` when the ID is unknown, and with
        ``DatabaseError`` when employees still belong to the department.
        """
        with self._write_connection(connection) as active_connection:
            try:
                result = active_connection.execute(
                    delete(departments).where(
                        departments.c.id == department_id
                    )
                )
            except IntegrityError as error:
                raise DatabaseError(
                    f"Department {department_id} cannot be deleted while "
                    f"employees still belong to it."
                ) from error

            if result.rowcount == 0:
                raise NotFoundError(
                    f"No department with id {department_id} exists."
                )

            return True
