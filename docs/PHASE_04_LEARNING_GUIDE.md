# Phase 04 Learning Guide — Employee & Department Management

This guide explains Phase 04 through the same layered architecture used in
Phases 01–03: **models → repositories → validators → services**, backed by
SQLAlchemy Core tables and explicit transactions. It assumes you have read
the earlier phase code or are comfortable with Python dataclasses,
dictionaries, enums and basic SQL.

---

## 1. What you will learn

By the end of this phase you should be able to explain:

1. Why a department and an employee have an explicit `ACTIVE` / `INACTIVE`
   lifecycle instead of an editable status field.
2. How a new employee is created only into an existing `ACTIVE` department.
3. Why an inactive employee keeps every historical row but cannot receive
   new equipment or new maintenance technician work.
4. How active equipment or active repair work blocks employee deactivation.
5. Why department deactivation is blocked by active employees while
   deletion is blocked by any employee.
6. Why transferring an employee between departments never rewrites
   assignment or maintenance history.
7. How deactivation, reactivation and deletion differ, and when each one is
   allowed.
8. How row locks and transaction boundaries prevent concurrent workflows
   from producing contradictory states on PostgreSQL.
9. How the narrow duplicate-code / duplicate-name exceptions avoid hiding
   unrelated database errors.
10. How an existing Phase 01/02/03 database is upgraded additively without
    losing data, and what the migration cannot add.

---

## 2. The problem: master data exists inside history

Departments and employees are not standalone lookup tables. An employee
holds equipment (Phase 02) and can be the technician or requester on
maintenance requests (Phase 03). Both workflows store **append-only
history** that refers to employees and departments through foreign keys.

That creates rules simple CRUD does not express:

- leaving the company must not delete the employee from old assignments or
  repairs — history has to stay readable;
- an employee who has left cannot keep receiving new laptops or new repair
  jobs;
- a department cannot be switched off while it still has active members;
- transferring someone to another department changes their current
  department, not the department recorded in historical events;
- deactivation and reactivation must be explicit, auditable lifecycle
  operations rather than a casual `update({"status": ...})`.

Phase 04 solves these with two explicit lifecycles, database constraints and
integration hooks in the existing assignment and maintenance services.

---

## 3. Architecture at a glance

```
Caller (demo / future UI)
        │  plain dicts and IDs
        ▼
DepartmentService / EmployeeService        business rules + transactions
   ├── department_validator / employee_validator   pure input checks
   ├── DepartmentRepository   departments rows, search, status filter
   ├── EmployeeRepository     employees rows, joined details, counts
   ├── AssignmentRepository   counts of active assignments / history
   └── MaintenanceRepository  counts of active technician work / history
        │
        ▼
Existing AssignmentService & MaintenanceService
   └── require ACTIVE employees under row locks
        │
        ▼
SQLAlchemy Core tables (SQLite dev/tests, PostgreSQL production)
```

| File | Responsibility |
|---|---|
| `app/models/department.py` | `Department` dataclass, `DepartmentStatus` enum, default status, `is_active` |
| `app/models/employee.py` | `Employee`, `EmployeeDetails` (joined department name), `EmployeeStatus` enum, default status, `is_active` |
| `app/validators/department_validator.py` | Pure validation/normalization for department create, update, filters, search term and ID |
| `app/validators/employee_validator.py` | Pure validation/normalization for employee create, update, filters, search term and ID |
| `app/repositories/department_repository.py` | Department CRUD, search, status filter, row-lock option, precise duplicate name translation |
| `app/repositories/employee_repository.py` | Employee CRUD, joined `EmployeeDetails` listing/filter/search, counts, row-lock option, precise duplicate code translation |
| `app/repositories/assignment_repository.py` | `count_active_for_employee`, `count_by_employee` |
| `app/repositories/maintenance_repository.py` | `count_active_for_technician`, `count_references_by_employee` |
| `app/services/department_service.py` | Department workflows, employee listing, lifecycle and safe deletion |
| `app/services/employee_service.py` | Employee workflows, lifecycle and safe deletion with history protection |
| `app/services/assignment_service.py` | Requires ACTIVE employee in `assign_equipment`; equipment → employee lock order |
| `app/services/maintenance_service.py` | Requires ACTIVE technician in `assign_technician` / `reassign_technician` |
| `app/core/database.py` | Phase 04 columns, CHECK constraints and indexes on `departments` and `employees` |
| `app/core/migrations.py` | Additive SQLite/PostgreSQL upgrade from Phase 01/02/03 schemas |
| `app/core/exceptions.py` | `DuplicateEmployeeCodeError`, `DuplicateDepartmentNameError` |

