"""Database access for the ``employees`` table.

The repository stores and retrieves employee rows. Business rules such as
"a department must be active" or "an employee with active equipment cannot
be deactivated" belong to ``EmployeeService``.

There is a ``delete`` method, but it is intentionally narrow: the database
foreign keys use ``ON DELETE RESTRICT`` and the service checks assignment
and maintenance history before calling it. Deactivation is the normal way
to remove an employee from active use.
"""

from typing import Mapping, Optional

from sqlalchemy import delete, func, insert, or_, select, update
from sqlalchemy.exc import IntegrityError

from app.core.database import departments, employees
from app.core.exceptions import (
    DatabaseError,
    DuplicateEmployeeCodeError,
    NotFoundError,
)
from app.models.employee import Employee, EmployeeDetails
from app.repositories.base import BaseRepository, format_datetime

#: PostgreSQL names the implicit UNIQUE constraint after the table/column.
EMPLOYEE_CODE_CONSTRAINT = "employees_employee_code_key"


def _is_employee_code_conflict(error: IntegrityError) -> bool:
    """Return ``True`` only when the employee-code UNIQUE rule was violated.

    PostgreSQL exposes the constraint name through ``error.orig.diag``.
    SQLite reports the column list in the message. Matching both shapes
    keeps the translation narrow: a missing department or a CHECK failure
    remains an ordinary ``DatabaseError``.
    """
    diagnostics = getattr(error.orig, "diag", None)
    if (
        getattr(diagnostics, "constraint_name", None)
        == EMPLOYEE_CODE_CONSTRAINT
    ):
        return True

    message = str(error.orig).lower()
    return "employee_code" in message and (
        "unique" in message or "duplicate" in message
    )


def _row_to_employee(row: Mapping) -> Employee:
    """Turn one database row into an ``Employee`` domain object."""
    return Employee(
        id=row["id"],
        employee_code=row["employee_code"],
        full_name=row["full_name"],
        department_id=row["department_id"],
        phone=row["phone"],
        status=row["status"],
        created_at=format_datetime(row["created_at"]),
        updated_at=format_datetime(row["updated_at"]),
    )


def _row_to_details(row: Mapping) -> EmployeeDetails:
    """Turn one joined row into an ``EmployeeDetails`` object."""
    return EmployeeDetails(
        employee=_row_to_employee(row),
        department_name=row["department_name"],
    )


def _details_select():
    """Build the reusable SELECT joining employees with department names."""
    return (
        select(
            employees,
            departments.c.name.label("department_name"),
        )
        .select_from(
            employees.join(
                departments, employees.c.department_id == departments.c.id
            )
        )
    )


