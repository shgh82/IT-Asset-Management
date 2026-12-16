# Phase 04 Final Audit — Employee & Department Management

**Project:** IT Asset & Maintenance Management System
**Phase audited:** 04 — Employee & Department Management
**Audit date:** 2026-12-16
**Baseline:** `4bf488f` (`feature/phase-03-maintenance-management`; `master` remained at `c7d45ec`)
**Branch:** `feature/phase-04-employee-department-management`
**Verdict:** **PASS — production-quality for the defined backend scope**, with
the limitations disclosed in §7.

---

## 1. Executive verdict

Phase 04 is implemented, tested and documented on both SQLite and a real
disposable PostgreSQL 17.11 instance. It preserves the project's layered
architecture (dataclasses + pure validators + repositories + SQLAlchemy
Core services) and integrates the new lifecycle rules with the Phase 02
assignment and Phase 03 maintenance workflows without breaking existing
functionality or rewriting history.

Final independent verification results:

| Environment | Ran | Passed | Failed | Skipped | Result |
|---|---:|---:|---:|---:|---|
| SQLite (no `TEST_POSTGRES_URL`) | 447 | 431 | 0 | 16 | `OK (skipped=16)` |
| PostgreSQL 17.11 (disposable container) | 447 | 447 | 0 | 0 | `OK` |

- `python -m compileall -q app tests`: exit code 0.
- Disposable PostgreSQL container `it-asset-phase04-pg` and all
  test-created temporary schemas were removed after verification. The real
  `data/` database was never used or modified.
- No blocking defect remains in the defined backend scope. One concurrency
  defect was found and fixed during live PostgreSQL verification: a
  deadlock between concurrent equipment assignment and maintenance-request
  creation caused by inconsistent lock order. Assignment now locks
  equipment before employee, matching the equipment-first workflow order.

The main documented limitation is unchanged from earlier additive
migrations: migrated SQLite/PostgreSQL tables gain columns, defaults,
foreign keys already present, unique constraints and the new indexes, but
cannot gain the new status CHECK constraints; fresh schemas enforce all
CHECK constraints and validators/services enforce status values on migrated
databases.

---

## 2. Scope, method and environment

### 2.1 Method

1. Inspected baseline `4bf488f` and confirmed Phase 03 tests and schema.
2. Implemented Phase 04 models, database columns/constraints/indexes,
   additive migrations, narrow conflict exceptions, repositories, pure
   validators and services.
3. Updated Phase 02/03 services to require `ACTIVE` employees under row
   locks and preserved history access for inactive employees.
4. Ran targeted and full SQLite suites while iterating.
5. Started a disposable `postgres:17-alpine` container on port `55432`,
   confirmed PostgreSQL 17.11, ran the complete suite with
   `TEST_POSTGRES_URL`, and ran the PostgreSQL integration module alone.
6. Verified legacy SQLite Phase 01/02/03 migrations and PostgreSQL legacy
   Phase 02 schema migration, including idempotence and preserved history.
7. Updated README, CHANGELOG and Phase 04 documentation.
8. Removed the disposable container and confirmed no temporary test
   schemas remained.

### 2.2 Environment

- OS: Windows, PowerShell
- Working directory: `IT-Asset-Management`
- Python: 3.15.0
- SQLAlchemy Core: 2.1.10
- psycopg: 3.3.10
- Docker: 29.10.1 (build c48360f)
- PostgreSQL container: `postgres:17-alpine`, server version reported as
  `PostgreSQL 17.11 on x86_64-pc-linux-musl, compiled by gcc (Alpine
  15.2.0) 15.2.0, 64-bit`
- Real project database in `data/` was never used by tests or verification
  commands.

---

## 3. Requirements traceability

