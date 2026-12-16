# Phase 04 Completion Report — Employee & Department Management

**Project:** IT Asset & Maintenance Management System
**Phase:** 04 — Employee & Department Management
**Completion date:** 2026-12-16
**Baseline:** `4bf488f` (Phase 03 completion, `feature/phase-03-maintenance-management`)
**Working branch:** `feature/phase-04-employee-department-management`
**Production database:** PostgreSQL (live-verified with PostgreSQL 17.11)
**Development/test database:** SQLite

---

## 1. Outcome

Phase 04 is implemented, documented and verified on both SQLite and a
disposable PostgreSQL 17.11 instance. Employee and department management
now have complete models, validators, repositories and services, and the
existing Phase 02 assignment and Phase 03 maintenance workflows enforce the
new active-employee rules without rewriting history.

Final verification:

- **SQLite (no PostgreSQL env):** 447 tests discovered — **431 passed,
  16 skipped, 0 failed** (`Ran 447 tests in 68.030s`, `OK (skipped=16)`).
- **PostgreSQL 17.11 disposable container (full suite):** **447 passed,
  0 failed, 0 skipped** (`Ran 447 tests in 75.274s`, `OK`).
- **PostgreSQL integration module alone:** 16 tests, **16 passed**
  (`Ran 16 tests in 4.918s`, `OK`).
- `python -m compileall -q app tests`: exit code 0.
- The disposable PostgreSQL container and all temporary test schemas were
  removed after verification. The real `data/` database was never used.

---

## 2. Delivered scope

| Requirement | Delivered |
|---|---|
| Employee CRUD and retrieval | Create, get, list, search, filter, update, explicit deactivate/reactivate, safe delete in `EmployeeService` and `EmployeeRepository` |
| Employee fields | Existing `employee_code`, `full_name`, `department_id`, `phone`; added `status`, `created_at`, `updated_at`; joined `EmployeeDetails` includes department name |
| Employee lifecycle | `ACTIVE` / `INACTIVE`; explicit `deactivate_employee()` / `reactivate_employee()`; normal update rejects `status` |
| Employee search/filtering | Partial case-insensitive search by code or full name; filter by department and/or status; active/inactive lists; employee list by department |
| Department CRUD and retrieval | Create, get, list, search, filter, update, explicit deactivate/reactivate (`activate_department()` alias), safe delete |
| Department fields | Existing `name`; added optional `description`, `status`, `created_at`, `updated_at` |
| Department lifecycle | `ACTIVE` / `INACTIVE`; deactivation blocked while any ACTIVE employee belongs; deletion blocked while any employee belongs |
| Assignment integration | Inactive employees cannot receive new equipment assignments; active assignment blocks employee deactivation; returned assignment history preserved |
| Maintenance integration | Inactive employees cannot be assigned or reassigned as technicians; active technician role on `OPEN`/`IN_PROGRESS` requests blocks deactivation; completed/cancelled/requester history preserved |
| Transfer and history rule | Department transfers update only the employee row; assignment/maintenance rows and event history are never rewritten |
| Inactive department rule | New employees and transfers require an existing ACTIVE department; reactivation requires an ACTIVE department |
| Data integrity | UNIQUE names/codes, foreign keys `ON DELETE RESTRICT`, fresh-schema CHECK constraints, indexes, precise conflict translation |
| Error contract | `ValidationError`, `NotFoundError`, `DatabaseError`; narrow `DuplicateEmployeeCodeError` / `DuplicateDepartmentNameError`; unexpected integrity failures stay `DatabaseError` |
| Transactions and locking | Service-owned transactions, PostgreSQL `FOR UPDATE` row locks, deadlock-safe lock order equipment → employee |
| Migration | Additive, idempotent SQLite/PostgreSQL upgrade from Phase 01/02/03 schemas |
| Tests | 137 new Phase 04 tests in 7 new modules plus 16 added tests in 3 existing database/migration/PostgreSQL modules |
| Documentation | Learning guide, completion report, final audit, README and CHANGELOG updates |