class EmployeeRepository(BaseRepository):
    """Reads and writes employee rows in SQLite or PostgreSQL."""

    def add(self, employee: Employee, connection=None) -> Employee:
        """Insert one employee row and return the stored record.

        Raises ``DuplicateEmployeeCodeError`` when the employee code is
        already used and ``DatabaseError`` for other integrity failures
        (for example a missing department). Passing ``connection`` lets a
        caller group this insert with other writes in one transaction.
        """
        with self._write_connection(connection) as active_connection:
            try:
                result = active_connection.execute(
                    insert(employees).values(
                        employee_code=employee.employee_code,
                        full_name=employee.full_name,
                        department_id=employee.department_id,
                        phone=employee.phone,
                        status=employee.status,
                        created_at=func.now(),
                        updated_at=func.now(),
                    )
                )
            except IntegrityError as error:
                if _is_employee_code_conflict(error):
                    raise DuplicateEmployeeCodeError(
                        f"Employee code '{employee.employee_code}' already "
                        f"exists."
                    ) from error
                raise DatabaseError(
                    f"Employee could not be stored. Rule broken: {error}"
                ) from error

            new_id = result.inserted_primary_key[0]
            return self.get(new_id, connection=active_connection)

    def get(
        self,
        employee_id: int,
        connection=None,
        for_update: bool = False,
    ) -> Optional[Employee]:
        """Return the employee with this ID, or ``None``.

        ``for_update=True`` locks the row on PostgreSQL. The employee
        service uses it while deactivating or deleting an employee, and the
        assignment/maintenance services use it before creating new work so
        a concurrent deactivation cannot slip between the check and the
        insert.
        """
        with self._read_connection(connection) as active_connection:
            statement = select(employees).where(employees.c.id == employee_id)
            if for_update:
                statement = statement.with_for_update()
            row = active_connection.execute(statement).mappings().first()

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

    def list_details(
        self,
        department_id: Optional[int] = None,
        status: Optional[str] = None,
        search_term: Optional[str] = None,
        connection=None,
    ) -> list[EmployeeDetails]:
        """Return employees with their department name, optionally filtered.

        One JOIN supplies the department name for every row, so listing ten
        employees performs one query instead of eleven (avoiding the N+1
        query problem). Results are sorted by employee code, which is the
        project's stable business order.
        """
        conditions = []
        if department_id is not None:
            conditions.append(employees.c.department_id == department_id)
        if status is not None:
            conditions.append(employees.c.status == status)
        if search_term is not None:
            pattern = f"%{search_term}%"
            conditions.append(
                or_(
                    employees.c.employee_code.ilike(pattern),
                    employees.c.full_name.ilike(pattern),
                )
            )

        statement = _details_select()
        if conditions:
            statement = statement.where(*conditions)
        statement = statement.order_by(employees.c.employee_code)

        with self._read_connection(connection) as active_connection:
            rows = active_connection.execute(statement).mappings().all()
        return [_row_to_details(row) for row in rows]

    def list_by_department(
        self,
        department_id: int,
        status: Optional[str] = None,
        connection=None,
    ) -> list[EmployeeDetails]:
        """Return every employee of one department, sorted by code."""
        return self.list_details(
            department_id=department_id,
            status=status,
            connection=connection,
        )

    def count_by_department(
        self,
        department_id: int,
        status: Optional[str] = None,
        connection=None,
    ) -> int:
        """Count the employees of one department (optionally by status).

        The department service uses this to protect department
        deactivation and deletion without loading complete rows.
        """
        conditions = [employees.c.department_id == department_id]
        if status is not None:
            conditions.append(employees.c.status == status)

        with self._read_connection(connection) as active_connection:
            return active_connection.execute(
                select(func.count())
                .select_from(employees)
                .where(*conditions)
            ).scalar_one()

    def update(self, employee: Employee, connection=None) -> Employee:
        """Overwrite the writable fields of an existing employee.

        ``created_at`` is never changed. ``updated_at`` is refreshed by the
        database. Raises ``NotFoundError`` for an unknown ID and
        ``DuplicateEmployeeCodeError`` for a duplicate code.
        """
        if employee.id is None:
            raise NotFoundError("The employee has not been stored yet.")

        with self._write_connection(connection) as active_connection:
            try:
                result = active_connection.execute(
                    update(employees)
                    .where(employees.c.id == employee.id)
                    .values(
                        employee_code=employee.employee_code,
                        full_name=employee.full_name,
                        department_id=employee.department_id,
                        phone=employee.phone,
                        status=employee.status,
                        updated_at=func.now(),
                    )
                )
            except IntegrityError as error:
                if _is_employee_code_conflict(error):
                    raise DuplicateEmployeeCodeError(
                        f"Employee code '{employee.employee_code}' already "
                        f"exists."
                    ) from error
                raise DatabaseError(
                    f"Employee could not be updated. Rule broken: {error}"
                ) from error

            if result.rowcount == 0:
                raise NotFoundError(
                    f"No employee with id {employee.id} exists."
                )

            return self.get(employee.id, connection=active_connection)

    def delete(self, employee_id: Optional[int], connection=None) -> bool:
        """Delete an employee row. Returns ``True`` when it was deleted.

        This method is only safe for employees with no history. The service
        checks assignments and maintenance references first; the database
        foreign keys are the final protection. Fails with ``NotFoundError``
        for an unknown ID and ``DatabaseError`` when history still refers to
        the employee.
        """
        with self._write_connection(connection) as active_connection:
            try:
                result = active_connection.execute(
                    delete(employees).where(employees.c.id == employee_id)
                )
            except IntegrityError as error:
                raise DatabaseError(
                    f"Employee {employee_id} cannot be deleted while "
                    f"assignment or maintenance history refers to it."
                ) from error

            if result.rowcount == 0:
                raise NotFoundError(
                    f"No employee with id {employee_id} exists."
                )

            return True
