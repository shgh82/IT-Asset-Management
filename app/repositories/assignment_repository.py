"""
Database access for the ``assignments`` table.

This repository stores assignment history. It does not decide whether an
assignment is allowed — equipment availability, employee existence and
date rules belong to ``AssignmentService``. Here you will find only
queries and row conversion.

The partial unique index ``uq_active_assignment_per_equipment`` is the
database-level guarantee that one equipment item can never have two open
assignments, even if two application requests arrive at the same time.
"""

from typing import Mapping, Optional

from sqlalchemy import func, insert, select, update
from sqlalchemy.exc import IntegrityError

from app.core.database import assignments, employees, equipment
from app.core.exceptions import (
    DatabaseError,
    DuplicateActiveAssignmentError,
    NotFoundError,
)
from app.models.assignment import Assignment, AssignmentDetails
from app.repositories.base import (
    BaseRepository,
    format_datetime,
    parse_datetime,
)

#: Name of the partial unique index that protects the "one open
#: assignment per equipment item" rule.
ACTIVE_ASSIGNMENT_INDEX = "uq_active_assignment_per_equipment"


def _is_active_assignment_conflict(error: IntegrityError) -> bool:
    """Return ``True`` only for the partial unique assignment conflict.

    PostgreSQL exposes the violated constraint through ``error.orig.diag``.
    SQLite reports the column list in the message instead. Matching both
    shapes keeps the translation precise without depending on one driver.
    """
    diagnostics = getattr(error.orig, "diag", None)
    if (
        getattr(diagnostics, "constraint_name", None)
        == ACTIVE_ASSIGNMENT_INDEX
    ):
        return True

    message = str(error.orig).lower()
    return (
        ACTIVE_ASSIGNMENT_INDEX in message
        or "assignments.equipment_id" in message
    )


def _details_select():
    """Build the reusable SELECT that joins assignments with names."""
    return (
        select(
            assignments,
            equipment.c.asset_code,
            equipment.c.name.label("equipment_name"),
            employees.c.employee_code,
            employees.c.full_name.label("employee_name"),
        )
        .select_from(
            assignments.join(
                equipment, assignments.c.equipment_id == equipment.c.id
            ).join(
                employees, assignments.c.employee_id == employees.c.id
            )
        )
    )


def _row_to_assignment(row: Mapping) -> Assignment:
    """Turn one database row into an ``Assignment`` domain object."""
    return Assignment(
        id=row["id"],
        equipment_id=row["equipment_id"],
        employee_id=row["employee_id"],
        assigned_at=format_datetime(row["assigned_at"]),
        expected_return_date=row["expected_return_date"],
        returned_at=format_datetime(row["returned_at"]),
        condition_at_delivery=row["condition_at_delivery"],
        condition_at_return=row["condition_at_return"],
        notes=row["notes"],
        return_notes=row["return_notes"],
    )


def _row_to_details(row: Mapping) -> AssignmentDetails:
    """Turn one joined row into an ``AssignmentDetails`` object."""
    return AssignmentDetails(
        assignment=_row_to_assignment(row),
        asset_code=row["asset_code"],
        equipment_name=row["equipment_name"],
        employee_code=row["employee_code"],
        employee_name=row["employee_name"],
    )


def _assignment_values(assignment: Assignment) -> dict:
    """Return the writable columns of an ``Assignment`` object."""
    return {
        "equipment_id": assignment.equipment_id,
        "employee_id": assignment.employee_id,
        "assigned_at": parse_datetime(assignment.assigned_at),
        "expected_return_date": assignment.expected_return_date,
        "returned_at": parse_datetime(assignment.returned_at),
        "condition_at_delivery": assignment.condition_at_delivery,
        "condition_at_return": assignment.condition_at_return,
        "notes": assignment.notes,
        "return_notes": assignment.return_notes,
    }


