# Algorithms and Logic

This document explains the logic of every implemented operation: purpose,
input, step-by-step execution, output, and the validation/error
conditions. Simple pseudocode is used where it helps.

Implemented topics (nothing speculative):

1. Application start, schema creation and migration
2. Configuration resolution and production guard
3. Connection and transaction management
4. Equipment creation
5. Equipment update
6. Equipment deactivation (soft delete)
7. Equipment search
8. Equipment filtering
9. Assignment creation (assign equipment)
10. Equipment return
11. Assignment status calculation
12. Assignment history and overdue lists
13. Assignment validation algorithms
14. History protection (why records are never hard-deleted)

---

## 1. Application start, schema creation and migration

**Purpose:** make sure the database has the current schema before any
service runs, without destroying existing data.
**Input:** database URL from `load_config()`.
**Output:** initialized database and a list of columns added by the
migration (empty for a fresh/up-to-date database).
**Implemented in:** `app/main.py::run_demo`,
`app/core/database.py::Database.initialize`,
`app/core/migrations.py::migrate_schema`.

```text
procedure run_demo
    config ← load_config()
    database ← Database(config.database_url)
    added ← database.initialize()
    if added ≠ []: print "migrated columns ..."
    try:
        build repositories and services on database
        run demo workflow
    finally:
        database.dispose()
end

procedure initialize()
    metadata.create_all(engine)       # idempotent: creates only missing tables
    return migrate_schema(engine)
end

procedure migrate_schema(engine)
    applied ← []
    with one transaction/connection:
        if "assignments" table does not exist: return applied
        existing ← column names of assignments
        for each Phase 02 column not in existing:
            ALTER TABLE assignments ADD COLUMN ...
            applied.append(column)
        CREATE INDEX IF NOT EXISTS ... (employee, expected date)
    return applied
end
```

**Important conditions**

- `create_all` leaves existing tables untouched; it is not a destructive
  rebuild.
- The migration is additive and idempotent. A second `initialize()` adds
  nothing.
- Fresh databases already have all four columns from `create_all`, so the
  migration list is empty.
- The migration does not add the new CHECK constraints to an existing
  SQLite table (SQLite limitation); validators and services still enforce
  those rules.

## 2. Configuration resolution and production guard

**Purpose:** choose the database from the environment and refuse unsafe
production setups.
**Implemented in:** `app/core/config.py::load_config`.

```text
function load_config()
    load optional .env (real environment variables win)
    environment ← APP_ENV or "development"; lowercase
    if environment not in {development, testing, production}: error

    url ← DATABASE_URL
    if url is empty:
        path ← IT_ASSET_MANAGEMENT_DB or data/it_asset_management.db
        url ← "sqlite:///" + path

    config ← AppConfig(url, environment)
    if environment = production and url is SQLite:
        raise ConfigurationError
    return config
end
```

**Why the guard exists:** a production deployment that silently writes to
a local SQLite file would have no shared data, no server backups and no
concurrency control. Failing at startup is safer than running wrongly.

## 3. Connection and transaction management

**Purpose:** every connection/transaction behaves identically, and
multi-table workflows are atomic.
**Implemented in:** `app/core/database.py::Database`,
`app/repositories/base.py::BaseRepository`.

```text
Database.connect():
    open engine connection; close automatically

Database.transaction():
    engine.begin(): commit on normal exit, rollback on exception

repository._read_connection(connection):
    if caller supplied a connection: use it (caller closes)
    else: open a short read connection

repository._write_connection(connection):
    if caller supplied a connection: use it (caller commits)
    else: open a transaction (commit/rollback here)
```

**Engine-specific setup** happens on every new connection:

- SQLite: `PRAGMA foreign_keys = ON` (foreign keys are off by default and
  are a per-connection setting).
- PostgreSQL: `SET TIME ZONE 'UTC'` (keeps `now()` consistent with the
  naive-UTC timestamps produced by validators).

**Concurrency:** `SELECT ... FOR UPDATE` locks a row on PostgreSQL. SQLite
ignores the clause but serializes write transactions. The partial unique
index remains the final duplicate protection on both engines.

## 4. Equipment creation

**Purpose:** register a new item with checked, normalized data.
**Input:** `data` dict (optional fields and status may be omitted).
**Output:** stored `Equipment` or an exception.
**Implemented in:** `EquipmentService.create_equipment`,
`validate_equipment_data`, `EquipmentRepository.add`.

