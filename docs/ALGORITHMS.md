# Algorithms and Logic

This document explains the logic of every implemented operation: purpose,
input, step-by-step execution, output, and the validation/error
conditions. Simple pseudocode is used where it helps.

Implemented topics (nothing speculative):

1. Application start and database initialization
2. Connection creation
3. Equipment creation
4. Equipment update
5. Equipment deactivation (soft delete)
6. Equipment search
7. Equipment filtering
8. The equipment validation algorithm
9. History protection (why records are never hard-deleted)

---

## 1. Application start and database initialization

**Purpose:** guarantee that the database file exists with the correct
schema before anything runs, without destroying existing data.
**Input:** database path from `load_config()`.
**Output:** initialized database file.
**Implemented in:** `app/main.py::run_demo`, `app/core/database.py::init_database`.

```text
procedure run_demo
    config ← load_config()
    ensure parent folder of config.database_path exists
    init_database(config.database_path)
    connection ← create_connection(config.database_path)
    build repositories and service on that connection
    run demo workflow
    finally: close connection
end
```

```text
procedure init_database(path)
    connection ← create_connection(path)
    try:
        connection.executescript(SCHEMA_SQL)   # all CREATE ... IF NOT EXISTS
        connection.commit()
    finally:
        connection.close()
end
```

**Important conditions**

- `IF NOT EXISTS` means: first run creates everything, later runs change
  nothing (idempotence was tested explicitly).
- `executescript` + `commit` put the whole schema creation into one
  transaction.
- The parent folder must exist first, because SQLite cannot create a file
  inside a missing folder.

## 2. Connection creation

**Purpose:** every connection must behave identically and safely.
**Implemented in:** `app/core/database.py::create_connection`.

```text
function create_connection(path)
    connection ← sqlite3.connect(path)
    connection.row_factory ← sqlite3.Row            # rows readable by name
    connection.execute("PRAGMA foreign_keys = ON")  # FK OFF by default!
    return connection
end
```

**Why this matters:** `PRAGMA foreign_keys` is a connection setting in
SQLite. A raw `sqlite3.connect(...)` would return a connection that
silently *ignores* foreign keys — verified during development (an external
raw connection reports `0` while application connections report `1`).

## 3. Equipment creation

**Purpose:** register a new item with checked, normalized data.
**Input:** `data` dict with equipment field values (may omit optional
fields and `status`).
**Output:** stored `Equipment` (with id + timestamps) or an exception.
**Implemented in:** `app.services.EquipmentService.create_equipment`,
`app.validators.equipment_validator.validate_equipment_data`,
`app.repositories.EquipmentRepository.add`.

```text
function create_equipment(data)
    copy ← shallow copy of data                  # never mutate caller data
    normalized ← validate_equipment_data(copy)   # see § 8
    existing ← repository.get_by_asset_code(normalized.asset_code)
    if existing ≠ null:
        raise ValidationError("Asset code '...' already exists.")
    return repository.add(Equipment(**normalized))
end
```

```text
procedure repository.add(equipment)             # one transaction
    try:
        cursor ← INSERT INTO equipment (...) VALUES (?, ..., ?)
    except IntegrityError:
        rollback()
        raise DatabaseError("... Rule broken: <sqlite message>")
    commit()
    return get(cursor.lastrowid)               # re-read: real id, timestamps
end
```

**Validation / error conditions**

- any rule of § 8 broken → `ValidationError` (nothing is stored)
- duplicate asset code → `ValidationError` *before* the insert; the
  database UNIQUE constraint is the second safety net cap
- constraint violation at insert time → `DatabaseError`, rolled back

## 4. Equipment update

**Purpose:** change selected fields of an existing item while ALL business
rules keep applying to the final result.
**Input:** `equipment_id`, `changes` dict (partial fields allowed).
**Output:** updated, stored `Equipment`; or `NotFoundError` /
`ValidationError`.
**Implemented in:** `app.services.EquipmentService.update_equipment`.

