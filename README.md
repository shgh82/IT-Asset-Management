# IT Asset & Maintenance Management System

A local desktop application core (no GUI yet) for managing an
organization's IT equipment and its lifecycle: inventory, assignment
history, maintenance records and reports. The primary user is the IT
administrator.

**Current state:** *Phase 02 — Equipment Assignment Management* completed.
The application now supports the full assignment lifecycle (assign,
overdue detection, return), condition tracking, per-equipment and
per-employee history, PostgreSQL configuration for production, and a
test suite of **192 tests**. All 192 pass when `TEST_POSTGRES_URL` points
to a disposable PostgreSQL database; without it, 190 pass and the 2
PostgreSQL integration tests skip by design. See the
[final Phase 02 audit](docs/PHASE_02_FINAL_AUDIT.md) and the
[Phase 02 completion report](PHASE_02_COMPLETION_REPORT.md).

## Implemented features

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
│   │   ├── migrations.py        # additive Phase 01 → Phase 02 upgrade
│   │   └── exceptions.py        # shared application exceptions
│   ├── models/                  # dataclasses + enums (assignment, equipment, ...)
│   ├── repositories/
│   │   ├── base.py              # shared connection/transaction helpers
│   │   ├── equipment_repository.py
│   │   ├── employee_repository.py
│   │   ├── department_repository.py
│   │   └── assignment_repository.py
│   ├── validators/              # pure input validation
│   │   ├── equipment_validator.py
│   │   └── assignment_validator.py
│   └── services/                # business rules and workflows
│       ├── equipment_service.py
│       └── assignment_service.py
├── data/                        # SQLite file lives here (gitignored)
├── tests/                       # 192 unittest tests, isolated databases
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
the Phase 02 workflow: assign a laptop, list active assignments, return
it, show equipment/employee history and the overdue report. It is safe to
run repeatedly.

Choose another SQLite file without changing code:

```powershell
$env:IT_ASSET_MANAGEMENT_DB = "C:\path\to\other.db"
python -m app.main
```

## Upgrading a Phase 01 database

Starting the application runs `Database.initialize()`:

1. `metadata.create_all()` creates any missing tables (idempotent).
2. `migrate_schema()` checks the existing `assignments` table, adds the
   four new columns, and ensures the complete assignment index set
   (including the partial unique index).

No row is deleted or rewritten. The real Phase 01 database was copied and
upgraded during verification; the original file remained byte-identical.
See [DATABASE_DESIGN.md § Migration](docs/DATABASE_DESIGN.md#12-migration-from-phase-01).

## Run the tests

```powershell
python -m unittest discover -v
```

Expected local result without PostgreSQL:

```
Ran 192 tests in ...s
OK (skipped=2)
```

Every test uses its own temporary SQLite database (or a temporary
PostgreSQL schema); the application database in `data/` is never modified.

### Optional PostgreSQL integration tests

The tests create and drop a unique temporary schema, so
`TEST_POSTGRES_URL` must point at a disposable test database:

```powershell
$env:TEST_POSTGRES_URL = "postgresql+psycopg://user:pass@localhost:5432/it_asset_management_test"
python -m unittest tests.test_postgres_integration -v
```

Without `TEST_POSTGRES_URL` the two tests are skipped with an explicit
reason. The final audit ran them successfully against a disposable
PostgreSQL 17 container: **192 tests passed** (see
[PHASE_02_FINAL_AUDIT.md](docs/PHASE_02_FINAL_AUDIT.md)). The container
and its temporary schema were removed afterwards.

Compile check (optional):

```powershell
python -m compileall -q app tests
```

## Milestone status

| Scope | State |
|---|---|
| Equipment module: create, read, list, search, filter, update, retire | done |
| Assignment module: assign, return, overdue, equipment/employee history | done |
| Assignment conditions and expected/actual dates | done |
| Availability and duplicate-assignment protection | done (service + partial unique index) |
| Transaction safety for assign/return | done (one transaction per workflow) |
| PostgreSQL production configuration and driver | implemented and live-verified with PostgreSQL 17 |
| SQLite development/tests | done |
| Phase 01 database migration | done and verified on a copy of the real database |
| Maintenance workflow | not yet (schema only — next phase) |
| Employee/department management UI/workflow | not yet (repositories only) |
| Dashboard / reports UI | not yet |
| Graphical user interface | not yet (by design) |

## Documentation

- [Final Phase 02 audit](docs/PHASE_02_FINAL_AUDIT.md)
- [Phase 02 completion report](PHASE_02_COMPLETION_REPORT.md)
- [Phase 02 change report](docs/PHASE_02_CHANGE_REPORT.md)
- [Phase 02 learning guide](docs/PHASE_02_LEARNING_GUIDE.md)
- [Architecture](docs/ARCHITECTURE.md)
- [Database design](docs/DATABASE_DESIGN.md)
- [Algorithms and logic](docs/ALGORITHMS.md)
- [Code explanation](docs/CODE_EXPLANATION.md)
- [Changelog](CHANGELOG.md)
- [Phase 01 milestone report](docs/MILESTONE_01_REPORT.md)