```text
function create_equipment(data)
    normalized ← validate_equipment_data(copy of data)
    if normalized.status = "ASSIGNED":
        raise ValidationError("use the assignment workflow")
    existing ← repository.get_by_asset_code(normalized.asset_code)
    if existing ≠ null:
        raise ValidationError("asset code already exists")
    return repository.add(Equipment(**normalized))
end
```

```text
procedure repository.add(equipment)          # own transaction
    try:
        INSERT INTO equipment (...) VALUES (bound parameters)
    except IntegrityError:
        rollback; raise DatabaseError
    return get(new_id)                       # re-read generated id/timestamps
end
```

**Validation/error conditions**

- any equipment validation rule broken → `ValidationError`, nothing stored;
- new item requested as `ASSIGNED` → `ValidationError` (only the
  assignment workflow may create that state);
- duplicate asset code → friendly `ValidationError` before the insert; the
  UNIQUE constraint is the second safety net;
- constraint violation at insert → `DatabaseError`, transaction rolled
  back.

## 5. Equipment update

**Purpose:** change selected fields while all business rules still apply
to the final result.
**Input:** `equipment_id`, partial `changes` dict.
**Output:** updated `Equipment`, or `NotFoundError` / `ValidationError`.
**Implemented in:** `EquipmentService.update_equipment`.

The key idea is **merge-then-validate**: existing values and changes are
combined into one complete record, and that result is validated exactly
like a creation.

```text
function update_equipment(id, changes)
    existing ← repository.get(id)
    if existing = null: raise NotFoundError(id)

    if changes contains status:
        if existing.status = ASSIGNED and new status ≠ ASSIGNED:
            raise ValidationError("return the equipment first")
        if new status = ASSIGNED and existing.status ≠ ASSIGNED:
            raise ValidationError("use the assignment workflow")

    current ← asdict(existing)
    remove id, created_at, updated_at
    for (field, value) in changes: current[field] = value

    normalized ← validate_equipment_data(current)
    other ← repository.get_by_asset_code(normalized.asset_code)
    if other ≠ null and other.id ≠ existing.id:
        raise ValidationError("asset code already exists")

    updated ← dataclasses.replace(existing, **normalized)
    return repository.update(updated)
end
```

```text
procedure repository.update(equipment)        # own transaction
    try:
        UPDATE equipment SET business columns..., updated_at = now()
        WHERE id = ?
    except IntegrityError:
        rollback; raise DatabaseError
    if 0 rows affected:
        rollback; raise NotFoundError(id)
    return get(equipment.id)
end
```

**Phase 02 status guard:** the equipment service refuses manual entry into
`ASSIGNED` and refuses changing an assigned item to another status. The
assignment service is the only writer of those transitions, so equipment
status and assignment history cannot drift apart.

## 6. Equipment deactivation (soft delete)

**Purpose:** remove an item from active inventory without destroying
history.
**Input:** `equipment_id`.
**Output:** `Equipment` with status `RETIRED`.
**Implemented in:** `EquipmentService.deactivate_equipment`.

```text
function deactivate_equipment(id)
    existing ← repository.get(id)
    if existing = null: raise NotFoundError(id)
    if existing.status = RETIRED: raise ValidationError("already retired")
    if existing.status = ASSIGNED:
        raise ValidationError("return it through the assignment workflow first")
    return repository.update(replace(existing, status = RETIRED))
end
```

**Why deactivation instead of DELETE:**

- assignment/maintenance history keeps pointing at a real row;
- `ON DELETE RESTRICT` would block a hard delete anyway;
- a retired state keeps the inventory audit-ready;
- the assignment service refuses retired equipment.

## 7. Equipment search

**Purpose:** find items by free text without knowing which field holds it.
**Input:** non-empty search term.
**Output:** matching items sorted by asset code.
**Implemented in:** `EquipmentService.search_equipment`,
`EquipmentRepository.search_by_text`.

```text
function search_equipment(term)
    text ← trim(term)
    if text = "": raise ValidationError
    return repository.search_by_text(text)
end

function repository.search_by_text(term)
    pattern ← "%" + term + "%"
    SELECT ... FROM equipment
    WHERE asset_code ILIKE ? OR name ILIKE ? OR category ILIKE ?
       OR brand ILIKE ? OR model ILIKE ? OR serial_number ILIKE ?
    ORDER BY asset_code
end
```

**Properties/conditions**

- the term is a bound parameter; SQL injection is not possible through it;
- `ILIKE` provides case-insensitive matching on SQLite and PostgreSQL;
- no match returns an empty list (not an error);
- `%`/`_` inside the term act as SQL wildcards (documented limitation);
- category is searched as text, so `printer` finds category `PRINTER`.

## 8. Equipment filtering