The clever part is the **merge-then-validate** step: existing values and
changes are combined into one complete record, and that *result* is
validated exactly like a creation would be. One rule set covers both
operations, and cross-field rules (warranty vs. purchase date) work even
when only one of the two fields is being changed.

```text
function update_equipment(id, changes)
    existing ← repository.get(id)
    if existing = null: raise NotFoundError(id)

    current ← asdict(existing)
    remove id, created_at, updated_at from current   # not user-editable
    for (field, value) in changes:
        current[field] = value                       # unknown field ≠ mistake here yet...

    normalized ← validate_equipment_data(current)    # ...rejected here (§ 8)

    other ← repository.get_by_asset_code(normalized.asset_code)
    if other ≠ null and other.id ≠ existing.id:
        raise ValidationError("Asset code '...' already exists.")

    updated ← dataclasses.replace(existing, **normalized)
    return repository.update(updated)
end
```

```text
procedure repository.update(equipment)
    try:
        cursor ← UPDATE equipment SET ..., updated_at = datetime('now')
                 WHERE id = ?
    except IntegrityError:
        rollback(); raise DatabaseError(...)
    if cursor.rowcount = 0:                  # id vanished meanwhile
        rollback(); raise NotFoundError(id)
    commit()
    return get(equipment.id)
end
```

**Validation / error conditions**

- unknown id → `NotFoundError`
- unknown field name in `changes` → `ValidationError` (the validator's
  unknown-field check catches typos in merged records too)
- merged record invalid (e.g. existing warranty plus new purchase date) →
  `ValidationError`, and the repository was never called → nothing changed
- new asset code already owned by another row → `ValidationError`; the
  UNIQUE constraint blocks the sneaking case in `repository.update` with
  `DatabaseError`

## 5. Equipment deactivation (soft delete)

**Purpose:** remove an item from the active inventory WITHOUT destroying
record or history.
**Input:** `equipment_id`.
**Output:** `Equipment` with `status = 'RETIRED'`.
**Implemented in:** `app.services.EquipmentService.deactivate_equipment`.

```text
function deactivate_equipment(id)
    existing ← repository.get(id)
    if existing = null: raise NotFoundError(id)
    if existing.status = "RETIRED": raise ValidationError("already retired")
    updated ← replace(existing, status = "RETIRED")
    return repository.update(updated)
end
```

**Why deactivation instead of DELETE:**

- assignment and maintenance history keeps pointing at a real row;
- the foreign keys (`ON DELETE RESTRICT`) would block a hard delete as
  soon as any history row exists (tested);
- a "RETIRED" state keeps the asset inventory audit-ready; future
  milestones must refuse to *assign* RETIRED devices.

## 6. Equipment search

**Purpose:** find items by free text without knowing which field holds it.
**Input:** non-empty search term.
**Output:** matching items sorted by asset code.
**Implemented in:** `app.services.EquipmentService.search_equipment`,
`app.repositories.EquipmentRepository.search_by_text`.

```text
function search_equipment(term)
    text ← term.trim()
    if text = "": raise ValidationError            # blank search = user error
    return repository.search_by_text(text)
end

function repository.search_by_text(term)
    pattern ← "%" + term + "%"                     # partial match
    SELECT ... FROM equipment
    WHERE asset_code LIKE ? OR name LIKE ? OR category LIKE ?
       OR brand LIKE ? OR model LIKE ? OR serial_number LIKE ?
    parameters ← (pattern, pattern, ..., pattern)
    ORDER BY asset_code
end
```

**Properties / conditions**

- the term is bound as a parameter (SQL injection impossible via term);
- SQLite `LIKE` is case-insensitive for plain text → searching "thinkpad"
  finds "ThinkPad T14";
- no match → empty list (not an error);
- `%`/`_` inside the term act as SQL wildcards (documented limitation);
- category is searched as text, so "printer" finds category `PRINTER`.

## 7. Equipment filtering