| Phase 04 requirement | Implementation evidence | Verification evidence |
|---|---|---|
| Employee CRUD, retrieval, listing, update | `EmployeeService` (`create_employee`, `get_employee`, `list_employees`, `update_employee`), `EmployeeRepository` (`add`, `get`, `get_by_code`, `list_all`, `update`), `employee_validator` | validator tests (23), repository tests (15), service tests (36), PostgreSQL lifecycle test |
| Employee deactivate/reactivate | Explicit `deactivate_employee` / `reactivate_employee`; normal update rejects `status`; status is `ACTIVE`/`INACTIVE` with default `ACTIVE` | validator status assertions, service lifecycle tests, SQLite integration and PostgreSQL lifecycle test |
| Employee search and filtering | `search_employees` (code/full name partial, case-insensitive), `filter_employees` (department and/or status), `get_employees_by_department`, active/inactive lists, `list_details` single JOIN | repository query tests, service read/search tests, PostgreSQL reads |
| Safe employee deletion | `delete_employee` blocks when any assignment row or any maintenance request/event refers to the employee; `ON DELETE RESTRICT` foreign keys are the final guard | service deletion tests (4), repository FK rejection test, SQLite integration deletion tests |
| Department CRUD, retrieval, listing, update | `DepartmentService` (`create_department`, `get_department`, `list_departments`, `update_department`), `DepartmentRepository` (`add`, `get`, `get_by_name`, `list_all`, `update`), `department_validator` | validator tests (16), repository tests (11), service tests (23), PostgreSQL tests |
| Department deactivate/reactivate | Explicit `deactivate_department` / `reactivate_department` (alias `activate_department`); normal update rejects `status`; status default `ACTIVE` | validator/service lifecycle tests, SQLite integration, PostgreSQL tests |
| Department search and filtering | `search_departments` (name/description partial, case-insensitive), `filter_departments(status)`, sorted listings | repository/service tests, PostgreSQL tests |
| Department employee listing | `DepartmentService.list_employees(department_id, status=None)` returns joined `EmployeeDetails`; missing department raises `NotFoundError` | service tests, employee repository query tests |
| Safe department deletion | `delete_department` blocks while any employee (active or inactive) belongs; FK `ON DELETE RESTRICT` is final guard | service deletion tests, repository delete-with-employee test, SQLite integration |
| Inactive employee restrictions | `AssignmentService.assign_equipment` requires `ACTIVE` employee under lock; `MaintenanceService.assign_technician`/`reassign_technician` requires `ACTIVE` technician under lock | SQLite integration (assignment + technician assignment/reassignment), PostgreSQL technician test |
| Active work blocks employee deactivation | Deactivation refused while employee holds unreturned assignment or is current technician on `OPEN`/`IN_PROGRESS` maintenance | service lifecycle tests, SQLite integration, PostgreSQL assignment/technician tests |
| Department lifecycle protection | Department deactivation blocked while any `ACTIVE` employee belongs; INACTIVE employees may remain; new employees/transfers/reactivation require an existing `ACTIVE` department; in-place edits in an INACTIVE department allowed | department/employee service tests, integration tests, PostgreSQL tests |
| History preserved on transfer/deactivation | Employee update changes only the employee row; assignment/maintenance rows and events are never rewritten; inactive employees remain readable in history and returns | integration transfer tests (assignment + maintenance), SQLite + PostgreSQL history checks |
| Precise error contract | `ValidationError`, `NotFoundError`, `DatabaseError`; narrow `DuplicateEmployeeCodeError` / `DuplicateDepartmentNameError` translated only for exact code/name conflicts | repository/service conflict tests on SQLite; PostgreSQL precise translation test for duplicates vs FK/CHECK |
| Database integrity | Unique `employee_code` / department `name`; FK `ON DELETE RESTRICT`; fresh-schema `ck_departments_status` / `ck_employees_status`; indexes `idx_departments_status`, `idx_employees_department`, `idx_employees_status` | database schema/constraint/index tests, migration tests |
| Transactions and concurrency | Service-owned transactions; PostgreSQL `FOR UPDATE` on equipment, employee, department and maintenance rows; equipment → employee lock order | PostgreSQL concurrency tests (3 Phase 04 races plus existing Phase 02/03 races), deadlock fix verified by full suite |
| Additive safe migration | `migrate_schema` adds missing Phase 04 department/employee columns and indexes on SQLite/PostgreSQL; `create_all` creates fresh schema | SQLite legacy Phase 01/02/03 migration tests; PostgreSQL legacy Phase 02 schema test expanded for Phase 04; idempotence assertions |
| Documentation | Learning guide, completion report, final audit, README, CHANGELOG | this report and file inventory |

No GUI, HTTP API, authentication layer, dashboard, Redis or unrelated
refactoring was added.

---

## 4. Actual test results

### 4.1 SQLite (default / no PostgreSQL)

Command:

```powershell
python -m unittest discover
```

Observed summary:

```
Ran 447 tests in 68.030s

OK (skipped=16)
```

Exact counts: **447 total, 431 passed, 16 skipped, 0 failed**. The 16
skipped tests are exactly the tests in `tests/test_postgres_integration.py`;
each skip reports `TEST_POSTGRES_URL is not set; PostgreSQL integration
tests were not run.`