class AssignmentRepository(BaseRepository):
    """Reads and writes assignment rows in SQLite or PostgreSQL."""

    def add(self, assignment: Assignment, connection=None) -> Assignment:
        """Insert one assignment and return the stored record.

        Raises ``DatabaseError`` when the database rejects the write. The
        most important case is the partial unique index: another open
        assignment for the same equipment already exists.
        """
        with self._write_connection(connection) as active_connection:
            try:
                result = active_connection.execute(
                    insert(assignments).values(
                        **_assignment_values(assignment)
                    )
                )
            except IntegrityError as error:
                if _is_active_assignment_conflict(error):
                    raise DuplicateActiveAssignmentError(
                        "An active assignment for this equipment already "
                        "exists."
                    ) from error
                raise DatabaseError(
                    f"Assignment could not be stored. Rule broken: {error}"
                ) from error

            new_id = result.inserted_primary_key[0]
            return self.get(new_id, connection=active_connection)

    def get(
        self,
        assignment_id: int,
        connection=None,
        for_update: bool = False,
    ) -> Optional[Assignment]:
        """Return one assignment by ID, or ``None``.

        ``for_update=True`` locks the row in PostgreSQL (used while
        returning equipment so two return requests cannot race).
        """
        with self._read_connection(connection) as active_connection:
            statement = select(assignments).where(
                assignments.c.id == assignment_id
            )
            if for_update:
                statement = statement.with_for_update()
            row = active_connection.execute(statement).mappings().first()

        if row is None:
            return None
        return _row_to_assignment(row)

    def get_active_for_equipment(
        self,
        equipment_id: int,
        connection=None,
        for_update: bool = False,
    ) -> Optional[Assignment]:
        """Return the open assignment of one equipment item, if any."""
        with self._read_connection(connection) as active_connection:
            statement = select(assignments).where(
                assignments.c.equipment_id == equipment_id,
                assignments.c.returned_at.is_(None),
            )
            if for_update:
                statement = statement.with_for_update()
            row = active_connection.execute(statement).mappings().first()

        if row is None:
            return None
        return _row_to_assignment(row)

    def update_return(
        self, assignment: Assignment, connection=None
    ) -> Assignment:
        """Store the return fields of an assignment and return the row.

        Only the return-related columns are written. The original
        assignment facts (employee, equipment, delivery condition,
        delivery notes) are preserved, which is what "history" means.
        """
        if assignment.id is None:
            raise NotFoundError("The assignment has not been stored yet.")

        with self._write_connection(connection) as active_connection:
            try:
                result = active_connection.execute(
                    update(assignments)
                    .where(assignments.c.id == assignment.id)
                    .values(
                        returned_at=parse_datetime(assignment.returned_at),
                        condition_at_return=assignment.condition_at_return,
                        return_notes=assignment.return_notes,
                    )
                )
            except IntegrityError as error:
                raise DatabaseError(
                    f"Assignment return could not be stored. "
                    f"Rule broken: {error}"
                ) from error

            if result.rowcount == 0:
                raise NotFoundError(
                    f"No assignment with id {assignment.id} exists."
                )

            return self.get(assignment.id, connection=active_connection)

    def list_all_details(self, connection=None) -> list[AssignmentDetails]:
        """Return all assignments with equipment/employee names."""
        statement = _details_select().order_by(
            assignments.c.assigned_at.desc(), assignments.c.id.desc()
        )
        with self._read_connection(connection) as active_connection:
            rows = active_connection.execute(statement).mappings().all()
        return [_row_to_details(row) for row in rows]

    def list_by_equipment(
        self, equipment_id: int, connection=None
    ) -> list[AssignmentDetails]:
        """Return the complete assignment history of one equipment item."""
        statement = (
            _details_select()
            .where(assignments.c.equipment_id == equipment_id)
            .order_by(assignments.c.assigned_at.desc(), assignments.c.id.desc())
        )
        with self._read_connection(connection) as active_connection:
            rows = active_connection.execute(statement).mappings().all()
        return [_row_to_details(row) for row in rows]

    def list_by_employee(
        self, employee_id: int, connection=None
    ) -> list[AssignmentDetails]:
        """Return the complete assignment history of one employee."""
        statement = (
            _details_select()
            .where(assignments.c.employee_id == employee_id)
            .order_by(assignments.c.assigned_at.desc(), assignments.c.id.desc())
        )
        with self._read_connection(connection) as active_connection:
            rows = active_connection.execute(statement).mappings().all()
        return [_row_to_details(row) for row in rows]

    def list_active(self, connection=None) -> list[AssignmentDetails]:
        """Return every assignment that has not been returned yet."""
        statement = (
            _details_select()
            .where(assignments.c.returned_at.is_(None))
            .order_by(assignments.c.assigned_at, assignments.c.id)
        )
        with self._read_connection(connection) as active_connection:
            rows = active_connection.execute(statement).mappings().all()
        return [_row_to_details(row) for row in rows]

    def list_active_for_employee(
        self, employee_id: int, connection=None
    ) -> list[AssignmentDetails]:
        """Return the equipment currently held by one employee."""
        statement = (
            _details_select()
            .where(
                assignments.c.employee_id == employee_id,
                assignments.c.returned_at.is_(None),
            )
            .order_by(assignments.c.assigned_at, assignments.c.id)
        )
        with self._read_connection(connection) as active_connection:
            rows = active_connection.execute(statement).mappings().all()
        return [_row_to_details(row) for row in rows]

    def count_active_for_employee(
        self, employee_id: int, connection=None
    ) -> int:
        """Count the equipment items one employee currently holds.

        The employee service uses this before deactivation: an employee
        with outstanding equipment must return it first.
        """
        with self._read_connection(connection) as active_connection:
            return active_connection.execute(
                select(func.count())
                .select_from(assignments)
                .where(
                    assignments.c.employee_id == employee_id,
                    assignments.c.returned_at.is_(None),
                )
            ).scalar_one()

    def count_by_employee(self, employee_id: int, connection=None) -> int:
        """Count every assignment row that refers to one employee.

        A non-zero result means the employee has history and must be
        deactivated instead of physically deleted.
        """
        with self._read_connection(connection) as active_connection:
            return active_connection.execute(
                select(func.count())
                .select_from(assignments)
                .where(assignments.c.employee_id == employee_id)
            ).scalar_one()

    def list_overdue(
        self, today: str, connection=None
    ) -> list[AssignmentDetails]:
        """Return open assignments whose expected return date has passed.

        ``today`` is an ISO date string (``YYYY-MM-DD``). Storing dates in
        this format makes a simple string comparison correct on both
        SQLite and PostgreSQL.
        """
        statement = (
            _details_select()
            .where(
                assignments.c.returned_at.is_(None),
                assignments.c.expected_return_date.is_not(None),
                assignments.c.expected_return_date < today,
            )
            .order_by(
                assignments.c.expected_return_date, assignments.c.id
            )
        )
        with self._read_connection(connection) as active_connection:
            rows = active_connection.execute(statement).mappings().all()
        return [_row_to_details(row) for row in rows]