The rules of the architecture stay the same:

- Repositories store and retrieve rows; they do not decide lifecycle rules.
- Validators are pure functions; they never touch the database.
- Services own transactions and decide whether a workflow is allowed.
- Domain models are dataclasses; SQLAlchemy Core is used without the ORM.

---

## 4. Data model

### 4.1 `departments`

| Column | Type | Null? | Default | Notes |
|---|---|---|---|---|
| `id` | Integer | no | auto | Primary key |
| `name` | String | no | — | UNIQUE business name |
| `description` | Text | yes | `NULL` | Optional free text, max 500 |
| `status` | String(20) | no | `'ACTIVE'` | `ACTIVE` or `INACTIVE` |
| `created_at` | DateTime | no | `CURRENT_TIMESTAMP` | Set by database on fresh schemas; `NULL` for legacy rows |
| `updated_at` | DateTime | no | `CURRENT_TIMESTAMP` | Refreshed by repository updates; `NULL` for legacy rows |

Fresh-schema CHECK constraint: `ck_departments_status` —
`status IN ('ACTIVE', 'INACTIVE')`.

Index: `idx_departments_status` on `status`.

`Department.is_active` is a computed property:
`self.status == DepartmentStatus.ACTIVE.value`. It is not a stored column.

### 4.2 `employees`

| Column | Type | Null? | Default | Notes |
|---|---|---|---|---|
| `id` | Integer | no | auto | Primary key |
| `employee_code` | String | no | — | UNIQUE business identifier |
| `full_name` | String | no | — | Single name field kept from Phase 01 |
| `phone` | String | yes | `NULL` | Optional contact number |
| `department_id` | Integer | no | — | FK → `departments.id` `ON DELETE RESTRICT` |
| `status` | String(20) | no | `'ACTIVE'` | `ACTIVE` or `INACTIVE` |
| `created_at` | DateTime | no | `CURRENT_TIMESTAMP` | Set by database on fresh schemas; `NULL` for legacy rows |
| `updated_at` | DateTime | no | `CURRENT_TIMESTAMP` | Refreshed by repository updates; `NULL` for legacy rows |

Fresh-schema CHECK constraint: `ck_employees_status` —
`status IN ('ACTIVE', 'INACTIVE')`.

Indexes: `idx_employees_department` on `department_id` and
`idx_employees_status` on `status`.

`Employee.is_active` is a computed property:
`self.status == EmployeeStatus.ACTIVE.value`.

### 4.3 Enum values and defaults

Phase 04 adds two text-backed enums:

```python
class DepartmentStatus(Enum):
    ACTIVE = "ACTIVE"
    INACTIVE = "INACTIVE"

DEFAULT_DEPARTMENT_STATUS = DepartmentStatus.ACTIVE.value

class EmployeeStatus(Enum):
    ACTIVE = "ACTIVE"
    INACTIVE = "INACTIVE"

DEFAULT_EMPLOYEE_STATUS = EmployeeStatus.ACTIVE.value
```

Both fresh-schema CHECK constraints and validators derive their allowed values
from these enums. New records default to `ACTIVE` unless a caller explicitly
supplies `status` at creation.

### 4.4 `EmployeeDetails` and the N+1 problem

Listing employees for a future screen needs both the employee row and the
department name. Instead of loading each employee and then querying their
department separately (N+1 queries), `EmployeeRepository.list_details()`
performs **one JOIN** over `employees` and `departments`, returns
`EmployeeDetails(employee=..., department_name=...)`, and sorts by
`employee_code`. `EmployeeDetails` exposes shortcut properties
`employee_code`, `full_name` and `status`.

---

## 5. Lifecycle rules in plain language

### 5.1 Department lifecycle

| State | Meaning | Can receive new/transferred employees? |
|---|---|---|
| `ACTIVE` | Normal usable department | Yes |
| `INACTIVE` | Retired organisational unit kept for history | No |

Explicit transitions:

- `deactivate_department(id)` — `ACTIVE → INACTIVE`; refused if any
  `ACTIVE` employee belongs to the department. `INACTIVE` employees may
  remain.
- `reactivate_department(id)` (alias `activate_department(id)`) —
  `INACTIVE → ACTIVE`; no extra membership rule.

Normal `update_department()` may change only `name` and/or `description`.
Supplying `status` is rejected with a message pointing to the lifecycle
methods. Repeating the current status (deactivating an inactive department or
reactivating an active one) raises `ValidationError`.

Deletion:

- `delete_department(id)` succeeds only when **no employee at all** (active
  or inactive) belongs to the department.
- The `ON DELETE RESTRICT` foreign key from `employees.department_id` is
  the final database guard.