### 4.2 PostgreSQL 17.11 (disposable container)

Commands used:

```powershell
docker run --name it-asset-phase04-pg `
  -e POSTGRES_PASSWORD=phase04test `
  -e POSTGRES_DB=it_asset_phase04_test `
  -p 127.0.0.1:55432:5432 -d postgres:17-alpine

docker exec it-asset-phase04-pg pg_isready -U postgres -d it_asset_phase04_test

$env:TEST_POSTGRES_URL = "postgresql+psycopg://postgres:phase04test@127.0.0.1:55432/it_asset_phase04_test"
python -m unittest discover
python -m unittest tests.test_postgres_integration

# Cleanup:
docker rm -f it-asset-phase04-pg
```

Version check:

```powershell
docker exec it-asset-phase04-pg psql -U postgres -d it_asset_phase04_test `
  -Atc "SELECT version();"
```

Reported: `PostgreSQL 17.11 on x86_64-pc-linux-musl, compiled by gcc
(Alpine 15.2.0) 15.2.0, 64-bit`.

Observed summaries:

- Full suite with `TEST_POSTGRES_URL`:
  `Ran 447 tests in 75.274s` — `OK` (**447 passed, 0 failed, 0 skipped**).
- PostgreSQL integration module alone:
  `Ran 16 tests in 4.918s` — `OK` (**16 passed**).

Tests create isolated temporary schemas (`phase02_test_*`,
`phase03_test_*`, `phase03_legacy_*`, `phase04_test_*`) and drop only
those schemas. After cleanup, a query against `pg_namespace` for
`nspname LIKE 'phase%'` returned no rows, and container
`it-asset-phase04-pg` was removed.

### 4.3 Exact test inventory

| Module | Tests | Notes |
|---|---:|---|
| `tests.test_config` | 11 | Environment resolution, production guard |
| `tests.test_equipment_validator` | 20 | Phase 01/02 rules |
| `tests.test_equipment_repository` | 18 | CRUD/search/filter |
| `tests.test_equipment_service` | 29 | Includes workflow-managed status guards |
| `tests.test_assignment_validator` | 29 | Phase 02 rules |
| `tests.test_assignment_repository` | 19 | Phase 02 persistence/history |
| `tests.test_assignment_service` | 36 | Phase 02 workflow/overdue/history |
| `tests.test_database` | 38 | +5 Phase 04 master-data/default/CHECK/index tests over Phase 03 baseline 33 |
| `tests.test_maintenance_validator` | 29 | Phase 03 rules |
| `tests.test_maintenance_repository` | 11 | Phase 03 persistence/events/history |
| `tests.test_maintenance_service` | 37 | Phase 03 workflow/lifecycle |
| `tests.test_maintenance_integration` | 3 | Phase 03 + Phase 02 integration on SQLite |
| `tests.test_migrations` | 14 | +1 legacy Phase 01 master-data assertion and +4 legacy Phase 03 → Phase 04 tests; Phase 01/02 legacy expectations updated (baseline 9) |
| `tests.test_postgres_integration` | 16 | +6 Phase 04 PostgreSQL tests and expanded legacy migration expectations (baseline 10) |
| `tests.test_department_validator` | 16 | New Phase 04 |
| `tests.test_department_repository` | 11 | New Phase 04 |
| `tests.test_department_service` | 23 | New Phase 04 |
| `tests.test_employee_validator` | 23 | New Phase 04 |
| `tests.test_employee_repository` | 15 | New Phase 04 |
| `tests.test_employee_service` | 36 | New Phase 04 |
| `tests.test_employee_department_integration` | 13 | New Phase 04 SQLite integration |
| **Total** | **447** | **Baseline 294 + 137 new-module tests + 16 added tests in existing database/migration/PostgreSQL modules** |

### 4.4 Compile check

`python -m compileall -q app tests` completed with exit code 0.

---

## 5. Migration verification

### 5.1 SQLite legacy Phase 01 schema

`LegacyDatabaseMigrationTests` (5 tests including one added for Phase 04)
creates a Milestone 01 style SQLite database with existing department,
employee, equipment and assignment rows, runs `Database.initialize()`, and
verifies:

- the Phase 02 assignment columns and all four Phase 04 master-data
  columns are added exactly as reported (`description`, `status`,
  `created_at`, `updated_at` plus assignment columns);
- existing assignment history (`id`, `notes`) is preserved and legacy
  defaults are applied;
- legacy department and employee rows receive `status = 'ACTIVE'`,
  `description = NULL`, and `NULL` timestamps;