No GUI, web API, authentication layer, dashboard, Redis or unrelated
refactoring was added.

---

## 3. Files added and changed

### Added

- `app/validators/department_validator.py` — pure validators for
  department create, update, filters, search term and ID.
- `app/validators/employee_validator.py` — pure validators for employee
  create, update, filters, search term and ID.
- `app/services/department_service.py` — department CRUD, search/filter,
  employee listing, lifecycle and safe deletion.
- `app/services/employee_service.py` — employee CRUD, search/filter,
  lifecycle and safe deletion with assignment/maintenance protection.
- `tests/test_department_validator.py` (16 tests)
- `tests/test_department_repository.py` (11 tests)
- `tests/test_department_service.py` (23 tests)
- `tests/test_employee_validator.py` (23 tests)
- `tests/test_employee_repository.py` (15 tests)
- `tests/test_employee_service.py` (36 tests)
- `tests/test_employee_department_integration.py` (13 tests)
- `docs/PHASE_04_COMPLETION_REPORT.md`
- `docs/PHASE_04_FINAL_AUDIT.md`
- `docs/PHASE_04_LEARNING_GUIDE.md`

### Changed

- `app/models/department.py` — `DepartmentStatus`, default status,
  `description`, `status`, `created_at`, `updated_at`, `is_active`.
- `app/models/employee.py` — `EmployeeStatus`, default status,
  `status`/timestamps/`is_active`, new `EmployeeDetails`.
- `app/models/__init__.py` — exports the new status enums, defaults and
  `EmployeeDetails`.
- `app/core/database.py` — Phase 04 columns, defaults, CHECK constraints
  and indexes on `departments` and `employees`.
- `app/core/migrations.py` — additive Phase 04 column/index definitions and
  application in `migrate_schema()`.
- `app/core/exceptions.py` — `DuplicateEmployeeCodeError` and
  `DuplicateDepartmentNameError`.
- `app/repositories/department_repository.py` — update, search, status
  filter, row locking option, precise duplicate-name translation.
- `app/repositories/employee_repository.py` — update, delete, joined
  `list_details`/`list_by_department`, counts, row locking option, precise
  duplicate-code translation.
- `app/repositories/assignment_repository.py` — `count_active_for_employee`
  and `count_by_employee`.
- `app/repositories/maintenance_repository.py` —
  `count_active_for_technician` and `count_references_by_employee`.
- `app/services/assignment_service.py` — ACTIVE employee requirement and
  equipment-first employee-row locking in `assign_equipment`.
- `app/services/maintenance_service.py` — ACTIVE technician requirement and
  employee-row locking in `assign_technician`.
- `tests/support.py` — status-aware master-data helpers and service
  factories.
- `tests/test_database.py` — Phase 04 schema, CHECK, default and index
  tests (33 → 38 tests).
- `tests/test_migrations.py` — legacy Phase 01/02 expectations updated and
  new legacy Phase 03 master-data migration tests (9 → 14 tests).
- `tests/test_postgres_integration.py` — Phase 04 legacy migrations,
  lifecycle, integration, precise error translation and concurrency tests
  (10 → 16 tests).
- `README.md`, `CHANGELOG.md` — Phase 04 delivery documentation.

---

## 4. Database design changes

### 4.1 `departments`

Existing Phase 01 columns kept: `id`, `name` (NOT NULL UNIQUE).

Added columns on fresh schemas:

- `description TEXT NULL`
- `status VARCHAR(20) NOT NULL DEFAULT 'ACTIVE'`
- `created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP`
- `updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP`

Fresh-schema CHECK constraint: `ck_departments_status` —
`status IN ('ACTIVE', 'INACTIVE')`.

Index: `idx_departments_status` on `(status)`.

### 4.2 `employees`

Existing Phase 01 columns kept: `id`, `employee_code` (NOT NULL UNIQUE),
`full_name`, `phone`, `department_id` (NOT NULL, FK to `departments.id`
with `ON DELETE RESTRICT`).

