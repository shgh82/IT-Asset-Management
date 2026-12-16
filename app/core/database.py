"""
Database engine, schema definition and connection management.

The project uses **SQLAlchemy Core** instead of writing SQLite-specific
SQL by hand. Core gives us:

- one portable SQL dialect for **PostgreSQL (production)** and
  **SQLite (development/tests)**,
- real transactions and connection pooling,
- named constraints and indexes that are created once and kept in sync
  with the table definitions below.

The ORM is deliberately not used: the project already has simple
dataclasses in ``app/models`` and repositories that convert database rows
into those dataclasses. Keeping that structure avoids a large rewrite and
is easier to explain.

All tables are defined once in this module. Repositories import these
table objects, so a column name exists in exactly one place.
"""

from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, Optional

from sqlalchemy import (
    CheckConstraint,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    create_engine,
    event,
    func,
)
from sqlalchemy.engine import Connection, Engine, make_url
from sqlalchemy.exc import ArgumentError

from app.core.exceptions import ConfigurationError
from app.models.assignment import (
    DEFAULT_DELIVERY_CONDITION,
    EquipmentCondition,
)
from app.models.department import (
    DEFAULT_DEPARTMENT_STATUS,
    DepartmentStatus,
)
from app.models.employee import (
    DEFAULT_EMPLOYEE_STATUS,
    EmployeeStatus,
)
from app.models.equipment import (
    DEFAULT_EQUIPMENT_STATUS,
    EquipmentCategory,
    EquipmentStatus,
)
from app.models.maintenance import (
    DEFAULT_MAINTENANCE_CATEGORY,
    DEFAULT_MAINTENANCE_PRIORITY,
    DEFAULT_MAINTENANCE_STATUS,
    MaintenanceCategory,
    MaintenanceEventType,
    MaintenancePriority,
    MaintenanceStatus,
)

#: Shared metadata object; every table below is registered on it.
metadata = MetaData()


def _fixed_values(enum_class) -> str:
    """Return an enum's values as a quoted SQL list.

    Example: ``EquipmentStatus`` becomes
    ``'IN_STOCK', 'ASSIGNED', 'IN_REPAIR', 'RETIRED'``.

    The values come from our own enums, never from user input, so putting
    them into the CHECK constraint text is safe.
    """
    return ", ".join(f"'{item.value}'" for item in enum_class)


#: SQLAlchemy table objects. The names and constraints match the schema
#: described in docs/DATABASE_DESIGN.md.
equipment = Table(
    "equipment",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("asset_code", String, nullable=False, unique=True),
    Column("name", String, nullable=False),
    Column("category", String, nullable=False),
    Column("brand", String, nullable=True),
    Column("model", String, nullable=True),
    Column("serial_number", String, nullable=True),
    Column("purchase_date", String, nullable=False),
    Column("purchase_price", Float, nullable=True),
    Column("warranty_expiry", String, nullable=True),
    Column("location", String, nullable=True),
    Column(
        "status",
        String,
        nullable=False,
        server_default=DEFAULT_EQUIPMENT_STATUS,
    ),
    Column(
        "created_at",
        DateTime,
        nullable=False,
        server_default=func.now(),
    ),
    Column(
        "updated_at",
        DateTime,
        nullable=False,
        server_default=func.now(),
    ),
    CheckConstraint(
        f"category IN ({_fixed_values(EquipmentCategory)})",
        name="ck_equipment_category",
    ),
    CheckConstraint(
        f"status IN ({_fixed_values(EquipmentStatus)})",
        name="ck_equipment_status",
    ),
    CheckConstraint(
        "purchase_price IS NULL OR purchase_price >= 0",
        name="ck_equipment_price",
    ),
)