- Phase 04 indexes (`idx_departments_status`,
  `idx_employees_department`, `idx_employees_status`) and assignment
  indexes exist;
- a second `initialize()` returns `[]` (idempotent).

### 5.2 SQLite legacy Phase 02 schema

`LegacyPhaseTwoMaintenanceMigrationTests` (5 tests) creates a Phase 02
style SQLite database with department, employee, equipment, assignment
and legacy maintenance rows, then verifies:

- all Phase 03 maintenance columns and Phase 04 master-data columns are
  added, expanding the expected added-column set;
- legacy maintenance fields (`description`, `priority`, `status`,
  `reported_at`, `repair_date`, `repair_result`, `repair_cost`), assignment
  notes and timestamps remain unchanged;
- legacy maintenance row receives `category = 'CORRECTIVE'` and new
  maintenance fields default to `None`;
- `maintenance_events` table, complete maintenance indexes and Phase 04
  department/employee indexes exist;
- the migrated partial unique maintenance index still enforces at most one
  active request per equipment;
- migration is idempotent.

### 5.3 SQLite legacy Phase 03 schema

`LegacyPhaseThreeMasterDataMigrationTests` (4 tests) creates a Phase 03
style SQLite database with department, employee, equipment, assignment,
maintenance request and maintenance event rows, then verifies:

- `initialize()` reports the exact added columns from both departments
  and employees: `description`, `status` twice, `created_at` twice and
  `updated_at` twice;
- legacy department/employee rows keep their existing names, codes,
  phones and department references, receive `status = 'ACTIVE'` and have
  `NULL` timestamps/description;
- assignment, maintenance-request and maintenance-event history remains
  intact and readable;
- Phase 04 indexes are added;
- a second `initialize()` returns `[]`.

### 5.4 PostgreSQL legacy Phase 02 schema

`PostgresLegacyMaintenanceMigrationTests` (1 test, expanded during Phase 04)
creates an isolated temporary PostgreSQL schema from Phase 02 legacy DDL,
inserts real department, employee, equipment, returned assignment and open
maintenance rows, then runs `Database.initialize()` and verifies:

- the exact combined added-column set includes Phase 03 maintenance
  columns and Phase 04 master-data columns (`description`, `status`,
  `created_at`, `updated_at`, with `status`/timestamps added to both
  departments and employees);
- legacy maintenance row, assignment notes/returned timestamp, department
  and employee data are preserved;
- legacy department and employee rows receive `status = 'ACTIVE'` with
  `NULL` description/timestamps;
- `maintenance_events` table, maintenance request/event indexes and Phase 04
  indexes exist;
- the migrated partial unique maintenance index enforces active-request
  uniqueness, and a second `initialize()` returns `[]`.

### 5.5 Migration design and limitations

- `migrate_schema()` adds only missing columns and indexes; no row is
  deleted or rewritten, no column is dropped and no table is rebuilt.
- New Phase 04 migration columns use nullable timestamps/description and a
  defaulted `status` (`NOT NULL DEFAULT 'ACTIVE'`) for SQLite/PostgreSQL
  portability. Legacy rows get `status = 'ACTIVE'` and `NULL` timestamps.
  New rows written through repositories receive explicit `func.now()`
  `created_at`/`updated_at` values.
- **Check-constraint limitation:** portable `ALTER TABLE ... ADD COLUMN`
  cannot attach the new `ck_departments_status` / `ck_employees_status`
  CHECK constraints to pre-existing tables on SQLite or PostgreSQL.
  Migrated schemas gain columns, defaults, indexes and existing
  unique/foreign-key protections; validators and services continue to
  reject invalid status values. Fresh schemas contain both CHECK
  constraints.
- **Rollback guidance:** rolling back to Phase 03 code leaves extra
  nullable/defaulted columns and indexes in place without breaking Phase 03
  queries. A full schema rollback requires a backup first and
  engine-specific `DROP INDEX` / `ALTER TABLE ... DROP COLUMN` only after
  confirming no Phase 04 data must be kept; the application performs no
  automatic downgrade.

---

## 6. Concurrency and integration verification on PostgreSQL

Sixteen PostgreSQL integration tests cover:

- **Phase 02 assignment:** assign/return lifecycle and concurrent assignment
  with exactly one winner.
- **Phase 03 maintenance and cross-module rules:** full lifecycle with
  assignment history, maintenance on assigned equipment rejection,
  assignment of in-maintenance equipment rejection, precise database error
  translation, concurrent maintenance creation, concurrent assignment
  vs maintenance creation, and concurrent completion vs cancellation.