Added columns on fresh schemas:

- `status VARCHAR(20) NOT NULL DEFAULT 'ACTIVE'`
- `created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP`
- `updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP`

Fresh-schema CHECK constraint: `ck_employees_status` —
`status IN ('ACTIVE', 'INACTIVE')`.

Indexes: `idx_employees_department` on `(department_id)` and
`idx_employees_status` on `(status)`.

### 4.3 Model defaults and computed properties

- `DepartmentStatus` values: `ACTIVE`, `INACTIVE`; default `ACTIVE`.
- `EmployeeStatus` values: `ACTIVE`, `INACTIVE`; default `ACTIVE`.
- `Department.is_active` and `Employee.is_active` are computed properties
  (`status == 'ACTIVE'`), not stored duplicate columns.
- `EmployeeDetails` holds an `Employee` plus joined `department_name`, with
  shortcut properties `employee_code`, `full_name` and `status`.

### 4.4 Migration

`Database.initialize()` runs `metadata.create_all()` and then
`migrate_schema()`. On existing databases the migration now adds, in
addition to the Phase 02/03 columns/indexes:

- On `departments`: `description TEXT`, `status VARCHAR(20) NOT NULL
  DEFAULT 'ACTIVE'`, `created_at TIMESTAMP`, `updated_at TIMESTAMP`, and
  index `idx_departments_status`.
- On `employees`: `status VARCHAR(20) NOT NULL DEFAULT 'ACTIVE'`,
  `created_at TIMESTAMP`, `updated_at TIMESTAMP`, and indexes
  `idx_employees_department` and `idx_employees_status`.

The migration is additive and idempotent: no row is deleted or rewritten,
no column is dropped and no table is rebuilt. Existing department and
employee rows receive `status = 'ACTIVE'` from the column default;
`description` and legacy timestamps remain `NULL` because the additive
SQLite path cannot add a column with a non-constant `CURRENT_TIMESTAMP`
default. New rows written through the repositories receive database
timestamps explicitly (`func.now()` for both `created_at` and
`updated_at`), and updates refresh only `updated_at`.

**Rollback guidance:** rolling back to Phase 03 code leaves the extra
nullable/defaulted columns and indexes in place; Phase 03 queries are not
broken by them. A full schema rollback requires a backup first and
engine-specific `DROP INDEX` / `ALTER TABLE ... DROP COLUMN` statements
only after confirming no Phase 04 employee/department data must be kept.
The project does not downgrade data automatically.

**Limitation:** portable additive migration cannot attach new CHECK
constraints to already existing tables on SQLite or PostgreSQL. Migrated
tables gain columns, defaults, indexes and the Phase 04 unique/foreign-key
rules already present, while validators and services continue to reject
invalid status values. Fresh schemas contain both new CHECK constraints.

---

## 5. Workflow behavior and error contract

### 5.1 Department workflows

- `create_department(data)` — requires non-blank trimmed `name`
  (max 100, no control characters); optional `description` (max 500,
  blank becomes `None`); optional `status` (`ACTIVE` default, enum member
  or text accepted); rejects immutable/unknown fields. Duplicate names
  raise `ValidationError`; concurrent duplicates are translated only from
  `DuplicateDepartmentNameError`.
- `get_department(id)`, `list_departments()` — sorted by name;
  `search_departments(term)` matches name or description partially and
  case-insensitively; `filter_departments(status)` filters by enum status.
- `list_employees(department_id, status=None)` — lists one department's
  employees joined with department name, optionally filtered by employee
  status; missing department raises `NotFoundError`.
- `update_department(id, changes)` — updates `name` and/or `description`
  only; rejects empty changes, `status`, immutable and unknown fields;
  preserves `created_at`, refreshes `updated_at`; duplicate names raise
  `ValidationError`; unknown department raises `NotFoundError`.
