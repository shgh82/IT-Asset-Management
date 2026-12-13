"""
Shared helpers for all repositories.

A repository never decides when a transaction ends. It receives an
optional SQLAlchemy connection:

- **no connection given** → the repository opens its own short
  connection (read) or transaction (write) and commits automatically;
- **connection given** → the caller owns the transaction. This is how
  the assignment service groups "insert assignment + update equipment"
  into one atomic operation.

This small base class keeps that rule in one place instead of repeating
the same ``if connection is None`` code in every method.
"""

from contextlib import contextmanager
from datetime import datetime
from typing import Iterator, Optional, Union

from sqlalchemy.engine import Connection

from app.core.database import Database


class BaseRepository:
    """Base class with read/write connection management."""

    def __init__(self, database: Database):
        """Store the database object that owns the engine."""
        self._database = database

    @contextmanager
    def _read_connection(
        self, connection: Optional[Connection] = None
    ) -> Iterator[Connection]:
        """Use the caller's connection, or open a short read connection."""
        if connection is not None:
            yield connection
        else:
            with self._database.connect() as new_connection:
                yield new_connection

    @contextmanager
    def _write_connection(
        self, connection: Optional[Connection] = None
    ) -> Iterator[Connection]:
        """Use the caller's connection, or open a committing transaction."""
        if connection is not None:
            yield connection
        else:
            with self._database.transaction() as new_connection:
                yield new_connection


def parse_datetime(
    value: Optional[Union[str, datetime]],
) -> Optional[datetime]:
    """Convert a stored/validated date-time value into a ``datetime``.

    Validators produce strings like ``2025-01-31 09:00:00``. SQLAlchemy
    needs a ``datetime`` object for a ``DateTime`` column, so repositories
    call this helper before writing.
    """
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    return datetime.fromisoformat(str(value))


def format_datetime(value: Optional[Union[str, datetime]]) -> Optional[str]:
    """Convert a database value back into the project's text format.

    Models keep dates as strings so the rest of the application (and the
    future UI) does not need to know whether the driver returned a
    ``datetime`` object or a string.
    """
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    return str(value)