- **Phase 04 legacy migration:** Phase 02 PostgreSQL schema upgrade
  (including Phase 04 master-data columns/indexes).
- **Phase 04 employee/department integration:** employee lifecycle,
  assignment restriction, return, deactivation/reactivation, department
  transfer preserving assignment history, subsequent assignment; maintenance
  technician restriction for inactive employees, active-technician
  deactivation block, completed work and preserved technician
  history/details/events; precise duplicate-vs-FK/CHECK error translation.
- **Phase 04 concurrency races (3):**
  1. Concurrent employee creation with the same code → exactly one winner
     and one row.
  2. Concurrent employee deactivation vs equipment assignment → exactly
     one winner with consistent final employee status, active assignment
     count and equipment status (no mixed state).
  3. Concurrent department deactivation vs hiring an employee into that
     department → exactly one winner with consistent final department status
     and employee count.

**Deadlock found and fixed:** the first live PostgreSQL run exposed a
deadlock in the existing concurrent assignment-vs-maintenance-creation
test. `AssignmentService.assign_equipment` locked employee → equipment,
while `MaintenanceService.create_maintenance_request` locked equipment and
its maintenance-request foreign-key check required a key-share lock on the
same employee. `assign_equipment` was changed to lock equipment first, then
employee, matching the equipment-first order. The concurrency test now
passes reliably in the full PostgreSQL run.

**Locking design:**

- `AssignmentService.assign_equipment`: lock equipment row, then employee
  row (`FOR UPDATE`), validate employee `ACTIVE`, check equipment
  availability/active assignment, insert assignment, update equipment.
- `MaintenanceService.assign_technician` / `reassign_technician`: lock
  maintenance request row (via its workflow), lock employee row
  (`FOR UPDATE`), require `ACTIVE`, update request technician fields and
  append event in the same transaction.
- `EmployeeService.deactivate_employee`: lock employee row, count active
  assignments and active technician roles in the same transaction, update
  status only if none.
- `EmployeeService.create_employee` / transfer / reactivation: lock target
  department row and require `ACTIVE`; create/transfer also protect against
  concurrent department deactivation/deletion.
- `DepartmentService.deactivate_department` / `delete_department`: lock
  department row, count employees in the same transaction.

SQLite ignores `FOR UPDATE`; row-locking guarantees are verified on real
PostgreSQL.

---

## 7. Limitations and residual risks

1. **CHECK constraints on migrated tables** — described in §5.5. No data
   loss or functional workflow gap for service/repository callers, but
   direct SQL writes to migrated tables can bypass the new status CHECK
   constraints; fresh schemas enforce them.
2. **Legacy migrated timestamps/description** — legacy rows receive
   `status = 'ACTIVE'`, `description = NULL` and `NULL` timestamps because
   the earlier schemas did not record those facts. New rows get explicit
   database timestamps.
3. **SQLite row-locking limitations** — SQLite serializes writes at the
   database level and ignores `FOR UPDATE`. Real two-thread concurrency
   guarantees for Phase 04 are verified on PostgreSQL; SQLite tests verify
   the same business rules sequentially.
4. **Concurrency coverage boundaries** — Phase 04 adds three PostgreSQL
   two-thread tests (duplicate employee creation, deactivation vs
   assignment, department deactivation vs hiring). Other races (duplicate
   department creation, department deletion vs employee creation/transfer,
   maintenance technician assignment/reassignment vs employee
   deactivation) use the same transaction/locking/unique patterns but do
   not have separate dedicated new two-thread tests in this phase.
5. **Inactive employee as maintenance requester** — an inactive employee
   may still be recorded as the requesting employee on a new maintenance
   request; the requirement restricts new equipment assignments and
   maintenance technician roles only. Such requests cannot be assigned to
   an inactive technician.
6. **Flat master-data model** — departments have `name`, `description`,
   `status` and timestamps only; there is no hierarchy, cost center or
   manager field. Employees keep a single `full_name` field plus optional
   `phone`; no address/email/split-name fields were added.
7. **No UI/API/auth/CI/demo expansion** — no GUI, HTTP API, authentication,
   authorization, reporting dashboard, Redis, background scheduler or
   GitHub Actions workflow was added. The existing `app.main` demo was not
   expanded for Phase 04 and remains compatible through model defaults.
8. **Database error messages** — unexpected `DatabaseError` messages include
   the underlying driver text for diagnostics, matching earlier phases; a
   future UI should present sanitized messages.
