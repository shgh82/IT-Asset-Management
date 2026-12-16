"""
Shared exceptions for every layer of the application.

All errors that the application raises *on purpose* belong to this small
family. Each layer adds meaning:

- **Services** raise ``ValidationError`` when user input breaks a rule.
- **Services** raise ``NotFoundError`` when a requested record does not exist.
- **Repositories** raise ``DatabaseError`` when the database itself
  rejects an operation (for example, a UNIQUE or CHECK constraint was
  violated). The message is database-independent.

The base class ``AppError`` lets callers catch every expected application
error with a single ``except`` clause (this is useful for the future user
interface, which will display friendly messages).
"""


class AppError(Exception):
    """Base class for every expected application error.

    Unexpected programming errors (bugs) are intentionally NOT part of this
    family; a bug should crash loudly instead of hiding behind a friendly
    message.
    """


class ConfigurationError(AppError):
    """Raised when the application is configured in an unsafe way.

    Example: production mode without a PostgreSQL ``DATABASE_URL``.
    """


class ValidationError(AppError):
    """Raised when input data breaks a business rule.

    Example: a purchase price below zero, an unknown status value,
    a duplicate asset code.
    """


class NotFoundError(AppError):
    """Raised when a record is requested by ID but does not exist."""


class DatabaseError(AppError):
    """Raised when the database rejects a write operation.

    The repository translates SQLAlchemy's raw ``IntegrityError`` into
    this clearer, project-level exception so services and the future UI
    do not have to know database internals. The same class is used for
    SQLite and PostgreSQL.
    """


class DuplicateActiveAssignmentError(DatabaseError):
    """Raised when an equipment item already has an open assignment.

    The partial unique index ``uq_active_assignment_per_equipment`` is
    the final authority for this rule. This subclass lets the assignment
    service translate only that specific conflict into a friendly
    validation message, instead of hiding unrelated foreign-key or CHECK
    failures behind an "already assigned" message.
    """


class DuplicateActiveMaintenanceError(DatabaseError):
    """Raised when an equipment item already has an active maintenance request.

    The partial unique index ``uq_active_maintenance_per_equipment`` allows
    many historical requests per device but only one ``OPEN`` or
    ``IN_PROGRESS`` request. This narrow subclass lets the maintenance service
    translate exactly that conflict into a friendly validation message while
    leaving foreign-key and CHECK failures visible as ordinary
    ``DatabaseError`` values.
    """


class DuplicateEmployeeCodeError(DatabaseError):
    """Raised when two employee rows would use the same employee code.

    The UNIQUE constraint on ``employees.employee_code`` is the final
    authority. This narrow subclass lets ``EmployeeService`` translate only
    that conflict into a friendly ``ValidationError``; a missing department
    (foreign key) or another integrity failure stays a plain
    ``DatabaseError``.
    """


class DuplicateDepartmentNameError(DatabaseError):
    """Raised when two departments would use the same name.

    The UNIQUE constraint on ``departments.name`` protects the data even when
    two requests pass the service-level duplicate check at the same time.
    Only this specific conflict is translated into a friendly validation
    message.
    """