- `deactivate_department(id)` / `reactivate_department(id)` (and
  `activate_department(id)` alias) — explicit transitions between
  `ACTIVE` and `INACTIVE`; repeating the current status raises
  `ValidationError`. Deactivation is refused while any ACTIVE employee
  belongs to the department; INACTIVE employees may remain. Reactivation
  always restores `ACTIVE`.
- `delete_department(id)` — physically deletes only when no employee
  (active or inactive) belongs to the department; otherwise
  `ValidationError`; unknown department raises `NotFoundError`.

### 5.2 Employee workflows

- `create_employee(data)` — requires trimmed `employee_code` matching
  `[A-Za-z0-9][A-Za-z0-9._/-]*` (max 50), `full_name` (max 100, no
  control characters), positive `department_id`; optional `phone` (max 30,
  digits required and only digits, spaces and `+ ( ) - . /` allowed); blank
  phone becomes `None`; optional `status` defaults to `ACTIVE`. The
  department must exist and be `ACTIVE` (locked inside the transaction).
  Duplicate code raises `ValidationError`; concurrent duplicates are
  translated only from `DuplicateEmployeeCodeError`.
- `get_employee(id)`, `list_employees()` — `list_employees()` returns
  `EmployeeDetails` with department name, sorted by employee code;
  `get_employees_by_department(department_id, status=None)`,
  `list_active_employees()`, `list_inactive_employees()`,
  `search_employees(term)` (partial case-insensitive code/full-name
  search), and `filter_employees(department_id=None, status=None)` (at
  least one filter required).
- `update_employee(id, changes)` — partial update of `employee_code`,
  `full_name`, `phone` and/or `department_id`; rejects empty updates,
  `status`, immutable and unknown fields. In-place edits and keeping the
  current department are allowed even if that department is inactive;
  transferring to a different department requires an existing ACTIVE
  department. Duplicate code (other than its own) is rejected; preserves
  `created_at`, refreshes `updated_at`; unknown employee/department raises
  `NotFoundError`.
- `deactivate_employee(id)` — moves `ACTIVE → INACTIVE`; refuses if the
  employee holds any unreturned assignment (`returned_at IS NULL`) or is
  the current technician on any `OPEN`/`IN_PROGRESS` maintenance request.
  Historical assignments, terminal maintenance requests, requester-only
  open requests and maintenance events do not block deactivation.
- `reactivate_employee(id)` — moves `INACTIVE → ACTIVE`; requires the
  employee's current department to be `ACTIVE`.
- `delete_employee(id)` — physically deletes only when no assignment row
  and no maintenance request/event row refers to the employee; otherwise
  `ValidationError`. This preserves all Phase 02/03 history.

### 5.3 Error contract

- Invalid input or broken business rule → `ValidationError`.
- Missing employee/department/equipment/request → `NotFoundError`.
- Unexpected database failure → `DatabaseError` (never swallowed).
- Only exact employee-code and department-name unique conflicts become
  `DuplicateEmployeeCodeError` / `DuplicateDepartmentNameError` and are
  translated to friendly `ValidationError` messages by the services.
  Foreign-key, CHECK, NOT NULL and other integrity errors stay
  `DatabaseError`; this is tested on SQLite and real PostgreSQL.

---

## 6. Cross-module integration and concurrency

- `AssignmentService.assign_equipment` requires an existing `ACTIVE`
  employee. It locks the equipment row first and then the employee row
  (`FOR UPDATE`), validates the employee again under lock, then checks
  equipment availability and inserts the assignment. Inactive employees
  are rejected before any assignment/equipment change; returning equipment
  and history queries remain available regardless of current status.
- `MaintenanceService.assign_technician` (also used by
  `reassign_technician`) locks the maintenance request, validates the
  assignment input, locks the technician employee row (`FOR UPDATE`) and
  requires `ACTIVE`. Inactive employees are rejected before the request or
  event history changes. Reading requests, events, counts and technician
  history continues to work for inactive employees.
- `EmployeeService.deactivate_employee` locks the employee row, then checks
  active assignments and active technician roles in the same transaction.