9. **Additive rollback** — rolling back Phase 04 code leaves extra
   columns/indexes in place unless an operator performs the documented
   manual rollback after backup; the project does not downgrade data
   automatically.

---

## 8. Code quality, security and data integrity review

- **Layering preserved:** models are plain dataclasses; validators are
  pure functions with no database access; repositories only read/write rows;
  services own transactions and business rules. No SQLAlchemy ORM was
  introduced.
- **Parameter safety:** repositories use SQLAlchemy expressions and bound
  parameters. Migration DDL uses constant table/column definitions from
  `app/core/migrations.py`, never user input.
- **History integrity:** assignment and maintenance rows/events are never
  updated or deleted by Phase 04 workflows. Department transfers update
  only the employee row. Deletion checks block employees/departments with
  references, and `ON DELETE RESTRICT` foreign keys are the final database
  guard.
- **Precise error boundaries:** only exact employee-code / department-name
  unique conflicts become `DuplicateEmployeeCodeError` /
  `DuplicateDepartmentNameError` and are translated to friendly
  `ValidationError` messages. Foreign-key, CHECK, NOT NULL and other
  integrity failures remain plain `DatabaseError`, verified on both SQLite
  and PostgreSQL (including via direct repository inserts).
- **No direct status writes:** `status` is rejected by both update
  validators; lifecycle methods own status transitions. Timestamps are
  database-managed (`func.now()`), and `created_at` is never overwritten.
- **Security/configuration:** existing environment-based configuration and
  production non-SQLite guard (`app/core/config.py`) unchanged. Tests used
  temporary SQLite files and unique disposable PostgreSQL schemas only;
  `data/` was untouched. No secrets, `.env` files or test artifacts were
  committed.

---

## 9. Reproduction commands

### 9.1 SQLite / default

```powershell
python -m unittest discover
python -m compileall -q app tests
```

Expected: `Ran 447 tests ... OK (skipped=16)` (431 passed, 16 skipped).

### 9.2 PostgreSQL 17 disposable verification

```powershell
docker run --name it-asset-phase04-pg `
  -e POSTGRES_PASSWORD=phase04test `
  -e POSTGRES_DB=it_asset_phase04_test `
  -p 127.0.0.1:55432:5432 -d postgres:17-alpine

docker exec it-asset-phase04-pg pg_isready -U postgres -d it_asset_phase04_test

$env:TEST_POSTGRES_URL = "postgresql+psycopg://postgres:phase04test@127.0.0.1:55432/it_asset_phase04_test"
python -m unittest discover
python -m unittest tests.test_postgres_integration

docker rm -f it-asset-phase04-pg
```

Expected with the disposable server running: `Ran 447 tests ... OK`
(447 passed, 0 failed, 0 skipped); PostgreSQL integration module alone:
16 passed.

Optional check that no temporary schemas remain before container removal:

```powershell
docker exec it-asset-phase04-pg psql -U postgres -d it_asset_phase04_test `
  -Atc "SELECT nspname FROM pg_namespace WHERE nspname LIKE 'phase%' ORDER BY nspname;"
```

---

## 10. GitHub and delivery state

- Baseline inspected before work: `origin/master` at `c7d45ec`;
  `origin/feature/phase-02-assignment-management` at `c7d45ec`;
  `origin/feature/phase-03-maintenance-management` at `4bf488f`.
- Branch created from verified Phase 03 completion commit `4bf488f`:
  `feature/phase-04-employee-department-management`.
- Changes were committed in logical groups and pushed to the new remote
  branch without force-push or history rewrite.

### Delivery commits

- `500986e` — `feat(employee-department): add domain models, schema and additive migration`
- `fd454af` — `feat(employee-department): implement repositories, validators, services and workflow integration`
- `950b287` — `test(employee-department): verify workflows, constraints, migration and PostgreSQL concurrency`
- `9353584` — `docs(employee-department): add Phase 04 guides, audit and delivery notes`

### Remote verification

Push command:

```powershell
git push -u origin feature/phase-04-employee-department-management
```

Result: new remote branch created
`origin/feature/phase-04-employee-department-management`, tracking
configured, remote at `9353584`; `origin/master` remains at `c7d45ec` and
`origin/feature/phase-03-maintenance-management` remains at `4bf488f`. No
force-push or history rewrite was used. This audit section is updated by a
small follow-up documentation commit on the same branch; the final
response reports the exact branch HEAD and clean/remote-sync verification.