### 5.2 Employee lifecycle

| State | Meaning | Eligible for new equipment? | Eligible as maintenance technician? |
|---|---|---|---|
| `ACTIVE` | Current employee | Yes | Yes |
| `INACTIVE` | Offboarded / inactive employee retained for history | No | No |

Explicit transitions:

- `deactivate_employee(id)` — `ACTIVE → INACTIVE`; refused while the
  employee:
  - holds any unreturned assignment (`returned_at IS NULL`), or
  - is the current technician (`assigned_technician_id`) on any
    `OPEN`/`IN_PROGRESS` maintenance request.

  Returned assignments, terminal maintenance requests, maintenance events
  and requester-only open requests do **not** block deactivation.
- `reactivate_employee(id)` — `INACTIVE → ACTIVE`; requires the employee's
  current department to be `ACTIVE`. If the department was deactivated while
  the employee was inactive, transfer the employee to an active department
  first.

Normal `update_employee()` may change `employee_code`, `full_name`, `phone`
and/or `department_id`. Supplying `status` is rejected.

Deletion:

- `delete_employee(id)` succeeds only when no assignment row and no
  maintenance request/event row refers to the employee.
- Otherwise deactivate the employee instead; this preserves Phase 02/03
  history. Database foreign keys (`ON DELETE RESTRICT`) are the final guard.

### 5.3 Transfers and inactive departments

`update_employee(id, {"department_id": target})`:

- if the target differs from the employee's current department, the target
  department must exist and be `ACTIVE`;
- if the employee's department is **not** being changed, in-place edits
  (name, phone, code) are allowed even when the current department is
  `INACTIVE`;
- the update changes only the employee row; assignment and maintenance rows
  keep their stored facts and event history.

This also means an inactive employee may be transferred to an active
department, but reactivation of that employee still requires their current
department to be active.

---

## 6. Validation rules in plain language

All validators are pure functions in
`app/validators/department_validator.py` and
`app/validators/employee_validator.py`. They reject unknown and
database-managed fields instead of silently ignoring them.

### Department create (`validate_new_department`)

- input must be a `dict`;
- allowed fields: `name`, `description`, `status`;
- immutable fields `id`, `created_at`, `updated_at` are rejected;
- `name`: required, trimmed, max 100 characters, no control characters;
- `description`: optional, trimmed, blank becomes `None`, max 500
  characters;
- `status`: optional, defaults to `ACTIVE`; accepts `DepartmentStatus`
  member or matching text after trimming; invalid values rejected.

### Department update (`validate_department_update`)

- input must be a `dict`;
- immutable fields rejected; `status` rejected with a message naming
  `deactivate_department()` and `reactivate_department()`;
- allowed fields: `name`, `description`;
- empty update rejected;
- supplied `name` / `description` follow the same normalization and limits
  as creation.

### Department filters, search and IDs

- `validate_department_filters(status)` requires a valid status value.
- `validate_department_search_term(term)` trims and rejects blank terms.
- `validate_department_id(value)` accepts positive integers and numeric
  strings; rejects booleans, zero, negatives and non-numeric input.

### Employee create (`validate_new_employee`)

- input must be a `dict`;
- allowed fields: `employee_code`, `full_name`, `phone`, `department_id`,
  `status`;
- immutable fields `id`, `created_at`, `updated_at` rejected;
- `employee_code`: required, trimmed, max 50, must match
  `^[A-Za-z0-9][A-Za-z0-9._/-]*$`;
- `full_name`: required, trimmed, max 100, no control characters;
- `phone`: optional; trimmed, blank becomes `None`, max 30, must contain at
  least one digit and only digits, spaces and `+ ( ) - . /`;
- `department_id`: required positive integer;
- `status`: optional, defaults to `ACTIVE`; accepts `EmployeeStatus` member
  or matching text after trimming.

### Employee update (`validate_employee_update`)

- input must be a `dict`;
- immutable fields rejected; `status` rejected with a message naming
  `deactivate_employee()` and `reactivate_employee()`;
- allowed fields: `employee_code`, `full_name`, `phone`, `department_id`;
- empty update rejected;
- supplied fields follow the same validation/normalization as creation.

### Employee filters, search and IDs

- `validate_employee_filters(department_id=None, status=None)` requires at
  least one criterion; validates supplied values.
- `validate_employee_search_term(term)` trims and rejects blank terms.
- `validate_employee_id(value)` accepts positive integers/numeric strings;
  rejects booleans, zero, negatives and non-numeric input.

---

## 7. Walkthrough: creating a department

`DepartmentService.create_department(data)`:

