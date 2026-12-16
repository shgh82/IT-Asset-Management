"""Database access for the ``departments`` table.

The UNIQUE rule for ``name`` lives in the schema; deleting a department
that still has employees is stopped by the ``ON DELETE RESTRICT`` foreign
key and reported as a ``DatabaseError``. The service adds friendly checks
before these database protections are reached.
"""

from typing import Mapping, Optional

from sqlalchemy import delete, func, insert, or_, select, update
from sqlalchemy.exc import IntegrityError

from app.core.database import departments
from app.core.exceptions import (
    DatabaseError,
    DuplicateDepartmentNameError,
    NotFoundError,
)
from app.models.department import Department
from app.repositories.base import BaseRepository, format_datetime

#: PostgreSQL names the implicit UNIQUE constraint after the table/column.
DEPARTMENT_NAME_CONSTRAINT = "departments_name_key"


def _is_department_name_conflict(error: IntegrityError) -> bool:
    """Return ``True`` only when the department-name UNIQUE rule was violated."""
    diagnostics = getattr(error.orig, "diag", None)
    if (
        getattr(diagnostics, "constraint_name", None)
        == DEPARTMENT_NAME_CONSTRAINT
    ):
        return True

    message = str(error.orig).lower()
    return (
        "departments.name" in message
        or DEPARTMENT_NAME_CONSTRAINT in message
    ) and ("unique" in message or "duplicate" in message)


def _row_to_department(row: Mapping) -> Department:
    """Turn one database row into a ``Department`` domain object."""
    return Department(
        id=row["id"],
        name=row["name"],
        description=row["description"],
        status=row["status"],
        created_at=format_datetime(row["created_at"]),
        updated_at=format_datetime(row["updated_at"]),
    )


class DepartmentRepository(BaseRepository):
    """Reads and writes department rows in SQLite or PostgreSQL."""

    def add(self, department: Department, connection=None) -> Department:
        """Insert one department row and return the stored record.

        Passing ``connection`` lets a caller group this insert with other
        writes in one transaction.
        """
        with self._write_connection(connection) as active_connection:
            try:
                result = active_connection.execute(
                    insert(departments).values(
                        name=department.name,
                        description=department.description,
                        status=department.status,
                        created_at=func.now(),
                        updated_at=func.now(),
                    )
                )
            except IntegrityError as error:
                if _is_department_name_conflict(error):
                    raise DuplicateDepartmentNameError(
                        f"Department '{department.name}' already exists."
                    ) from error
                raise DatabaseError(
                    f"Department could not be stored. Rule broken: {error}"
                ) from error

            new_id = result.inserted_primary_key[0]
            return self.get(new_id, connection=active_connection)

    def get(
        self,
        department_id: int,
        connection=None,
        for_update: bool = False,
    ) -> Optional[Department]:
        """Return the department with this ID, or ``None``.

        ``for_update=True`` locks the row on PostgreSQL. The employee and
        department services use it so a department cannot be deactivated or
        deleted while an employee is being created or transferred into it.
        """
        with self._read_connection(connection) as active_connection:
            statement = select(departments).where(
                departments.c.id == department_id
            )
            if for_update:
                statement = statement.with_for_update()
            row = active_connection.execute(statement).mappings().first()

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

    def search_by_text(self, term: str, connection=None) -> list[Department]:
        """Return departments whose name or description contains ``term``.

        The match is partial and case-insensitive on both supported
        databases (``ilike``), matching the equipment search convention.
        """
        pattern = f"%{term}%"
        statement = (
            select(departments)
            .where(
                or_(
                    departments.c.name.ilike(pattern),
                    departments.c.description.ilike(pattern),
                )
            )
            .order_by(departments.c.name)
        )
        with self._read_connection(connection) as active_connection:
            rows = active_connection.execute(statement).mappings().all()
        return [_row_to_department(row) for row in rows]

    def filter_by_status(
        self, status: str, connection=None
    ) -> list[Department]:
        """Return every department with the given lifecycle status."""
        statement = (
            select(departments)
            .where(departments.c.status == status)
            .order_by(departments.c.name)
        )
        with self._read_connection(connection) as active_connection:
            rows = active_connection.execute(statement).mappings().all()
        return [_row_to_department(row) for row in rows]

    def update(
        self, department: Department, connection=None
    ) -> Department:
        """Overwrite the writable fields of an existing department.

        ``created_at`` is never changed. ``updated_at`` is refreshed by the
        database. Raises ``NotFoundError`` for an unknown ID and
        ``DuplicateDepartmentNameError`` for a duplicate name.
        """
        if department.id is None:
            raise NotFoundError("The department has not been stored yet.")

        with self._write_connection(connection) as active_connection:
            try:
                result = active_connection.execute(
                    update(departments)
                    .where(departments.c.id == department.id)
                    .values(
                        name=department.name,
                        description=department.description,
                        status=department.status,
                        updated_at=func.now(),
                    )
                )
            except IntegrityError as error:
                if _is_department_name_conflict(error):
                    raise DuplicateDepartmentNameError(
                        f"Department '{department.name}' already exists."
                    ) from error
                raise DatabaseError(
                    f"Department could not be updated. Rule broken: {error}"
                ) from error

            if result.rowcount == 0:
                raise NotFoundError(
                    f"No department with id {department.id} exists."
                )

            return self.get(department.id, connection=active_connection)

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