- `DepartmentService.deactivate_department`, `delete_department` and
  employee create/transfer paths lock department rows so a department
  cannot be switched off or deleted concurrently with an employee entering
  it.
- **Deadlock fix:** during PostgreSQL verification, concurrent assignment
  and maintenance-request creation deadlocked when assignment locked
  employee → equipment while maintenance locked equipment and then the
  request foreign-key check needed a key-share lock on the same employee.
  `assign_equipment` was changed to lock equipment → employee, matching the
  equipment-first order; the concurrent test now passes reliably.

PostgreSQL integration tests explicitly verify:

1. Phase 04 schema migration from a legacy Phase 02 PostgreSQL schema,
   including Phase 04 columns/defaults/timestamps/indexes and preserved
   history.
2. Full employee lifecycle, assignment restriction, return, reactivation,
   department transfer, assignment history preservation and subsequent
   assignment on PostgreSQL.
3. Maintenance technician restriction for inactive employees, active
   technician deactivation block, completion and preserved technician
   history/details/events on PostgreSQL.
4. Exact translation of duplicate employee code/department name versus
   plain `DatabaseError` for FK/CHECK/status violations on PostgreSQL.
5. Concurrent employee creation with the same code: exactly one winner and
   one row.
6. Concurrent employee deactivation vs equipment assignment: exactly one
   winner and consistent final status/equipment/history state.
7. Concurrent department deactivation vs hiring into that department:
   exactly one winner and consistent final state.

---

## 7. Exact verification results

### 7.1 SQLite / unit + integration suite

Command:

```powershell
python -m unittest discover
```

Result:

```
Ran 447 tests in 68.030s

OK (skipped=16)
```

Interpretation: **447 total, 431 passed, 16 skipped, 0 failed**. The 16
skipped tests are all tests in `tests/test_postgres_integration.py`,
skipped by design when `TEST_POSTGRES_URL` is unset.