1. `validate_new_department(data)` checks and normalizes input.
2. The service asks `DepartmentRepository.get_by_name(name)` whether the
   name already exists. If so it raises `ValidationError`.
3. `DepartmentRepository.add(Department(**normalized))` opens a short write
   transaction (via `BaseRepository`), inserts the row with explicit
   `func.now()` timestamps, and returns the stored record (including
   timestamps).
4. If two callers pass the duplicate check simultaneously, the database
   UNIQUE constraint on `departments.name` rejects the loser. The repository
   translates **only** that conflict into `DuplicateDepartmentNameError`;
   the service catches it and raises the friendly `ValidationError`
   `"Department '<name>' already exists."`.

Why both checks? The pre-check gives a fast, friendly error in the normal
case; the UNIQUE constraint is the final authority under concurrency. Other
integrity failures (for example a `NULL` name or invalid status CHECK on a
fresh schema) remain plain `DatabaseError` rather than masquerading as a
duplicate-name error.

---

## 8. Walkthrough: creating an employee

`EmployeeService.create_employee(data)` uses one explicit transaction:

1. Validate input with `validate_new_employee(data)`.
2. Open `database.transaction()`.
3. Call `_get_active_department(department_id, connection)`:
   - loads the department row with `for_update=True` (row lock on
     PostgreSQL);
   - missing department → `NotFoundError`;
   - non-`ACTIVE` department → `ValidationError`
     `"Department '<name>' is INACTIVE and cannot receive employees."`.
4. Check `EmployeeRepository.get_by_code(employee_code)` for an existing
   duplicate; if found → `ValidationError`.
5. Insert the employee with `EmployeeRepository.add(employee, connection=...)`.
   The repository writes explicit `func.now()` timestamps. If the UNIQUE
   `employee_code` constraint fires, only `DuplicateEmployeeCodeError` is
   translated into the friendly `ValidationError`.
6. Commit when the transaction block exits.

Locking the department row serializes this operation with concurrent
department deactivation/deletion, so an employee cannot be hired into a
department that is being switched off at the same moment.

---

## 9. Walkthrough: updating and transferring an employee

`EmployeeService.update_employee(employee_id, changes)`:

1. Validate the ID and changes.
2. Open one transaction.
3. Lock the employee row (`for_update=True`); missing → `NotFoundError`.
4. If `department_id` is supplied **and differs** from the current
   department:
   - lock the target department and require it to be `ACTIVE`.
   - if the target is the same department (or `department_id` is omitted),
     no department check is performed; in-place edits remain possible even
     when the current department is inactive.
5. If `employee_code` is supplied and differs from the current code, check
   that another employee does not already use it.
6. Apply normalized changes to the employee dataclass and call
   `EmployeeRepository.update(updated, connection=...)`.
   The repository:
   - updates writable columns only (`employee_code`, `full_name`, `phone`,
     `department_id`, `status`);
   - leaves `created_at` untouched and sets `updated_at = func.now()`;
   - raises `NotFoundError` if zero rows changed;
   - translates only employee-code UNIQUE conflicts into
     `DuplicateEmployeeCodeError`, which the service turns into
     `ValidationError`.
7. Commit.

Only the employee row changes. Assignment and maintenance rows are not
touched, which is why transfer history tests verify that old rows still
point to the same employee and preserve their dates/conditions/events.

---

## 10. Walkthrough: lifecycle and safe deletion

### `DepartmentService.deactivate_department(id)`

1. Validate ID.
2. Transaction: lock the department row (`for_update=True`); missing →
   `NotFoundError`.
3. If already `INACTIVE` → `ValidationError`.
4. Count employees in the department with `status = ACTIVE` using
   `EmployeeRepository.count_by_department(..., status='ACTIVE')`.
   If `> 0` → `ValidationError` explaining how many active employees must
   be moved or deactivated first.
5. Update status to `INACTIVE` (refreshes `updated_at`) and commit.

`INACTIVE` employees do not block deactivation; they remain in the
department with all history.

### `DepartmentService.reactivate_department(id)` / `activate_department(id)`

1. Validate ID.
2. Transaction: lock the department row; missing → `NotFoundError`.
3. If already `ACTIVE` → `ValidationError`.
4. Update status to `ACTIVE` and commit. `activate_department` simply calls
   `reactivate_department`; it exists as an explicit alias for callers who
   pair activation/deactivation terminology.

### `DepartmentService.delete_department(id)`

1. Validate ID.
2. Transaction: lock the department row; missing → `NotFoundError`.
3. Count all employees in the department (any status). If `> 0` →
   `ValidationError` explaining the department cannot be deleted while
   employees belong to it.
