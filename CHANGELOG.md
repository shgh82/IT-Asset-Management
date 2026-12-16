# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/),
and the project uses milestone-based versions because it is a course
project rather than a published library.

## [Phase 03] — 2026-12-16

### Added

- Complete Maintenance Management domain model (`app/models/maintenance.py`):
  `MaintenanceRequest`, `MaintenanceEvent`, `MaintenanceDetails`, the
  `MaintenanceCategory` and `MaintenanceEventType` enums, the explicit
  lifecycle transition graph, friendly `MR-000001` reference formatting
  and calculated `duration_minutes`.
- Pure validation module (`app/validators/maintenance_validator.py`) for
  request creation/editing, technician assignment/reassignment, start,
  work recording, completion, cancellation and history filters.
- Maintenance repository (`app/repositories/maintenance_repository.py`)
  with request CRUD, append-only event history, joined equipment/employee
  details and filtered history queries (equipment, date range, status,
  priority, category, technician, requester).
- `MaintenanceService` with the full workflow:
  - create request (equipment becomes `IN_REPAIR`);
  - edit descriptive fields only while `OPEN`;
  - assign/reassign technicians with history;
  - start work and record diagnosis/work/cost/result/timestamps;
  - complete or cancel requests (equipment returns to `IN_STOCK`);
  - read requests/details/events and history reports.
- New `maintenance_events` append-only history table and expanded
  `maintenance_requests` schema: category, requester, technician,
  assigned/started/completed/cancelled timestamps, diagnosis, work
  performed and notes.
- Fresh-schema CHECK constraints for enums, non-negative cost,
  timestamp ordering and status-field consistency; foreign keys use
  `ON DELETE RESTRICT`.
- Partial unique index `uq_active_maintenance_per_equipment` allowing only
  one `OPEN`/`IN_PROGRESS` request per equipment item.
- `DuplicateActiveMaintenanceError` and precise translation of only that
  conflict into `ValidationError`; other database errors stay
  `DatabaseError`.
- Phase 02 integration: assigned/actively assigned equipment cannot enter
  maintenance; `IN_REPAIR` equipment cannot be assigned; completion and
  cancellation free equipment atomically; assignment and maintenance
  histories are preserved.
- `EquipmentService` guards preventing manual creation, status changes or
  retirement of workflow-managed `ASSIGNED`/`IN_REPAIR` equipment.
- Additive, idempotent Phase 01/02 → Phase 03 migration for SQLite and
  PostgreSQL (columns, foreign keys, events table, indexes and partial
  unique index).
- 80 new maintenance tests plus expanded database, migration,
  equipment-service and PostgreSQL integration coverage; PostgreSQL 17
  tests cover full lifecycle, cross-module rules, concurrent create,
  concurrent assign-vs-maintenance and concurrent complete-vs-cancel.
- Phase 03 learning guide, completion report and final audit; updated
  README and demo script.

### Changed

- `app/main.py` demo now runs the maintenance lifecycle after the
  assignment workflow and prints events and equipment maintenance history.
- `Database.initialize()` now reports all columns added by the migration
  (assignment and maintenance columns).
- History events are ordered by append ID for deterministic ordering when
  timestamps are equal.

### Fixed

- Manual equipment CRUD could previously forge or break the `IN_REPAIR`
  state; create/update/deactivate now reject workflow-managed transitions.
- Technician reassignment after work started could previously be recorded
  with `assigned_at` earlier than `started_at`; validation now rejects it
  before any write.
- Legacy maintenance rows receive `category = 'CORRECTIVE'` via the
  additive column default without row rewrites.

### Tests

- SQLite (without `TEST_POSTGRES_URL`): **294 tests discovered — 284
  passed, 10 skipped, 0 failed** (`OK (skipped=10)`).
- Disposable PostgreSQL 17.11: **294 passed, 0 failed, 0 skipped**
  (`OK`).
- `python -m compileall -q app tests`: exit code 0.
- Disposable PostgreSQL container and test schemas removed after
  verification; real `data/` database untouched.

### Known limitations

- Additive migrations cannot add new CHECK constraints to existing
  SQLite/PostgreSQL tables; migrated databases enforce those cross-field
  rules through validators/services and gain the partial unique index and
  foreign keys. Fresh schemas enforce every CHECK constraint.