### 7.2 PostgreSQL 17.11 disposable verification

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
```

Observed server version:

```
PostgreSQL 17.11 on x86_64-pc-linux-musl, compiled by gcc (Alpine 15.2.0) 15.2.0, 64-bit
```

Observed summaries:

- Full suite with `TEST_POSTGRES_URL`:
  `Ran 447 tests in 75.274s` — `OK` (**447 passed, 0 failed, 0 skipped**).
- PostgreSQL integration module alone:
  `Ran 16 tests in 4.918s` — `OK`.

Tests create isolated temporary schemas (`phase02_test_*`,
`phase03_test_*`, `phase03_legacy_*`, `phase04_test_*`) and drop only
those schemas. The disposable container `it-asset-phase04-pg` was removed
after verification.

### 7.3 Compile check

`python -m compileall -q app tests` completed with exit code 0.

### 7.4 Test inventory

| Module | Tests | Notes |
|---|---:|---|
| `tests.test_config` | 11 | Unchanged |
| `tests.test_equipment_validator` | 20 | Unchanged |
| `tests.test_equipment_repository` | 18 | Unchanged |
| `tests.test_equipment_service` | 29 | Unchanged |
| `tests.test_assignment_validator` | 29 | Unchanged |
| `tests.test_assignment_repository` | 19 | Unchanged |
| `tests.test_assignment_service` | 36 | Unchanged |
| `tests.test_database` | 38 | +5 Phase 04 status/default/CHECK/index tests |
| `tests.test_maintenance_validator` | 29 | Unchanged |
| `tests.test_maintenance_repository` | 11 | Unchanged |
| `tests.test_maintenance_service` | 37 | Unchanged |
| `tests.test_maintenance_integration` | 3 | Unchanged |
| `tests.test_migrations` | 14 | +1 legacy Phase 01 master-data assertion and +4 legacy Phase 03 → Phase 04 migration tests; Phase 01/02 legacy expectations updated (baseline 9) |
| `tests.test_postgres_integration` | 16 | +6 Phase 04 PostgreSQL tests (including updated legacy migration expectations) |
| `tests.test_department_validator` | 16 | New Phase 04 |
| `tests.test_department_repository` | 11 | New Phase 04 |
| `tests.test_department_service` | 23 | New Phase 04 |
| `tests.test_employee_validator` | 23 | New Phase 04 |
| `tests.test_employee_repository` | 15 | New Phase 04 |
| `tests.test_employee_service` | 36 | New Phase 04 |
| `tests.test_employee_department_integration` | 13 | New Phase 04 SQLite integration |
| **Total** | **447** | Baseline 294 + 137 new-module tests + 16 added tests in database/migration/PostgreSQL modules |

---

## 8. Issues found and fixed during implementation

1. **Employee/department timestamps and SQLite additive migration.**
   SQLite cannot add a column with a non-constant `CURRENT_TIMESTAMP`
   default. Migration columns for timestamps are therefore nullable and
   legacy rows keep `NULL` timestamps; new rows are written with explicit
   `func.now()` values by repositories. Tests assert both fresh-schema
   non-null timestamps and legacy-row honest `NULL` timestamps.
2. **PostgreSQL deadlock between assignment and maintenance creation.**
   The first live PostgreSQL concurrency run exposed a deadlock:
   `assign_equipment` locked the employee row before equipment, while
   maintenance creation locked equipment and its request FK needed a
   key-share lock on the employee. Reordering assignment to lock equipment
   then employee removed the cycle and the concurrent test now passes.
3. **Over-broad duplicate-name translation.** Initial SQLite conflict
   detection treated any message containing `departments.name` as a
   duplicate-name conflict, which could misclassify a NOT NULL failure. It
   was narrowed to require unique/duplicate wording or the PostgreSQL
   constraint name; a repository test now proves NOT NULL/CHECK failures
   stay plain `DatabaseError`.
4. **Legacy migration expectations.** Existing Phase 01/02 legacy tests
   had fixed expected added-column sets; they were updated to include the
   Phase 04 master-data columns and new indexes, and new legacy Phase 03
   SQLite migration tests verify data/history preservation directly.

---

## 9. Git delivery

Branch `feature/phase-04-employee-department-management` was created from
verified Phase 03 completion commit `4bf488f`. Changes were committed in
logical groups and pushed to the new remote branch without force-push or
history rewrite. Exact commit hashes and remote-sync evidence are
recorded in `docs/PHASE_04_FINAL_AUDIT.md` and the final delivery report.

---

## 10. Known limitations and follow-ups

- Migrated SQLite/PostgreSQL databases do not gain the new
  `ck_departments_status` / `ck_employees_status` CHECK constraints
  (portable additive `ALTER TABLE ADD COLUMN` limitation). Migrated
  tables do gain defaulted status columns, indexes and all existing
  foreign-key/unique protections; validators and services enforce allowed
  status values. Fresh schemas include both CHECK constraints.
- Legacy rows migrated from earlier phases receive `status = 'ACTIVE'` and
  `NULL` timestamps because historical status/timestamps were not recorded
  in those schemas.
- SQLite ignores `FOR UPDATE`; row-locking concurrency guarantees are
  verified on PostgreSQL. Concurrent duplicate department creation,
  department deletion vs employee creation, and maintenance technician
  reassignment races are protected by the same transaction/lock patterns
  and DB constraints but are not separate new two-thread tests in this
  phase.
- An inactive employee may still be recorded as the requesting employee on
  a new maintenance request (the requirement restricts new equipment
  assignments and maintenance technician roles only). Requests cannot be
  assigned to an inactive technician.
- Department model intentionally stays flat (`name`, `description`,
  `status`, timestamps); there is no hierarchy, cost center or manager
  field. Employee name remains a single `full_name` field.
- No authentication/authorization, GUI, HTTP API, reporting dashboard,
  CI workflow or demo-script expansion for Phase 04 was added; the
  existing `app.main` demo remains compatible through model/default
  backward compatibility.
- Additive rollback leaves extra columns/indexes in place unless an
  operator performs a documented manual rollback after backup.
