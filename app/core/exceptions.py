"""
Shared exceptions for every layer of the application.

All errors that the application raises *on purpose* belong to this small
family. Each layer adds meaning:

- **Services** raise ``ValidationError`` when user input breaks a rule.
- **Services** raise ``NotFoundError`` when a requested record does not exist.
- **Repositories** raise ``DatabaseError`` when SQLite itself rejects
  an operation (for example, a UNIQUE or CHECK constraint was violated).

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


class ValidationError(AppError):
    """Raised when input data breaks a business rule.

    Example: a purchase price below zero, an unknown status value,
    a duplicate asset code.
    """


class NotFoundError(AppError):
    """Raised when a record is requested by ID but does not exist."""


class DatabaseError(AppError):
    """Raised when SQLite rejects a write operation.

    The repository translates the raw ``sqlite3.IntegrityError`` into this
    clearer, project-level exception so services and the future UI do not
    have to know SQLite internals.
    """