**Purpose:** list a precise subset by exact category and/or status.
**Input:** `category` and/or `status` (raw strings); at least one required.
**Output:** matching items sorted by asset code.
**Implemented in:** `app.services.EquipmentService.filter_equipment`,
`app.validators.equipment_validator.validate_equipment_filters`,
`app.repositories.EquipmentRepository.filter_by`.

```text
function filter_equipment(category, status)
    validated ← validate_equipment_filters(category, status)
        # both empty            → ValidationError
        # unknown category/status → ValidationError (same enums as data)
    return repository.filter_by(**validated)
end

function repository.filter_by(category, status)
    conditions ← [], parameters ← []
    if category ≠ null: add "category = ?" to conditions; parameters += category
    if status   ≠ null: add "status = ?"   to conditions; parameters += status
    sql ← SELECT ... + (" WHERE " + join(conditions, " AND "))  + " ORDER BY asset_code"
    return rows converted to Equipment
end
```

**Reasoning:** only fixed SQL fragments are combined with AND; the values
travel as parameters. Filtering by a valid value with no rows (e.g.
`status="RETIRED"` on an empty database) correctly returns an empty list.
The repository itself is permissive when both filters are `None` (returns
everything) — the service layer forbids that case, keeping "list all"
(`list_equipment`) a distinct, explicit operation.

## 8. The equipment validation algorithm

**Purpose:** one source of truth whether equipment data is acceptable; it
also normalizes the data.
**Input:** complete record dict (after merge for updates).
**Output:** normalized dict (trimmed strings, `None` for empty optionals,
`float` price, default status) — or `ValidationError`.
**Implemented in:** `app.validators.equipment_validator.validate_equipment_data`.

```text
function validate_equipment_data(data)
    if data is not dict: raise ValidationError

    # step 1 — known fields only
    unknown ← data.keys − EQUIPMENT_FIELDS
    if unknown ≠ ∅: raise ValidationError("Unknown field(s): ...")

    # step 2 — required text fields
    asset_code ← trim(data.asset_code);   if empty → error
    name       ← trim(data.name);         if empty → error

    # step 3 — optional text fields (empty → None)
    brand, model, serial_number, location ← trim-or-None

    # step 4 — fixed value sets
    category ← EquipmentCategory(data.category)?     # unknown → error
    status   ← data.status or DEFAULT_STATUS
    status   ← EquipmentStatus(status)?              # unknown → error

    # step 5 — dates
    purchase_date  ← data.purchase_date;  strptime(YYYY-MM-DD) or error
    warranty_expiry ← data.warranty_expiry or None; strptime or error
    if warranty_expiry < purchase_date: error        # cross-field rule

    # step 6 — price
    purchase_price ← to float?                       # rejects "cheap", NaN handled by < 0 rule
    if purchase_price < 0: error

    return normalized dict with all 11 fields
end
```

**Details a student should be able to name**

- Date parsing uses the central `DATE_FORMAT` constant; `2024-13-40`
  fails parsing (impossible month/day).
- Prices accept `1200`, `1200.5`, `"940.00"`; strings from the future form
  are explicitly supported; `True` (a hidden integer!) is rejected by an
  explicit bool check.
- Filtering-criteria validation is a smaller function
  (`validate_equipment_filters`) reusing the same enums.

## 9. History protection

**Purpose:** existing records with history must never be silently
destroyed.
**Implemented by:** schema foreign keys + missing deletion APIs.

```text
rule 1: equipment.id is referenced by assignments.equipment_id and
        maintenance_requests.equipment_id with ON DELETE RESTRICT
rule 2: employees are referenced by assignments.employee_id with RESTRICT
rule 3: departments are referenced by employees.department_id with RESTRICT
rule 4: the repositories expose NO delete method for equipment/employees;
        only departments can be deleted (RESTRICT raises DatabaseError
        while employees exist)
rule 5: leaving the inventory happens via status 'RETIRED' (service only)
```

Consequence: any attempted hard delete of a referenced row raises
`IntegrityError` → repository translates it to `DatabaseError` → the data
is untouched. All five rules have automated tests in `tests/test_database.py`.
