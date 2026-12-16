# IT Asset & Maintenance Management System

A local desktop application core (no GUI yet) for managing an
organization's IT equipment and its lifecycle: inventory, assignment
history, maintenance records and reports. The primary user is the IT
administrator.

**Current state:** *Phase 03 — Maintenance Management* completed.
The application now supports the full asset, assignment and maintenance
lifecycles: maintenance requests with explicit status transitions,
technician assignment/reassignment history, diagnosis/work/cost/result
recording, calculated repair duration, history reports, PostgreSQL-safe
transactions and row locking, and a test suite of **294 tests**. All 294
pass when `TEST_POSTGRES_URL` points to a disposable PostgreSQL database;
without it, 284 pass and the 10 PostgreSQL integration tests skip by
design. See the [final Phase 03 audit](docs/PHASE_03_FINAL_AUDIT.md) and
the [Phase 03 completion report](docs/PHASE_03_COMPLETION_REPORT.md).

## Implemented features

### Phase 03 — Maintenance management

- Create maintenance requests for available (`IN_STOCK`) equipment with
  description, category (`PREVENTIVE`, `CORRECTIVE`, `EMERGENCY`,
  `INSPECTION`), priority (`LOW`, `MEDIUM`, `HIGH`), optional requesting
  employee, notes and UTC timestamps.
- Explicit lifecycle only: `OPEN -> IN_PROGRESS -> COMPLETED` or
  `OPEN`/`IN_PROGRESS -> CANCELLED`; `COMPLETED` and `CANCELLED` are
  terminal. Direct status input is rejected.
- Edit descriptive request fields only while `OPEN`.
- Assign and reassign technicians; every assignment/reassignment is kept
  in append-only `maintenance_events` history, and technician history
  includes requests the technician was reassigned away from.
- Record diagnosis, work performed, repair cost, repair date and repair
  result; start/completion timestamps and calculated `duration_minutes`.
- Complete with a required `repair_result` (supplied at completion or
  recorded earlier) or cancel from `OPEN`/`IN_PROGRESS`; both free the
  equipment to `IN_STOCK`.
- Filterable maintenance history by equipment, date range, status,
  priority, category, technician and requesting employee, with joined
  asset/employee display names.
- Phase 02 integration: equipment under maintenance cannot be assigned;
  assigned or actively assigned equipment cannot enter maintenance;
  assignment history is preserved; workflow-managed `IN_REPAIR` /
  `ASSIGNED` states cannot be forged through manual equipment CRUD.
- Transaction-safe workflows with PostgreSQL row locks and partial unique
  index guaranteeing at most one active maintenance request per equipment
  item, plus database CHECK constraints on fresh schemas.

### Phase 02 — Assignment management

- Assign one available equipment item to one existing employee.
- Record delivery condition (`NEW`, `GOOD`, `FAIR`, `POOR`, `DAMAGED`),
  optional expected return date and notes.
- Return an assignment with actual return date/time, return condition and
  return notes.
- Calculated status `ACTIVE`, `OVERDUE` or `RETURNED` — derived from the
  dates, never stored, so status can never contradict history.
- Per-equipment history and per-employee history (with asset/employee
  names joined for display).
- Overdue report for a chosen day.
- Business protection: retired or in-repair equipment cannot be assigned;
  duplicate open assignments are rejected; assigned equipment cannot be
  retired or have its status changed manually.
- Transaction-safe assign/return operations: assignment row and equipment
  status always change together.
- Database-level guarantee of at most one open assignment per equipment
  item (partial unique index), plus row locking on PostgreSQL.

### Phase 01 — Foundation and asset management

- Layered core: config → models → repositories → validators → services.
- Equipment create, read, list, search, filter, update and soft delete
  (retire).
- Departments and employees repositories with foreign-key protection.
- Schema for assignments and maintenance requests with constraints.

## Technology stack

- Python **3.11+** (verified with Python 3.15).
- **SQLAlchemy Core 2.x** — one portable SQL layer for both databases;
  the ORM is intentionally not used.
- **PostgreSQL** (via `psycopg` 3) as the production database.
- **SQLite** for local development and automated tests.
- `unittest` for tests; no web framework and no GUI yet.

## Project structure

```
IT-Asset-Management/
├── app/
│   ├── main.py                  # demo: wires all layers together
│   ├── core/
│   │   ├── config.py            # environment, database URL, production guard
│   │   ├── database.py          # SQLAlchemy tables, engine, connections
│   │   ├── migrations.py        # additive Phase 01/02 → Phase 03 upgrade
│   │   └── exceptions.py        # shared application exceptions
│   ├── models/                  # dataclasses + enums (equipment, assignment, maintenance)
│   ├── repositories/
│   │   ├── base.py              # shared connection/transaction helpers
│   │   ├── equipment_repository.py
│   │   ├── employee_repository.py
│   │   ├── department_repository.py
│   │   ├── assignment_repository.py
│   │   └── maintenance_repository.py
│   ├── validators/              # pure input validation
│   │   ├── equipment_validator.py
│   │   ├── assignment_validator.py
│   │   └── maintenance_validator.py
│   └── services/                # business rules and workflows
│       ├── equipment_service.py
│       ├── assignment_service.py
│       └── maintenance_service.py
├── data/                        # SQLite file lives here (gitignored)
├── tests/                       # 294 unittest tests, isolated databases
├── docs/                        # architecture, database, algorithms, guides
├── requirements.txt
├── .env.example
└── CHANGELOG.md
```

## Setup

1. Install Python 3.11 or newer.
2. Install the dependencies:

   ```powershell
   python -m pip install -r requirements.txt
   ```

3. **Development (default):** nothing else is required. The application
   creates `data/it_asset_management.db` automatically.

