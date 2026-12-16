# IT Asset & Maintenance Management System

A local desktop application core (no GUI yet) for managing an
organization's IT equipment and its lifecycle: inventory, assignment
history, maintenance records and reports. The primary user is the IT
administrator.

**Current state:** *Phase 04 — Employee & Department Management* completed.
The application now has complete employee and department management
workflows on top of the asset, assignment and maintenance lifecycles:
department and employee search/filtering, explicit `ACTIVE`/`INACTIVE`
lifecycles, enforced `ACTIVE` employee eligibility for new equipment
assignments and maintenance technician roles, history-preserving transfers
and safe deletion, PostgreSQL-safe row locking and a test suite of
**447 tests**. All 447 pass when `TEST_POSTGRES_URL` points to a disposable
PostgreSQL database; without it, 431 pass and the 16 PostgreSQL integration
tests skip by design. See the [final Phase 04 audit](docs/PHASE_04_FINAL_AUDIT.md),
the [Phase 04 completion report](docs/PHASE_04_COMPLETION_REPORT.md) and the
[Phase 04 learning guide](docs/PHASE_04_LEARNING_GUIDE.md).

## Implemented features

### Phase 04 — Employee & department management

- Department management: create, read, list, search and filter departments;
  optional `description`; update name/description; explicit `ACTIVE` /
  `INACTIVE` lifecycle (`deactivate_department` / `reactivate_department`,
  with `activate_department` alias); unique names.
- Employee management: create, read, list, search and filter employees with
  joined department names (`EmployeeDetails`); optional `phone`; update
  descriptive fields or transfer departments; explicit `ACTIVE` / `INACTIVE`
  lifecycle (`deactivate_employee` / `reactivate_employee`); unique employee
  codes.
- Lifecycle guardrails: `status` can never be set through normal update
  validators; new employees, employee transfers and reactivations require an
  existing `ACTIVE` department; in-place edits remain possible in an inactive
  department; department deactivation is blocked while `ACTIVE` employees
  belong; department deletion is blocked while any employee belongs.
- History-preserving employee protections: deactivation is blocked while the
  employee holds unreturned equipment or is the current technician on an
  `OPEN`/`IN_PROGRESS` maintenance request; safe deletion is blocked when any
  assignment, maintenance request or maintenance event refers to the
  employee; transfers never rewrite assignment or maintenance history.
- Phase 02/03 integration: inactive employees cannot receive new equipment
  assignments or be assigned/reassigned as maintenance technicians; returns,
  history reads and requester-only maintenance records continue to work.
- Concurrency protection on PostgreSQL: employee/department row locks,
  equipment-first then employee lock ordering (preventing an
  assignment-vs-maintenance deadlock), precise duplicate-code/name conflict
  translation, and two-thread tests for duplicate employee creation,
  deactivation-vs-assignment and department-deactivation-vs-hiring races.
- Additive, idempotent SQLite/PostgreSQL migration from Phase 01/02/03
  schemas (`description`, `status`, timestamps and indexes); fresh schemas
  include `ck_departments_status` / `ck_employees_status` CHECK constraints.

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
│   │   ├── migrations.py        # additive Phase 01/02/03 → Phase 04 upgrade
│   │   └── exceptions.py        # shared application exceptions
│   ├── models/                  # dataclasses + enums (equipment, assignment, maintenance, employee, department)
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
│   │   ├── maintenance_validator.py
│   │   ├── employee_validator.py
│   │   └── department_validator.py
│   └── services/                # business rules and workflows
│       ├── equipment_service.py
│       ├── assignment_service.py
│       ├── maintenance_service.py
│       ├── employee_service.py
│       └── department_service.py
├── data/                        # SQLite file lives here (gitignored)
├── tests/                       # 447 unittest tests, isolated databases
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
modify workflows belonging to other users. Phase 04 adds no new demo steps;
existing rows remain compatible through model defaults and the additive
migration.

Choose another SQLite file without changing code:

```powershell
$env:IT_ASSET_MANAGEMENT_DB = "C:\path\to\other.db"
python -m app.main
```