- Work records are stored as current fields on the request plus
  append-only events; there is no separate parts/labour line-item table.
- `EquipmentService` manual update status checks are not transaction-locked;
  workflow services themselves use transactions and row locks.
- No GUI, dashboard, authentication or CI pipeline was added in this phase.

## [Phase 02] — 2026-12-13

### Added

- Equipment assignment domain model (`app/models/assignment.py`) with
  calculated `ACTIVE` / `OVERDUE` / `RETURNED` status and the five
  delivery/return conditions.
- Assignment repository with per-equipment and per-employee history
  queries, active lists and overdue lookup.
- Assignment validator for create and return requests, including date
  order, condition values, UTC normalization and rejection of a
  caller-supplied status.
- `AssignmentService` with the full workflow:
  - assign an available item to an existing employee;
  - record delivery condition, expected return date and notes;
  - return an item with actual date, condition and notes;
  - list active assignments, histories and overdue assignments.
- Atomic assign/return transactions: the assignment row and equipment
  status always change together, with row locks on PostgreSQL.
- Application-level duplicate-assignment protection plus a database
  partial unique index.
- Equipment-service guards: new items cannot start as `ASSIGNED`, assigned
  items cannot be retired or moved to another status manually.
- PostgreSQL support through SQLAlchemy Core and `psycopg` 3.
- Environment-based database configuration (`APP_ENV`, `DATABASE_URL`,
  legacy `IT_ASSET_MANAGEMENT_DB`) with `.env` support.
- Production guard that rejects SQLite when `APP_ENV=production`.
- Additive migration for Phase 01 databases (four assignment columns and
  two indexes), including rollback documentation.
- `.env.example`, `requirements.txt` dependencies and a broader
  `.gitignore`.
- Optional PostgreSQL integration tests (skipped unless
  `TEST_POSTGRES_URL` is set), including a two-thread concurrency test.
- Phase 02 learning guide, change report, completion report and this
  changelog.
- Updated README, architecture, database design, algorithms and code
  explanation.

### Changed

- Persistence migrated from raw `sqlite3` to **SQLAlchemy Core** while
  keeping dataclasses and the repository/service/validator layering.
- Repositories now accept an optional connection so services can own
  multi-table transactions.
- `Database` replaced `create_connection` / `init_database`; schema is
  defined with SQLAlchemy `Table` objects.
- `app/main.py` now initializes the new database layer and demonstrates
  the assignment lifecycle.
- Existing tests were adapted to the new `Database` API and expanded with
  Phase 02 coverage.

### Fixed

- Assignment history can no longer produce two open assignments for the
  same equipment item.
- Return dates earlier than the assignment date are rejected by both the
  validator and a database CHECK constraint.
- A returned item can no longer be returned a second time.
- Equipment status can no longer contradict assignment history through
  the normal service APIs.

### Security / configuration

- Database credentials are read from environment variables or an
  uncommitted `.env` file; `.env` is ignored by Git.
- `AppConfig.__repr__` masks database passwords.
- Production cannot silently run on a local SQLite file.
- All repository values are bound parameters; DDL uses only constants
  defined in the codebase.

### Tests

- Final local result: **181 tests discovered, 179 executed, 2 skipped**
  (`OK (skipped=2)`), plus a successful `compileall` run.
- The two skipped tests are real PostgreSQL integration tests; they
  require `TEST_POSTGRES_URL` and a running server, which was not
  available in the development environment.

### Known limitations

- Live PostgreSQL execution was not verified locally. The schema and
  code are portable, but the completion report marks this as **not
  tested** rather than claiming success.
- The migration adds columns/indexes but cannot add the new CHECK
  constraints to an existing SQLite table; validators and services still
  enforce those rules.
- Maintenance, employee/department management workflows, dashboards,
  reports and the GUI remain future milestones.

## [Phase 01] — earlier

### Added

- Layered application core: config, models, repositories, validators and
  services.
- Five-table SQLite schema: equipment, departments, employees,
  assignments, maintenance_requests.
- Equipment management: create, read, list, search, filter, update and
  soft delete.
- Department and employee repositories.
- 85 automated tests, demo script and initial documentation.