4. Delete the row and commit. The `ON DELETE RESTRICT` foreign key remains
   the final defense against a concurrent insert.

### `EmployeeService.deactivate_employee(id)`

1. Validate ID.
2. Transaction: lock the employee row; missing → `NotFoundError`.
3. If already `INACTIVE` → `ValidationError`.
4. `AssignmentRepository.count_active_for_employee(id)` counts rows with
   `returned_at IS NULL`. Non-zero → `ValidationError` ("still holds N
   equipment item(s)").
5. `MaintenanceRepository.count_active_for_technician(id)` counts rows
   where `assigned_technician_id = id` and status is `OPEN` or
   `IN_PROGRESS`. Non-zero → `ValidationError`.
6. Update status to `INACTIVE` and commit.

Only status changes; assignment/maintenance history is untouched. A failed
check rolls back the whole transaction, leaving the employee `ACTIVE`.

### `EmployeeService.reactivate_employee(id)`

1. Validate ID.
2. Transaction: lock the employee row; missing → `NotFoundError`.
3. If already `ACTIVE` → `ValidationError`.
4. Load the employee's current department with `for_update=True` and
   require `ACTIVE`; missing or inactive → `NotFoundError` /
   `ValidationError`.
5. Update status to `ACTIVE` and commit.

### `EmployeeService.delete_employee(id)`

1. Validate ID.
2. Transaction: lock the employee row; missing → `NotFoundError`.
3. `AssignmentRepository.count_by_employee(id)` counts every assignment row
   (returned or open).
4. `MaintenanceRepository.count_references_by_employee(id)` counts
   maintenance request rows where the employee is requester or technician,
   plus maintenance event rows where the employee is technician.
5. If either count is non-zero → `ValidationError` instructing the caller
   to deactivate instead.
6. Delete the row and commit. Foreign keys are the final guard.

Why count events as well as request rows? An employee can be reassigned away
from a request while still appearing as the technician on an old
`TECHNICIAN_ASSIGNED` or `TECHNICIAN_REASSIGNED` event. Deleting the
employee would otherwise fail or erase that history; the count prevents it
with a clear error.

---

## 11. Integration with assignments and maintenance

### 11.1 Assignment rules

`AssignmentService.assign_equipment(data)`:

1. Validate the input.
2. Open one transaction.
3. Lock the equipment row (`for_update=True`); missing → `NotFoundError`.
4. Lock the employee row (`for_update=True`); missing → `NotFoundError`;
   status not `ACTIVE` → `ValidationError` ("inactive and cannot receive
   new equipment assignments").
5. Check equipment availability/status and that no active assignment exists.
6. Insert the assignment row and mark equipment `ASSIGNED` in the same
   transaction.
7. Commit.

**Lock order matters:** equipment is locked before employee. This matches
the equipment-first order used by maintenance workflows and prevents a
deadlock between concurrent assignment and maintenance creation. (This was
discovered during real PostgreSQL verification — see §13.)

Returning equipment and reading assignment history continue to work for
inactive employees: deactivation only blocks *new* assignments, and
historical rows remain readable.

### 11.2 Maintenance rules

`MaintenanceService.assign_technician(request_id, data)` (also used by
`reassign_technician`):

1. Lock the maintenance request row.
2. Reject terminal requests and validate assignment input.
3. Lock the technician employee row (`for_update=True`); missing →
   `NotFoundError`; status not `ACTIVE` → `ValidationError` ("inactive and
   cannot be assigned as a maintenance technician").
4. Reject assigning the same technician already on the request; otherwise
   update the current technician fields and append the
   `TECHNICIAN_ASSIGNED` / `TECHNICIAN_REASSIGNED` event in the same
   transaction.
5. Commit.

An inactive employee may still be recorded as the **requesting employee**
on a new maintenance request (the requirement restricts new equipment
assignments and technician roles only). Reading maintenance requests,
events, counts and technician history continues to work for inactive
employees.

### 11.3 Why deactivation checks active work

If an active employee could be deactivated while still holding equipment or
serving as the technician on an open repair, the system would contain a
contradiction: an inactive employee with active responsibilities. The rule
is therefore:

- return all outstanding equipment first;
- reassign/close any `OPEN`/`IN_PROGRESS` maintenance where they are the
  current technician;
- then deactivate.

History-only references (returned assignments, terminal maintenance,
events, requester-only requests) do not block deactivation, because they no
longer represent current responsibilities.

### 11.4 Concurrency on PostgreSQL

- `EmployeeService.create_employee` locks the target department row, and
  the UNIQUE constraint on `employee_code` guarantees one winner under
  concurrent duplicate creation.
- `DepartmentService.deactivate_department` locks the department row, and
  `create_employee` locks the same row, so deactivation vs hiring has
  exactly one winner (tested on PostgreSQL).
- `EmployeeService.deactivate_employee` locks the employee row, and
  `AssignmentService.assign_equipment` locks equipment then employee; if
  deactivation wins, assignment sees the inactive status and rejects; if
  assignment wins, deactivation waits on the employee lock and its active
  assignment count sees the committed assignment, so deactivation is
  blocked (tested on PostgreSQL).
- `MaintenanceService.assign_technician` locks employee rows too, using the
  same "check ACTIVE under lock" pattern.

SQLite ignores `FOR UPDATE`; on SQLite these rules are verified sequentially,
while real row-locking concurrency is verified on PostgreSQL.

---

## 12. Database schema, constraints and migration

### 12.1 Fresh schema

Fresh databases have all columns above plus:

- `departments.name` UNIQUE;
- `employees.employee_code` UNIQUE;
- `employees.department_id` FK → `departments.id` with `ON DELETE RESTRICT`;
- `ck_departments_status` and `ck_employees_status` CHECK constraints;
- `idx_departments_status`, `idx_employees_department`,
  `idx_employees_status`;
- all earlier equipment/assignment/maintenance constraints and indexes.

Existing foreign keys on assignments/maintenance also use
`ON DELETE RESTRICT`, so even a direct repository delete cannot silently
remove referenced history.

### 12.2 Upgrading a Phase 01/02/03 database

`Database.initialize()` runs `metadata.create_all()` and then
`migrate_schema()`. For existing tables the migration adds missing columns:

- `departments`: `description TEXT`, `status VARCHAR(20) NOT NULL DEFAULT
  'ACTIVE'`, `created_at TIMESTAMP`, `updated_at TIMESTAMP`;
- `employees`: `status VARCHAR(20) NOT NULL DEFAULT 'ACTIVE'`,
  `created_at TIMESTAMP`, `updated_at TIMESTAMP`.

Then it ensures Phase 04 indexes:

- `idx_departments_status`;
- `idx_employees_department`;
- `idx_employees_status`.

The migration is additive and idempotent: no row is deleted or rewritten, no
column is dropped and no table is rebuilt. Legacy department/employee rows
receive `status = 'ACTIVE'` from the column default; `description` and
legacy timestamps stay `NULL` because the historical schema never recorded
those facts and SQLite cannot add a column with a non-constant
`CURRENT_TIMESTAMP` default.

New rows written through repositories receive explicit `func.now()`
timestamps for both `created_at` and `updated_at`; updates refresh only
`updated_at`.

**Limitation:** portable `ALTER TABLE ... ADD COLUMN` cannot attach new
CHECK constraints to existing SQLite/PostgreSQL tables. Migrated databases
gain columns, defaults, indexes and all existing unique/foreign-key
protections; validators and services enforce allowed status values. Fresh
databases contain both new CHECK constraints.

**Rollback guidance:** rolling back to Phase 03 code leaves the extra
nullable/defaulted columns and indexes in place; Phase 03 queries continue
working. A full schema rollback requires a backup first and engine-specific
`DROP INDEX` / `ALTER TABLE ... DROP COLUMN` only after confirming no
Phase 04 employee/department data must be kept. The project does not
downgrade data automatically.

---

## 13. Tests: what they prove

Final suite: **447 tests**. Without `TEST_POSTGRES_URL`: 447 discovered,
431 passed, 16 skipped (all PostgreSQL tests). With a disposable
PostgreSQL 17.11 instance: **447 passed, 0 failed, 0 skipped**.
`python -m compileall -q app tests` exited 0.

| Group | Tests |
|---|---:|
| Configuration | 11 |
| Equipment validator/repository/service | 20 / 18 / 29 |
| Assignment validator/repository/service | 29 / 19 / 36 |
| Database schema, constraints, indexes, rollback | 38 |
| Maintenance validator/repository/service | 29 / 11 / 37 |
| Maintenance Phase 02 integration | 3 |
| Migrations (SQLite legacy Phase 01/02/03) | 14 |
| PostgreSQL integration (Phase 02/03/04 + legacy migration + races) | 16 |
| Department validator/repository/service (new) | 16 / 11 / 23 |
| Employee validator/repository/service (new) | 23 / 15 / 36 |
| Employee/department integration (new) | 13 |
| **Total** | **447** |

The 16 skipped tests without PostgreSQL are exactly
`tests/test_postgres_integration.py`.

### What the new Phase 04 tests cover

- **Validators:** defaults, trimming, enum values and explicit inactive
  creation, length/pattern/control-character rules, invalid IDs/statuses,
  rejected immutable/unknown fields, status rejection in updates, filters
  requiring at least one criterion, search term trimming.
- **Repositories:** add/get/get_by_code/list/update/delete; timestamp
  behavior (`created_at` preserved, `updated_at` refreshed); unique
  conflicts translated precisely to `DuplicateEmployeeCodeError` /
  `DuplicateDepartmentNameError`; FK/CHECK failures stay plain
  `DatabaseError`; joined `list_details` with department name; single-query
  filtering/search; counts by department/status.
- **Department service:** create/get/list/search/filter; update name and
  description; duplicate-name translation; lifecycle deactivate/reactivate
  and `activate_department` alias; blocking deactivation while ACTIVE
  employees exist and allowing it with only INACTIVE employees; safe
  deletion blocking any employee; missing/invalid ID errors; listing
  department employees by status.
- **Employee service:** create (active default, explicit inactive, blank
  phone normalization, duplicate code rejection, missing/inactive
  department rejection); read/list/active/inactive/filter/search; update
  descriptive fields and transfers; in-place edits allowed in inactive
  department; target inactive department rejected; duplicate code rejected
  while own code allowed; deactivate blocked by active assignment or active
  technician role, allowed after return/completion/cancellation or with
  requester-only history; reactivation requires active department; safe
  deletion blocked as requester, technician, event participant, or with an
  assignment history row.
- **Integration on SQLite:** inactive employee cannot receive assignment or
  technician role (including reassignment); return/completion and
  reactivation restore eligibility; department transfer leaves assignment
  and maintenance history unchanged; active assignment/technician blocks
  deactivation; inactive department blocks new employee and transfer but
  allows in-place edits; reactivation requires active department;
  department/employee deletion protections; inactive employee may still
  request maintenance.
- **Database schema:** fresh Phase 04 columns/defaults, status CHECK
  constraints, indexes, FK `ON DELETE RESTRICT`.
- **Migration tests:** Phase 01 legacy, Phase 02 legacy, Phase 03 legacy on
  SQLite; idempotence; preserved rows/history; added indexes/defaults.
- **PostgreSQL integration (16):** all Phase 02/03 tests remain, legacy
  Phase 02 schema migration now also asserts Phase 04 columns/defaults/
  indexes; Phase 04 tests cover full lifecycle + transfer history, active
  technician work block + preserved history, precise duplicate-vs-FK/CHECK
  translation, and three real two-thread races (same-code employee create,
  deactivation vs assignment, department deactivation vs hiring).
- **Compile check:** all application and test modules compile.

---

## 14. Design notes and limitations

- **Migrated CHECK constraints:** additive migration cannot add
  `ck_departments_status` / `ck_employees_status` to existing tables;
  fresh schemas have them and validators/services enforce status values.
- **Legacy timestamps:** migrated pre-Phase-04 rows have `NULL` timestamps
  and `NULL` description; new writes set timestamps explicitly.
- **SQLite concurrency:** `FOR UPDATE` is ignored by SQLite; row-locking
  tests and guarantees are PostgreSQL-specific. SQLite tests verify rules
  sequentially.
- **Concurrency coverage:** three dedicated Phase 04 races run on PostgreSQL.
  Other races (duplicate department creation, department deletion vs
  employee entry, technician assignment vs deactivation) rely on the same
  transaction/locking/unique patterns but are not separate two-thread tests
  in this phase.
- **Inactive requester:** an inactive employee may still be recorded as a
  maintenance requester; they cannot be assigned as technician or receive
  new equipment.
- **Flat model:** no department hierarchy/cost center/manager; employee has
  a single `full_name` and optional `phone`. No address/email split.
- **No GUI/API/auth/CI:** Phase 04 remains a backend core with services as
  the contract. The existing `app.main` demo was not expanded for Phase 04
  and remains compatible through defaults. No GitHub Actions workflow was
  added; PostgreSQL verification is reproducible with the commands in the
  completion report and final audit.
- **Error messages:** `DatabaseError` includes underlying driver details for
  diagnostics, matching earlier phases; a future UI should sanitize them.

---

## 15. Quick API reference

| Service method | Purpose |
|---|---|
| `DepartmentService.create_department(data)` | Create department (defaults `ACTIVE`, optional description/status) |
| `get_department(id)` / `list_departments()` | Retrieve one / list sorted by name |
| `search_departments(term)` / `filter_departments(status)` | Search name/description / filter by status |
| `list_employees(department_id, status=None)` | Joined employee list for one department |
| `update_department(id, changes)` | Edit name/description only |
| `deactivate_department(id)` / `reactivate_department(id)` / `activate_department(id)` | Explicit lifecycle |
| `delete_department(id)` | Safe delete only when no employees belong |
| `EmployeeService.create_employee(data)` | Create in an existing ACTIVE department (defaults `ACTIVE`) |
| `get_employee(id)` / `list_employees()` | Retrieve one / list joined details sorted by code |
| `get_employees_by_department(department_id, status=None)` | Joined employee list for a department |
| `list_active_employees()` / `list_inactive_employees()` | Status lists |
| `search_employees(term)` / `filter_employees(department_id=None, status=None)` | Search code/name / filter by department and/or status |
| `update_employee(id, changes)` | Edit fields or transfer to an ACTIVE department |
| `deactivate_employee(id)` / `reactivate_employee(id)` | Explicit lifecycle with work/history protections |
| `delete_employee(id)` | Safe delete only when no assignment/maintenance history refers to employee |

Repository additions include:
`DepartmentRepository.get_by_name`, `search_by_text`, `filter_by_status`,
`update`, `delete`, and `for_update` option on `get`;
`EmployeeRepository.get_by_code`, `list_details`, `list_by_department`,
`count_by_department`, `update`, `delete`, and `for_update` option on
`get`; `AssignmentRepository.count_active_for_employee`,
`count_by_employee`; `MaintenanceRepository.count_active_for_technician`,
`count_references_by_employee`.

---

## 16. Hands-on exercises

1. Create a department with a description, deactivate it while empty,
   reactivate it, and print `is_active` at each step.
2. Try to create an employee in an `INACTIVE` department and explain which
   lock/check rejects it.
3. Create an employee, assign equipment, then try to deactivate the
   employee. Return the equipment and try again. Inspect assignment history
   after deactivation and reactivation.
4. Assign the employee as technician on an `OPEN` maintenance request, try
   to deactivate, then reassign the request to another technician and retry.
   Why is requester-only history different from active technician work?
5. Transfer an employee to another department and prove that old assignment
   and maintenance rows still have the same employee ID, dates and events.
6. Deactivate a department that has one `ACTIVE` and one `INACTIVE`
   employee. Deactivate the active employee, retry department deactivation,
   then try to delete the department — explain why deletion is still
   blocked.
7. Reproduce the precise error translation test: insert an invalid status
   directly through a repository on SQLite and PostgreSQL and confirm it
   raises plain `DatabaseError`, not `Duplicate...Error`.
8. Run the legacy migration tests and list which columns/indexes are added
   for Phase 04 and why the new CHECK constraints are absent on migrated
   tables.
9. On PostgreSQL, race `deactivate_employee` against `assign_equipment` and
   inspect the final employee status, active assignment count and equipment
   status for each winner.
10. Run the full suite once without `TEST_POSTGRES_URL` and once with it;
    confirm `OK (skipped=16)` versus `OK` and explain each skip reason.

---

## 17. Glossary and checklist

- **Active department** — status `ACTIVE`; may receive new or transferred
  employees.
- **Inactive department** — status `INACTIVE`; keeps history and inactive
  members but cannot receive new/transferred employees.
- **Active employee** — status `ACTIVE`; eligible for new equipment
  assignments and maintenance technician work.
- **Inactive employee** — status `INACTIVE`; history preserved and readable,
  but no new equipment assignments or technician roles.
- **Safe deletion** — physical deletion only when no referencing
  history/members exist; otherwise the lifecycle deactivation/retention path
  is used.
- **Narrow conflict exception** — `DuplicateEmployeeCodeError` /
  `DuplicateDepartmentNameError`, raised only for the exact UNIQUE
  violation so other integrity errors remain plain `DatabaseError`.
- **Joined details** — `EmployeeDetails` pairing an `Employee` with
  `department_name` from one JOIN query.
- **Row lock** — `SELECT ... FOR UPDATE` on PostgreSQL held until the
  transaction ends; ignored by SQLite.
- **Additive migration** — only adds missing columns/indexes; never deletes
  or rewrites rows.

Checklist before presenting Phase 04:

- [ ] Can you draw the department and employee lifecycle states and allowed
      transitions?
- [ ] Can you explain why `status` is rejected by normal update validators?
- [ ] Can you trace `create_employee` through department lock, duplicate
      check, insert and exception translation?
- [ ] Can you explain why employee deactivation is blocked by active
      assignment/technician work but not by history?
- [ ] Can you explain why department deactivation and deletion have
      different membership rules?
- [ ] Can you explain why assignment locks equipment before employee and
      how that fixed the PostgreSQL deadlock?
- [ ] Can you describe the additive migration columns/indexes and the
      migrated-table CHECK-constraint limitation?
- [ ] Can you run both suites and read the exact summary counts?