**Purpose:** list a precise subset by exact category and/or status.
**Input:** `category` and/or `status`; at least one required.
**Output:** matching items sorted by asset code.
**Implemented in:** `EquipmentService.filter_equipment`,
`validate_equipment_filters`, `EquipmentRepository.filter_by`.

```text
function filter_equipment(category, status)
    validated ← validate_equipment_filters(category, status)
        # both empty             → ValidationError
        # unknown category/status → ValidationError
    return repository.filter_by(**validated)
end

function repository.filter_by(category, status)
    conditions ← []
    if category ≠ null: conditions += (category = :category)
    if status   ≠ null: conditions += (status = :status)
    SELECT ... WHERE <conditions joined by AND> ORDER BY asset_code
end
```

Only SQLAlchemy expressions and bound values are combined; no SQL text is
built from user input. The repository returns everything when both are
`None`, but the service forbids that case so `list_equipment()` remains the
explicit "everything" operation.

## 9. Assignment creation (assign equipment)

**Purpose:** give one available item to one existing employee and update
both tables atomically.
**Input:** dict with `equipment_id`, `employee_id`,
`condition_at_delivery`; optional `assigned_at`, `expected_return_date`,
`notes`.
**Output:** stored `Assignment`.
**Implemented in:** `AssignmentService.assign_equipment`,
`validate_new_assignment`, `AssignmentRepository.add`.

```text
function assign_equipment(data)
    normalized ← validate_new_assignment(data)

    with one transaction as connection:
        employee ← employee_repository.get(normalized.employee_id, connection)
        if employee = null: raise NotFoundError

        equipment ← equipment_repository.get(
            normalized.equipment_id, connection, for_update = true)
        if equipment = null: raise NotFoundError

        check availability:
            RETIRED   → ValidationError
            IN_REPAIR → ValidationError
            ASSIGNED  → ValidationError
            anything ≠ IN_STOCK → ValidationError

        active ← assignment_repository.get_active_for_equipment(
            equipment.id, connection)
        if active ≠ null: raise ValidationError("already assigned")

        try:
            saved ← assignment_repository.add(new Assignment(...), connection)
        except DatabaseError:                 # partial unique index
            raise ValidationError("already assigned")

        equipment_repository.update(
            replace(equipment, status = "ASSIGNED"), connection)

        return saved                            # transaction commits here
end
```

**Business rules and why**

- Employee and equipment existence is checked before writing.
- Only `IN_STOCK` is assignable; retired/in-repair items are rejected.
- An open assignment check gives a friendly message; the partial unique
  index catches the concurrent case.
- Both writes use one connection. If the equipment update fails, the
  assignment insert is rolled back. There is no "assigned item without an
  assignment record" and no "assignment record for an item still in
  stock".
- `for_update=True` serializes two concurrent assigns on PostgreSQL.

## 10. Equipment return

**Purpose:** record the return and make the item available again, atomically.
**Input:** assignment ID and dict with `condition_at_return`; optional
`returned_at`, `return_notes`.
**Output:** updated `Assignment` with return fields.
**Implemented in:** `AssignmentService.return_equipment`,
`validate_return_data`, `AssignmentRepository.update_return`.

```text
function return_equipment(assignment_id, data)
    id ← validate_assignment_id(assignment_id)

    with one transaction as connection:
        assignment ← assignment_repository.get(id, connection, for_update=true)
        if assignment = null: raise NotFoundError
        if assignment.returned_at ≠ null:
            raise ValidationError("already returned")

        normalized ← validate_return_data(assignment, data)

        equipment ← equipment_repository.get(
            assignment.equipment_id, connection, for_update=true)
        if equipment = null: raise NotFoundError
        if equipment.status ≠ "ASSIGNED":
            raise ValidationError("equipment is not in assigned state")

        saved ← assignment_repository.update_return(
            replace(assignment,
                    returned_at = normalized.returned_at,
                    condition_at_return = normalized.condition_at_return,
                    return_notes = normalized.return_notes),
            connection)

        equipment_repository.update(
            replace(equipment, status = "IN_STOCK"), connection)

        return saved
end
```

**Important conditions**

- Returning twice is impossible; the second request sees `returned_at`.
- Return cannot be before `assigned_at` (validator + database CHECK).
- Return condition must be one of the five condition values.
- Only return columns are written. Delivery condition, delivery notes,
  employee, equipment and assigned date remain unchanged as history.
- The equipment must really be `ASSIGNED`; if someone changed it manually,
  the service reports the inconsistency instead of hiding it.
- If the equipment update fails, the return update rolls back.

## 11. Assignment status calculation