departments = Table(
    "departments",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("name", String, nullable=False, unique=True),
    Column("description", Text, nullable=True),
    Column(
        "status",
        String(20),
        nullable=False,
        server_default=DEFAULT_DEPARTMENT_STATUS,
    ),
    Column(
        "created_at",
        DateTime,
        nullable=False,
        server_default=func.now(),
    ),
    Column(
        "updated_at",
        DateTime,
        nullable=False,
        server_default=func.now(),
    ),
    CheckConstraint(
        f"status IN ({_fixed_values(DepartmentStatus)})",
        name="ck_departments_status",
    ),
)

employees = Table(
    "employees",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("employee_code", String, nullable=False, unique=True),
    Column("full_name", String, nullable=False),
    Column("phone", String, nullable=True),
    Column(
        "department_id",
        Integer,
        ForeignKey("departments.id", ondelete="RESTRICT"),
        nullable=False,
    ),
    Column(
        "status",
        String(20),
        nullable=False,
        server_default=DEFAULT_EMPLOYEE_STATUS,
    ),
    Column(
        "created_at",
        DateTime,
        nullable=False,
        server_default=func.now(),
    ),
    Column(
        "updated_at",
        DateTime,
        nullable=False,
        server_default=func.now(),
    ),
    CheckConstraint(
        f"status IN ({_fixed_values(EmployeeStatus)})",
        name="ck_employees_status",
    ),
)

assignments = Table(
    "assignments",
    metadata,
    Column("id", Integer, primary_key=True),
    Column(
        "equipment_id",
        Integer,
        ForeignKey("equipment.id", ondelete="RESTRICT"),
        nullable=False,
    ),
    Column(
        "employee_id",
        Integer,
        ForeignKey("employees.id", ondelete="RESTRICT"),
        nullable=False,
    ),
    Column(
        "assigned_at",
        DateTime,
        nullable=False,
        server_default=func.now(),
    ),
    Column("returned_at", DateTime, nullable=True),
    Column("expected_return_date", String(10), nullable=True),
    Column(
        "condition_at_delivery",
        String(20),
        nullable=False,
        server_default=DEFAULT_DELIVERY_CONDITION,
    ),
    Column("condition_at_return", String(20), nullable=True),
    Column("notes", Text, nullable=True),
    Column("return_notes", Text, nullable=True),
    CheckConstraint(
        f"condition_at_delivery IN ({_fixed_values(EquipmentCondition)})",
        name="ck_assignments_delivery_condition",
    ),
    CheckConstraint(
        "condition_at_return IS NULL OR "
        f"condition_at_return IN ({_fixed_values(EquipmentCondition)})",
        name="ck_assignments_return_condition",
    ),
    # A return can never happen before the assignment started.
    CheckConstraint(
        "returned_at IS NULL OR returned_at >= assigned_at",
        name="ck_assignments_return_after_assignment",
    ),
)

# An equipment item may appear in only ONE assignment that has not been
# returned yet. Rows with returned_at filled in (history) are ignored by
# this rule, which is why it is a partial unique index. PostgreSQL and
# SQLite both support partial indexes.
Index(
    "uq_active_assignment_per_equipment",
    assignments.c.equipment_id,
    unique=True,
    sqlite_where=assignments.c.returned_at.is_(None),
    postgresql_where=assignments.c.returned_at.is_(None),
)