4. **Production:** provide PostgreSQL credentials through environment
   variables (or a local, uncommitted `.env` file):

   ```powershell
   $env:APP_ENV = "production"
   $env:DATABASE_URL = "postgresql+psycopg://it_admin:CHANGE_ME@localhost:5432/it_asset_management"
   ```

   Copy `.env.example` to `.env` as a template. **Never commit `.env` or
   real passwords.** Production mode refuses to start with SQLite.

### Database configuration

| Environment variable | Purpose | Default |
|---|---|---|
| `DATABASE_URL` | Full SQLAlchemy URL | SQLite file in `data/` |
| `APP_ENV` | `development`, `testing` or `production` | `development` |
| `IT_ASSET_MANAGEMENT_DB` | Legacy Phase 01 SQLite path override (still supported) | — |
| `TEST_POSTGRES_URL` | Disposable database for the optional PostgreSQL integration tests | — |

Resolution order: `DATABASE_URL` → `IT_ASSET_MANAGEMENT_DB` → default
SQLite file. A local `.env` file is loaded only if the real environment
does not already define the variable.

## Run the demo

```powershell
python -m app.main
```

The demo creates sample master data and equipment when missing, then runs
the Phase 02 and Phase 03 workflows: assign a laptop, list active
assignments, return it, show equipment/employee assignment history and
the overdue report; then create a monitor maintenance request, assign a
technician, start work, record work, complete it and show its events and
equipment maintenance history. It is safe to run repeatedly and does not
modify workflows belonging to other users.

Choose another SQLite file without changing code:

```powershell
$env:IT_ASSET_MANAGEMENT_DB = "C:\path\to\other.db"
python -m app.main
```

## Upgrading a Phase 01/02 database

Starting the application runs `Database.initialize()`:

1. `metadata.create_all()` creates any missing tables (including
   `maintenance_events` on a Phase 02 database).
2. `migrate_schema()` adds missing assignment columns (for Phase 01
   databases) and the maintenance columns:
   `category` (default `CORRECTIVE`), `requested_by_employee_id`,
   `assigned_technician_id`, `technician_assigned_at`, `started_at`,
   `completed_at`, `cancelled_at`, `diagnosis`, `work_performed`, `notes`.
3. It ensures the complete assignment, maintenance and maintenance-event
   index sets (including both partial unique indexes).

No row is deleted or rewritten; legacy maintenance rows receive category
`CORRECTIVE` from the column default. The migration is verified on
SQLite and PostgreSQL legacy schemas and is idempotent. Migrated tables
do not gain the new CHECK constraints (SQLite/portable additive
limitation); validators/services still enforce them and fresh schemas
include all constraints. See
[DATABASE_DESIGN.md § Migration](docs/DATABASE_DESIGN.md#12-migration-from-phase-01)
for Phase 02 background.

## Run the tests

```powershell
python -m unittest discover -v
```

Expected local result without PostgreSQL:

```
Ran 294 tests in ...s
OK (skipped=10)
```

(284 passed, 10 skipped; the skipped tests are all PostgreSQL integration
tests.)

Every test uses its own temporary SQLite database (or a temporary
PostgreSQL schema); the application database in `data/` is never modified.

### Optional PostgreSQL integration tests

The tests create and drop unique temporary schemas, so
`TEST_POSTGRES_URL` must point at a disposable test database:

```powershell
$env:TEST_POSTGRES_URL = "postgresql+psycopg://user:pass@localhost:5432/it_asset_management_test"
python -m unittest tests.test_postgres_integration -v
```

Without `TEST_POSTGRES_URL` the 10 PostgreSQL tests are skipped with an
explicit reason. The final Phase 03 audit ran all 294 tests successfully
against a disposable PostgreSQL 17.11 container: **294 passed** (see
[PHASE_03_FINAL_AUDIT.md](docs/PHASE_03_FINAL_AUDIT.md)). The container
and temporary schemas were removed afterwards.

Compile check (optional):

```powershell
python -m compileall -q app tests
```

## Milestone status

| Scope | State |
|---|---|
| Equipment module: create, read, list, search, filter, update, retire | done |
| Assignment module: assign, return, overdue, equipment/employee history | done |
| Maintenance module: requests, lifecycle, technician history, work records, history queries | done |
| Maintenance Phase 02 integration and concurrency protection | done (transactions + row locks + partial unique index) |
| Maintenance database constraints and additive migration | done (fresh-schema CHECK constraints; migration adds columns/FKs/indexes) |
| PostgreSQL production configuration and driver | implemented and live-verified with PostgreSQL 17.11 |
| SQLite development/tests | done |
| Legacy Phase 01/02 database migration | done and verified on SQLite and PostgreSQL copies/schemas |
| Employee/department management UI/workflow | not yet (repositories only) |
| Dashboard / reports UI | not yet |
| Graphical user interface | not yet (by design) |

## Documentation

- [Final Phase 03 audit](docs/PHASE_03_FINAL_AUDIT.md)
- [Phase 03 completion report](docs/PHASE_03_COMPLETION_REPORT.md)
- [Phase 03 learning guide](docs/PHASE_03_LEARNING_GUIDE.md)
- [Final Phase 02 audit](docs/PHASE_02_FINAL_AUDIT.md)
- [Phase 02 change report](docs/PHASE_02_CHANGE_REPORT.md)
- [Phase 02 learning guide](docs/PHASE_02_LEARNING_GUIDE.md)
- [Architecture](docs/ARCHITECTURE.md)
- [Database design](docs/DATABASE_DESIGN.md)
- [Algorithms and logic](docs/ALGORITHMS.md)
- [Code explanation](docs/CODE_EXPLANATION.md)
- [Changelog](CHANGELOG.md)
- [Phase 01 milestone report](docs/MILESTONE_01_REPORT.md)