**Purpose:** derive `ACTIVE`/`OVERDUE`/`RETURNED` without storing a status
that could contradict the dates.
**Implemented in:** `Assignment.get_status(today=None)`.

```text
function get_status(today = current local date)
    if returned_at ≠ null: return "RETURNED"
    if expected_return_date ≠ null:
        if expected_return_date < today: return "OVERDUE"
    return "ACTIVE"
end
```

**Boundary rule:** an item expected back *today* is still `ACTIVE`; it
becomes `OVERDUE` the day after the expected date. A returned item is
never overdue, even if it came back late.

`AssignmentDetails.status` calls `get_status()` for display. The overdue
query uses the same `expected_return_date < today` comparison, so the list
and the displayed status agree.

## 12. Assignment history and overdue lists

**Purpose:** answer "who used this item?", "what does this employee hold?",
and "what is late?".
**Implemented in:** `AssignmentService` read methods,
`AssignmentRepository` list methods.

```text
equipment history(id):
    verify equipment exists (else NotFoundError)
    SELECT assignment JOIN equipment JOIN employee
    WHERE equipment_id = id
    ORDER BY assigned_at DESC, id DESC

employee history(id):
    verify employee exists (else NotFoundError)
    same JOIN, WHERE employee_id = id, newest first

active assignments:
    SELECT ... WHERE returned_at IS NULL ORDER BY assigned_at

employee's current equipment:
    WHERE employee_id = id AND returned_at IS NULL

overdue(today):
    WHERE returned_at IS NULL
      AND expected_return_date IS NOT NULL
      AND expected_return_date < today
    ORDER BY expected_return_date, id
```

History order is newest first; active lists are oldest first (the item
held longest appears first). The JOIN adds asset code, equipment name,
employee code and employee name so the future UI needs no extra lookups.

## 13. Assignment validation algorithms

### 13.1 New assignment

**Input:** dict. **Output:** normalized dict. **Implemented in:**
`validate_new_assignment`.

```text
function validate_new_assignment(data)
    if data is not dict: raise ValidationError

    if "status" in data:
        raise ValidationError("status is calculated, not input")
    reject unknown fields not in {equipment_id, employee_id, assigned_at,
        expected_return_date, condition_at_delivery, notes}

    equipment_id ← positive integer (required; bool/0/negative/text reject)
    employee_id  ← positive integer (required)
    condition    ← required member of {NEW, GOOD, FAIR, POOR, DAMAGED}

    assigned_at ← parse optional datetime, default current UTC;
                  timezone-aware input converted to UTC;
                  stored as YYYY-MM-DD HH:MM:SS

    expected_return_date ← parse optional YYYY-MM-DD
    if expected date < date part of assigned_at: error

    notes ← trimmed optional text (blank → null)
    return normalized dict
end
```

### 13.2 Return

**Input:** existing `Assignment` + dict. **Output:** normalized dict.
**Implemented in:** `validate_return_data`.

```text
function validate_return_data(assignment, data)
    reject status marker and unknown fields (only returned_at,
        condition_at_return, return_notes are allowed)

    condition ← required valid condition
    returned_at ← optional datetime, default current UTC,
                  timezone-aware → UTC

    if date(returned_at) < date(assignment.assigned_at): error
    return normalized dict
end
```

### 13.3 Report date

`validate_report_date` accepts `None` (today), a `date`, a `datetime`, or a
`YYYY-MM-DD` string; anything else raises `ValidationError`. This keeps
overdue tests deterministic without patching the clock.

## 14. History protection

**Purpose:** existing records with history must never be silently
destroyed.
**Implemented by:** schema foreign keys + missing deletion APIs.

```text
rule 1: assignments.equipment_id → equipment(id) ON DELETE RESTRICT
rule 2: assignments.employee_id  → employees(id) ON DELETE RESTRICT
rule 3: maintenance_requests.equipment_id → equipment(id) ON DELETE RESTRICT
rule 4: employees.department_id → departments(id) ON DELETE RESTRICT
rule 5: repositories expose NO delete method for equipment or employees;
        only departments can be deleted (RESTRICT raises DatabaseError
        while employees exist)
rule 6: leaving inventory happens via status RETIRED (service only)
rule 7: assignment rows are only updated in their return columns; original
        assignment facts are never overwritten by this phase
```

Consequence: any attempted hard delete of a referenced row raises
`IntegrityError`, the repository translates it to `DatabaseError`, and the
data is untouched. These rules have automated tests in
`tests/test_database.py`, `tests/test_assignment_repository.py` and
`tests/test_assignment_service.py`.