## Upgrading a Phase 01/02/03 database

Starting the application runs `Database.initialize()`:

1. `metadata.create_all()` creates any missing tables (including
   `maintenance_events` on a Phase 02 database).
2. `migrate_schema()` adds missing assignment columns (for Phase 01
   databases), the maintenance columns (`category` default `CORRECTIVE`,
   `requested_by_employee_id`, `assigned_technician_id`,
   `technician_assigned_at`, `started_at`, `completed_at`, `cancelled_at`,
   `diagnosis`, `work_performed`, `notes`) and the Phase 04 master-data
   columns:
   - `departments`: `description`, `status` (default `'ACTIVE'`),
     `created_at`, `updated_at`;
   - `employees`: `status` (default `'ACTIVE'`), `created_at`,
     `updated_at`.
3. It ensures the complete assignment, maintenance and maintenance-event
   index sets (including both partial unique indexes) plus Phase 04 indexes
   `idx_departments_status`, `idx_employees_department` and
   `idx_employees_status`.

No row is deleted or rewritten; legacy maintenance rows receive category
`CORRECTIVE` from the column default, and legacy department/employee rows
receive `status = 'ACTIVE'` with `NULL` description/timestamps because the
older schemas did not record those facts. The migration is verified on
SQLite (Phase 01/02/03 legacy schemas) and PostgreSQL (legacy schema
upgrade) and is idempotent. Migrated tables do not gain the new CHECK
constraints (SQLite/portable additive limitation); validators/services still
enforce them and fresh schemas include all constraints. See
[DATABASE_DESIGN.md § Migration](docs/DATABASE_DESIGN.md#12-migration-from-phase-01)
for Phase 02 background and the
[Phase 04 completion report § 4.4](docs/PHASE_04_COMPLETION_REPORT.md) for
Phase 04 migration and rollback guidance.

## Run the tests

```powershell
python -m unittest discover -v
```

Expected local result without PostgreSQL:

```
Ran 447 tests in ...s
OK (skipped=16)
```

(431 passed, 16 skipped; the skipped tests are all PostgreSQL integration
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

Without `TEST_POSTGRES_URL` the 16 PostgreSQL tests are skipped with an
explicit reason. The final Phase 04 audit ran all 447 tests successfully
against a disposable PostgreSQL 17.11 container: **447 passed** (see
[PHASE_04_FINAL_AUDIT.md](docs/PHASE_04_FINAL_AUDIT.md)). The container
and temporary schemas were removed afterwards.

Compile check (optional):

```powershell
python -m compileall -q app tests
```

## Milestone status

| Scope | State |
|---|---|
| Employee/department module: create, read, list, search, filter, update, lifecycle, safe delete | done (backend services) |
| Employee/department integration with assignment/maintenance eligibility and history preservation | done (row locks + equipment → employee lock order) |
| Employee/department database constraints and additive migration | done (fresh-schema CHECK constraints; migration adds columns/indexes) |
| Equipment module: create, read, list, search, filter, update, retire | done |
| Assignment module: assign, return, overdue, equipment/employee history | done |
| Maintenance module: requests, lifecycle, technician history, work records, history queries | done |
| Maintenance Phase 02 integration and concurrency protection | done (transactions + row locks + partial unique index) |
| Maintenance database constraints and additive migration | done (fresh-schema CHECK constraints; migration adds columns/FKs/indexes) |
| PostgreSQL production configuration and driver | implemented and live-verified with PostgreSQL 17.11 |
| SQLite development/tests | done |
| Legacy Phase 01/02/03 database migration | done and verified on SQLite and PostgreSQL copies/schemas |
| Employee/department management UI | not yet |
| Dashboard / reports UI | not yet |
| Graphical user interface | not yet (by design) |

## Documentation

- [Final Phase 04 audit](docs/PHASE_04_FINAL_AUDIT.md)
- [Phase 04 completion report](docs/PHASE_04_COMPLETION_REPORT.md)
- [Phase 04 learning guide](docs/PHASE_04_LEARNING_GUIDE.md)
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