maintenance_requests = Table(
    "maintenance_requests",
    metadata,
    Column("id", Integer, primary_key=True),
    Column(
        "equipment_id",
        Integer,
        ForeignKey("equipment.id", ondelete="RESTRICT"),
        nullable=False,
    ),
    Column("description", Text, nullable=False),
    Column(
        "category",
        String(20),
        nullable=False,
        server_default=DEFAULT_MAINTENANCE_CATEGORY,
    ),
    Column(
        "priority",
        String(20),
        nullable=False,
        server_default=DEFAULT_MAINTENANCE_PRIORITY,
    ),
    Column(
        "status",
        String(20),
        nullable=False,
        server_default=DEFAULT_MAINTENANCE_STATUS,
    ),
    Column(
        "reported_at",
        DateTime,
        nullable=False,
        server_default=func.now(),
    ),
    Column(
        "requested_by_employee_id",
        Integer,
        ForeignKey("employees.id", ondelete="RESTRICT"),
        nullable=True,
    ),
    Column(
        "assigned_technician_id",
        Integer,
        ForeignKey("employees.id", ondelete="RESTRICT"),
        nullable=True,
    ),
    Column("technician_assigned_at", DateTime, nullable=True),
    Column("started_at", DateTime, nullable=True),
    Column("completed_at", DateTime, nullable=True),
    Column("cancelled_at", DateTime, nullable=True),
    Column("diagnosis", Text, nullable=True),
    Column("work_performed", Text, nullable=True),
    Column("repair_date", String, nullable=True),
    Column("repair_result", Text, nullable=True),
    Column("repair_cost", Float, nullable=True),
    Column("notes", Text, nullable=True),
    CheckConstraint(
        f"category IN ({_fixed_values(MaintenanceCategory)})",
        name="ck_maintenance_category",
    ),
    CheckConstraint(
        f"priority IN ({_fixed_values(MaintenancePriority)})",
        name="ck_maintenance_priority",
    ),
    CheckConstraint(
        f"status IN ({_fixed_values(MaintenanceStatus)})",
        name="ck_maintenance_status",
    ),
    CheckConstraint(
        "repair_cost IS NULL OR repair_cost >= 0",
        name="ck_maintenance_cost",
    ),
    # Completion can never happen without a start, nor before the start.
    CheckConstraint(
        "completed_at IS NULL OR "
        "(started_at IS NOT NULL AND completed_at >= started_at)",
        name="ck_maintenance_completed_after_started",
    ),
    # A cancellation can never happen before the request was reported.
    CheckConstraint(
        "cancelled_at IS NULL OR cancelled_at >= reported_at",
        name="ck_maintenance_cancelled_after_reported",
    ),
    # A technician timestamp only makes sense together with a technician.
    CheckConstraint(
        "technician_assigned_at IS NULL "
        "OR assigned_technician_id IS NOT NULL",
        name="ck_maintenance_technician_timestamp",
    ),
    # Work cannot start before the request was reported, and an assignment
    # cannot be recorded before the request existed.
    CheckConstraint(
        "started_at IS NULL OR started_at >= reported_at",
        name="ck_maintenance_started_after_reported",
    ),
    CheckConstraint(
        "technician_assigned_at IS NULL "
        "OR technician_assigned_at >= reported_at",
        name="ck_maintenance_technician_after_reported",
    ),
    # Started work always has a technician and can never be cancelled before
    # it started (applies to an IN_PROGRESS -> CANCELLED row).
    CheckConstraint(
        "started_at IS NULL OR assigned_technician_id IS NOT NULL",
        name="ck_maintenance_started_technician",
    ),
    CheckConstraint(
        "started_at IS NULL OR cancelled_at IS NULL "
        "OR cancelled_at >= started_at",
        name="ck_maintenance_cancelled_after_started",
    ),
    # The stored status must agree with the timestamps/required fields.
    CheckConstraint(
        "status <> 'OPEN' OR "
        "(started_at IS NULL AND completed_at IS NULL "
        "AND cancelled_at IS NULL)",
        name="ck_maintenance_open_fields",
    ),
    CheckConstraint(
        "status <> 'IN_PROGRESS' OR "
        "(started_at IS NOT NULL AND assigned_technician_id IS NOT NULL "
        "AND completed_at IS NULL AND cancelled_at IS NULL)",
        name="ck_maintenance_in_progress_fields",
    ),
    CheckConstraint(
        "status <> 'COMPLETED' OR "
        "(started_at IS NOT NULL AND completed_at IS NOT NULL "
        "AND repair_result IS NOT NULL "
        "AND assigned_technician_id IS NOT NULL "
        "AND cancelled_at IS NULL)",
        name="ck_maintenance_completed_fields",
    ),
    CheckConstraint(
        "status <> 'CANCELLED' OR "
        "(cancelled_at IS NOT NULL AND completed_at IS NULL)",
        name="ck_maintenance_cancelled_fields",
    ),
)

