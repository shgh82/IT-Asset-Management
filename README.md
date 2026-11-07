# IT Asset & Maintenance Management System

A local desktop application (core milestone — no GUI yet) for managing an
organization's IT equipment and its lifecycle: inventory, assignment
history, maintenance records and reports. The primary user is the IT
administrator.

**Current state:** *Milestone 01 — Core Foundation and Asset Management*
completed: the layered application core (SQLite + Python standard
library), the database with five tables, and the full equipment
management module with automated tests. See the [milestone report](docs/MILESTONE_01_REPORT.md).

## Technology stack

- Python **3.11+** — standard library only (`sqlite3`, `dataclasses`,
  `enum`, `datetime`, `unittest`, `tempfile`, `pathlib`).
- SQLite as embedded database (file: `data/it_asset_management.db`).
- No GUI yet, no frameworks, no third-party packages
  (`requirements.txt` is empty on purpose).

## Project structure

```
IT-Asset-Management/
├── app/
│   ├── main.py                  # demo script: wires all layers together
│   ├── core/                    # config.py · database.py (schema+connections) · exceptions.py
│   ├── models/                  # equipment.py · employee.py · department.py · maintenance.py
│   ├── repositories/            # equipment_repository.py · employee_repository.py · department_repository.py
│   ├── services/                # equipment_service.py (business rules)
│   └── validators/              # equipment_validator.py (input rules)
├── data/                        # database lives here (gitignored except .gitkeep)
├── tests/                       # unittest suites (85 tests)
└── docs/                        # ARCHITECTURE · DATABASE_DESIGN · CODE_EXPLANATION · ALGORITHMS · MILESTONE_01_REPORT
```

## Setup instructions

1. Install Python 3.11 or newer.
2. No packages need to be installed — the project is standard library
   only.
3. No Git clone configuration or server: everything runs locally.

## How to initialize the database

The database is created automatically, **idempotently**, the first time
the application core runs:

```powershell
python -m app.main
```

This creates `data/it_asset_management.db` with all five tables and runs
a small demo (department, employee, three equipment items, search, filter,
update, soft delete). Running it again is safe — finished steps are
skipped.

Optional: choose another database location without changing code
(PowerShell):

```powershell
$env:IT_ASSET_MANAGEMENT_DB = "C:\path\to\other.db"
python -m app.main
```

## How to run the application core (demo)

```powershell
python -m app.main
```

Outputs: master data creation, full equipment list, text search, category
filter, an update and a deactivation — each safe to repeat.

## How to run tests

From the project root:

```powershell
python -m unittest discover -v
```

Every test uses its own temporary database; the real application database
is never modified by tests.

Compile check (optional):

```powershell
python -m compileall -q app tests
```

## Current milestone status

| Scope | State |
|---|---|
| Database schema: `equipment`, `departments`, `employees`, `assignments`, `maintenance_requests` | done (constraints + indexes tested) |
| Connection management, FK enforcement, transactions/rollback discipline | done |
| Equipment module: create, read, list, search, filter, update, soft delete | done, 85/85 tests green |
| Employee/department repositories (foundation) | done |
| Assignment / maintenance workflows | not yet (schema only — next milestone) |
| User interface | not yet (by design; `app/main.py` shows the integration point) |

More details: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) ·
[`docs/DATABASE_DESIGN.md`](docs/DATABASE_DESIGN.md) ·
[`docs/CODE_EXPLANATION.md`](docs/CODE_EXPLANATION.md) ·
[`docs/ALGORITHMS.md`](docs/ALGORITHMS.md) ·
[`docs/MILESTONE_01_REPORT.md`](docs/MILESTONE_01_REPORT.md)