# One device may have many historical requests, but only ONE request may be
# active (OPEN or IN_PROGRESS) at a time. Completed/cancelled rows are
# ignored by this partial unique index, exactly like the assignment history
# index.
Index(
    "uq_active_maintenance_per_equipment",
    maintenance_requests.c.equipment_id,
    unique=True,
    sqlite_where=(
        maintenance_requests.c.status.in_(
            [
                MaintenanceStatus.OPEN.value,
                MaintenanceStatus.IN_PROGRESS.value,
            ]
        )
    ),
    postgresql_where=(
        maintenance_requests.c.status.in_(
            [
                MaintenanceStatus.OPEN.value,
                MaintenanceStatus.IN_PROGRESS.value,
            ]
        )
    ),
)

maintenance_events = Table(
    "maintenance_events",
    metadata,
    Column("id", Integer, primary_key=True),
    Column(
        "maintenance_request_id",
        Integer,
        ForeignKey("maintenance_requests.id", ondelete="RESTRICT"),
        nullable=False,
    ),
    Column("event_type", String(30), nullable=False),
    Column("from_status", String(20), nullable=True),
    Column("to_status", String(20), nullable=True),
    Column(
        "technician_id",
        Integer,
        ForeignKey("employees.id", ondelete="RESTRICT"),
        nullable=True,
    ),
    Column("notes", Text, nullable=True),
    Column(
        "occurred_at",
        DateTime,
        nullable=False,
        server_default=func.now(),
    ),
    CheckConstraint(
        f"event_type IN ({_fixed_values(MaintenanceEventType)})",
        name="ck_maintenance_events_type",
    ),
    CheckConstraint(
        "from_status IS NULL OR "
        f"from_status IN ({_fixed_values(MaintenanceStatus)})",
        name="ck_maintenance_events_from_status",
    ),
    CheckConstraint(
        "to_status IS NULL OR "
        f"to_status IN ({_fixed_values(MaintenanceStatus)})",
        name="ck_maintenance_events_to_status",
    ),
)

# Indexes for columns that are searched or joined often.
Index("idx_equipment_status", equipment.c.status)
Index("idx_equipment_category", equipment.c.category)
Index("idx_departments_status", departments.c.status)
Index("idx_employees_department", employees.c.department_id)
Index("idx_employees_status", employees.c.status)
Index("idx_assignments_equipment", assignments.c.equipment_id)
Index("idx_assignments_employee", assignments.c.employee_id)
Index("idx_assignments_expected_return", assignments.c.expected_return_date)
Index("idx_maintenance_equipment", maintenance_requests.c.equipment_id)
Index("idx_maintenance_status", maintenance_requests.c.status)
Index("idx_maintenance_priority", maintenance_requests.c.priority)
Index("idx_maintenance_category", maintenance_requests.c.category)
Index(
    "idx_maintenance_technician",
    maintenance_requests.c.assigned_technician_id,
)
Index(
    "idx_maintenance_requested_by",
    maintenance_requests.c.requested_by_employee_id,
)
Index("idx_maintenance_reported_at", maintenance_requests.c.reported_at)
Index(
    "idx_maintenance_events_request",
    maintenance_events.c.maintenance_request_id,
)
Index(
    "idx_maintenance_events_technician",
    maintenance_events.c.technician_id,
)
Index(
    "idx_maintenance_events_occurred_at",
    maintenance_events.c.occurred_at,
)


def _enable_sqlite_foreign_keys(dbapi_connection, connection_record) -> None:
    """Switch foreign-key enforcement on for every SQLite connection.

    SQLite disables foreign keys by default. ``PRAGMA foreign_keys`` is a
    property of each connection, not of the database file, so this hook
    runs for every new connection created by the engine.
    """
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys = ON")
    cursor.close()


def _set_postgres_utc(dbapi_connection, connection_record) -> None:
    """Make every PostgreSQL session use UTC.

    Timestamp columns are stored without a timezone. Pinning the session
    to UTC makes database defaults such as ``now()`` consistent with the
    UTC date/time strings produced by the validators, independent of the
    server's local timezone setting.
    """
    cursor = dbapi_connection.cursor()
    cursor.execute("SET TIME ZONE 'UTC'")
    cursor.close()


class Database:
    """Owns the SQLAlchemy engine and hands out short-lived connections.

    Usage patterns:

    - read::

          with database.connect() as connection:
              connection.execute(...)

    - write (one transaction)::

          with database.transaction() as connection:
              connection.execute(...)
              # commit happens automatically when the block ends

    Repositories accept an optional ``connection``. When a service needs
    several repository calls to succeed or fail together, it opens one
    ``database.transaction()`` and passes that connection to every call.
    """

    def __init__(
        self,
        database_url: str,
        connect_args: Optional[dict] = None,
    ) -> None:
        """Create an engine for ``database_url``.

        Args:
            database_url: SQLAlchemy URL, e.g. ``sqlite:///data/app.db``
                or ``postgresql+psycopg://user:pass@host/db``.
            connect_args: Optional driver-specific arguments. The
                PostgreSQL integration tests use this to select a
                temporary schema; normal application code does not need
                it.
        """
        if not database_url or not str(database_url).strip():
            raise ConfigurationError("A database URL is required.")

        try:
            url = make_url(database_url)
        except ArgumentError as error:
            raise ConfigurationError(
                "DATABASE_URL is not a valid SQLAlchemy URL."
            ) from error

        # For a file-based SQLite database the parent folder must exist
        # before SQLite can create the file.
        if url.get_backend_name() == "sqlite":
            database_file = url.database
            if database_file and database_file != ":memory:":
                Path(database_file).parent.mkdir(parents=True, exist_ok=True)

        self._engine = create_engine(
            database_url,
            pool_pre_ping=True,
            connect_args=connect_args or {},
        )

        if self._engine.dialect.name == "sqlite":
            event.listen(self._engine, "connect", _enable_sqlite_foreign_keys)
        elif self._engine.dialect.name == "postgresql":
            event.listen(self._engine, "connect", _set_postgres_utc)

    @property
    def engine(self) -> Engine:
        """Return the underlying SQLAlchemy engine (used by tests/tools)."""
        return self._engine

    @property
    def dialect_name(self) -> str:
        """Return ``sqlite`` or ``postgresql`` for the active engine."""
        return self._engine.dialect.name

    def initialize(self) -> list[str]:
        """Create missing tables and apply additive schema migrations.

        ``metadata.create_all`` is idempotent: existing tables are left
        untouched, while missing tables (such as ``maintenance_events`` on a
        Phase 02 database) are created. The additive migration in
        ``app/core/migrations.py`` then adds any columns/indexes that an
        older database is missing without deleting or rewriting rows.

        Returns the list of columns added by the migration (empty for a
        fresh or already upgraded database).
        """
        metadata.create_all(self._engine)

        # Imported here to keep the module dependency one-way and to make
        # the migration step easy to find.
        from app.core.migrations import migrate_schema

        return migrate_schema(self._engine)

    @contextmanager
    def connect(self) -> Iterator[Connection]:
        """Open a read connection and close it when the block ends."""
        with self._engine.connect() as connection:
            yield connection

    @contextmanager
    def transaction(self) -> Iterator[Connection]:
        """Open a transaction: commit on success, rollback on error."""
        with self._engine.begin() as connection:
            yield connection

    def dispose(self) -> None:
        """Close pooled connections (important on Windows tests)."""
        self._engine.dispose()


#: Public names of this module. Repositories import the table objects;
#: tests use the tables and ``metadata`` to verify the schema.
__all__ = [
    "Database",
    "assignments",
    "departments",
    "employees",
    "equipment",
    "maintenance_events",
    "maintenance_requests",
    "metadata",
]
