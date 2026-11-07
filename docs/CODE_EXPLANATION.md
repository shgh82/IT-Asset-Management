# Code Explanation (Module by Module)

This documentation explains every implemented Python module in plain
English: what it is responsible for, which classes and functions it
provides, what they take in and give back, what they depend on, and why
the code is split this way. A student should be able to use this file to
explain the whole code base during a presentation.

## Reading order suggestion

1. `app/core` (foundation)
2. `app/models` (data descriptions)
3. `app/repositories` (database work)
4. `app/validators` (input rules)
5. `app/services` (business rules)
6. `app/main.py` (how everything connects)
7. `tests/` (proof)

---

## app/core/config.py

**Responsibility:** decide *where* the database file is and *which* date
format the application uses — in exactly one module.

**Important contents**

| Name | Kind | Input → Output | Purpose |
|---|---|---|---|
| `DATE_FORMAT` | constant | — | `"%Y-%m-%d"`; imported by the validator, so all modules use one date format. |
| `AppConfig` | frozen dataclass | — | Currently holds one field: `database_path`. |
| `default_config()` | function | nothing → `AppConfig` | Computes the project root from this file's location (`parents[2]`), returns `data/it_asset_management.db` inside it. |
| `load_config()` | function | nothing → `AppConfig` | Returns the default, or uses the environment variable `IT_ASSET_MANAGEMENT_DB` when set (manual override without touching code). |

**Depends on:** only the standard library (`dataclasses`, `pathlib`, `os`).
**Why separate:** every other module needs the same answers; and tests must
be able to pass their own (temporary) database paths instead.

---

## app/core/database.py

**Responsibility:** the SQL schema (all five tables) and safe connections.
Everything SQL-structural lives here once — no other module creates
tables or invents connections.

**Important contents**

| Name | Kind | Input → Output | Purpose |
|---|---|---|---|
| `_check_clause(column_name, allowed_values)` | helper | list of values → SQL fragment string | Builds `CHECK (col IN ('A','B',...))` from the domain enums (values come from our own enums, never from user input, so formatting is safe). |
| `SCHEMA_SQL` | constant string | — | The complete `CREATE TABLE/INDEX` script, documented inline; `IF NOT EXISTS` makes it repeatable. |
| `create_connection(database_path)` | function | Path → `sqlite3.Connection` | Opens a connection with `sqlite3.Row` rows (readable by name) and `PRAGMA foreign_keys = ON` (SQLite's foreign keys are off by default *per connection*!). |
| `init_database(database_path)` | function | Path → nothing | Runs `SCHEMA_SQL` on a temporary connection and closes it. Called by the demo and by every test; safe to call repeatedly. |

**Depends on:** `sqlite3`, `app.models.equipment`, `app.models.maintenance`
(reads the fixed values for the CHECK constraints), `pathlib`.
**Why separate:** "how the database looks" and "how it is opened safely"
are infrastructure; they must exist before the smallest repository.

---

## app/core/exceptions.py

**Responsibility:** the small, shared exception family used by all layers.

| Name | Kind | Raised by | Message style |
|---|---|---|---|
| `AppError` | base class | — | Base for every *expected* error (the future UI can catch all of them with one `except`). |
| `ValidationError` | exception | validators, service | One sentence telling the user what to fix. |
| `NotFoundError` | exception | service, repository | Says which ID was not found. |
| `DatabaseError` | exception | repository | Translates `sqlite3.IntegrityError` (constraint violation) into plain language; the original error is preserved with `raise ... from error`. |

**Why separate:** layers should speak one "error language"; the UI becomes
simple (`except ValidationError`).

---

## app/models/equipment.py

**Responsibility:** describe an equipment item + own the fixed status and
category values. Pure description: no database access, no validation.

**Important contents**

| Name | Kind | Purpose |
|---|---|---|
| `EquipmentStatus` | Enum | 4 lifecycle values: `IN_STOCK`, `ASSIGNED`, `IN_REPAIR`, `RETIRED`. |
| `EquipmentCategory` | Enum | 7 category values (LAPTOP ... OTHER). Both the schema and the validator import them → single source of truth. |
| `DEFAULT_EQUIPMENT_STATUS` | constant | `IN_STOCK`; used by the schema default and the validator. |
| `Equipment` | dataclass | All 14 fields. The first five fields (asset_code, name, category, purchase_date, status) have no default → creating the object fails fast when mandatory data is missing. `id`, `created_at`, `updated_at` default to `None` until the database fills them. |

**Depends on:** `dataclasses`, `enum`, `typing` — nothing project-internal.
**Why separate:** if the model carried database knowledge, testing rules
and rendering would get tangled; and several layers read the enums.

## app/models/employee.py / app/models/department.py

Same idea, smaller tables: `Employee(employee_code, full_name,
department_id, phone, id)` and `Department(name, id)`. `id` defaults to
`None` because the database assigns it. **Depends on:** standard library
only. **Why separate models:** departments and employees have their own
tables and repositories; one file per entity keeps imports obvious.

## app/models/maintenance.py

**Responsibility:** the fixed `MaintenanceStatus` (OPEN, IN_PROGRESS,
COMPLETED, CANCELLED) and `MaintenancePriority` (LOW, MEDIUM, HIGH) enums +
their default-value constants. Milestone 01 has the *table* but no
maintenance workflow yet; the schema needs the fixed values now, and the
next milestone replaces this module with the full model. A documented
deviation from the suggested structure (see ARCHITECTURE.md § 6).

## app/models/__init__.py

Re-exports the models and enums for convenience (`from app.models import
Equipment`). Cosmetic only; the package files themselves are where the
definitions live. **Why it exists:** nicer import statements without
hiding where things are defined.

---

## app/repositories/equipment_repository.py

**Responsibility:** the ONLY module that knows how equipment rows are
stored: SQL statements, parameters, row ↔ model conversion.

**Important contents**

| Name | Kind | Input → Output | Purpose |
|---|---|---|---|
| SQL constants (`_SQL_INSERT_EQUIPMENT`, `_SELECT`, `_SQL_SELECT_BY_ID`, `_SQL_UPDATE_EQUIPMENT`, ...) | strings | — | All statements in one place, all parameterized with `?`. |
| `_row_to_equipment(row)` | helper | `sqlite3.Row` → `Equipment` | Column-name based conversion; keeps SQL out of the model. |
| `EquipmentRepository` | class | connection in constructor | All methods run on this one connection. |

**Methods:** `add(equipment) → Equipment` (inserts, commits, then re-reads
the row so the returned object contains the database-generated id and
timestamps), `get(id) → Equipment | None`, `get_by_asset_code(code) →
Equipment | None`, `list_all() → list[Equipment]` (sorted by asset code),
`update(equipment) → Equipment` (writes all business columns, sets
`updated_at = datetime('now')` in the SQL, raises `NotFoundError` when the
ID is unknown), `search_by_text(term) → list[Equipment]` (case-insensitive
partial match, see ALGORITHMS.md), `filter_by(category, status) →
list[Equipment]` (WHERE clause is assembled from fixed fragments, values
bound as parameters).

**Error handling:** write operations catch `sqlite3.IntegrityError`,
`rollback()` the failed statement and re-raise as `DatabaseError` with a
readable message. Nothing is committed unless the statement succeeded.

**Depends on:** `sqlite3`, `app.core.exceptions`, `app.models.equipment`.
**Why separate:** SQL in one layer; services and future UI never see it.

## app/repositories/department_repository.py

`add`/`get`/`get_by_name`/`list_all`/`delete` for departments. `delete`
raises `NotFoundError` for unknown IDs and `DatabaseError` when employees
still reference the department (`ON DELETE RESTRICT` blocks the DELETE).
**Why a delete method exists here but not for equipment:** departments are
referenced with RESTRICT directly, and the milestone explicitly discusses
the "delete a department" event; equipment deletion is *forbidden* even at
service level (soft-delete only).

## app/repositories/employee_repository.py

`add`/`get`/`get_by_code`/`list_all`. Deliberately **no delete method**:
employee rows keep assignment history meaningful. Same error translation
as the other repositories.

---

## app/validators/equipment_validator.py

**Responsibility:** THE single source of truth for "is this equipment data
acceptable?" plus input normalization. Pure functions, no database.

**Important contents**

| Name | Kind | Input → Output | Purpose |
|---|---|---|---|
| `REQUIRED_FIELDS`, `OPTIONAL_FIELDS`, `EQUIPMENT_FIELDS` | constants | — | The allowed fields, defined once; the unknown-field check rejects typos like `colour`. |
| `validate_equipment_data(data)` | function | dict → normalized dict | See ALGORITHMS.md § 8 for the step list. Raises `ValidationError` with a user-readable message. |
| `validate_equipment_filters(category, status)` | function | 2 values → dict | Validates filter criteria (both empty → error). |
| `_require_text`, `_optional_text` | helpers | — | Trim whitespace; blank required field → error; blank optional field → `None`. |
| `_require_choice`, `_check_choice_value` | helpers | — | Enum lookup (`EquipmentStatus(value)`); any unknown value → error listing the valid ones. |
| `_require_date`, `_optional_date`, `_validated_date_text` | helpers | — | `datetime.strptime(text, DATE_FORMAT)`; catches wrong format *and* impossible dates (2024-13-40). |
| `_optional_price` | helper | — | Accepts `int`/`float`/numeric strings (bools rejected explicitly), converts to `float`, rejects negatives and non-numbers. |

Normalization details worth remembering: strings are `.strip()`ed;
empty optionals become `None`; a missing `status` becomes
`DEFAULT_EQUIPMENT_STATUS`; the cross-field rule "warranty may not end
before purchase" lives here.

**Depends on:** `app.core.config.DATE_FORMAT`, `app.core.exceptions`,
`app.models.equipment`.
**Why separate:** validation is pure logic — instantly testable, and
identical for creation and update because services always validate the
*complete merged record*.

---

## app/services/equipment_service.py

**Responsibility:** the business workflows of the Asset Management module.
It is the layer the future UI will call.

**Important contents**

| Method | Input → Output | Business rules applied |
|---|---|---|
| `create_equipment(data: dict)` | dict → `Equipment` | validate → asset code unused (else `ValidationError`) → repository.add |
| `get_equipment(id)` | int → `Equipment` | missing ID → `NotFoundError` |
| `list_equipment()` | nothing → list | plain listing |
| `search_equipment(term)` | text → list | blank term → `ValidationError` (use `list_equipment` for "everything") |
| `filter_equipment(category, status)` | values → list | validated via `validate_equipment_filters` (at least one filter required) |
| `update_equipment(id, changes: dict)` | id + partial dict → `Equipment` | load existing (or `NotFoundError`) → merge fields → validate merged record → asset code free for *this* item → `dataclasses.replace` → repository.update |
| `deactivate_equipment(id)` | id → `Equipment` | missing ID → `NotFoundError`; already `RETIRED` → `ValidationError`; else sets status `RETIRED` (soft delete) |

Key design idea (documented in ALGORITHMS.md): **update validates the
complete merged record**, exactly like creation. That keeps the rules in
one function and makes cross-field rules work in updates too.
`_get_existing_equipment` and `_raise_if_asset_code_taken` are private
helpers that keep every public method short.

**Depends on:** `app.core.exceptions`, `app.models.equipment`,
`app.repositories.equipment_repository`,
`app.validators.equipment_validator`.
**Why separate (and why no SQL):** business rules may need to look at the
database (uniqueness check) and combine multiple calls — but they must
never hand-write SQL.

---

## app/main.py

**Responsibility:** demonstration script ("what the UI layer will look
like"): reads `load_config()`, ensures the data directory exists, calls
`init_database`, opens **one** connection, wires the three repositories and
the service, runs a sample workflow, closes the connection in `finally`.

Demonstrated steps: create department+employee if missing → create three
equipment items if missing → list all → search "printer" → filter
MONITOR → move LT-0001 to Room 205 → deactivate (RETIRED) the printer.
Every step is skipped with a notice when already done, so the script is
safe to run any number of times.

**Depends on:** all layers (it is the composition root).
**Why separate:** running the app is not business logic; keeping it in
`main.py` shows exactly which modules the GUI milestone will reuse.

---

## tests/

| File | What it proves |
|---|---|
| `test_database.py` | Schema creation (5 tables), idempotent initialization, per-connection foreign keys, UNIQUE/CHECK/NOT NULL rules, FK rules and RESTRICT on all relations, the partial unique index, rollback of failed transactions. |
| `test_equipment_repository.py` | add/get/get_by_asset_code/list ordering, update incl. unknown-ID and duplicate code errors, search behavior, filters. |
| `test_equipment_service.py` | Every service method on happy paths and error paths; normalization; merge-validation; soft delete stays listed. |
| `test_equipment_validator.py` | Pure validator rules: trimming, defaults, unknown fields, enum values, date format/impossible dates, warranty-before-purchase, price handling, filters. |

Every test creates its own database inside a `TemporaryDirectory` and
closes the connection in `tearDown` — the real `data/` database is never
touched by tests.

---

## Cross-cutting patterns worth being able to explain

1. **Two safety nets.** Validators explain errors to users; database
   constraints are the second line of defense (e.g. a duplicate asset code
   that never read a validator still cannot be stored).
2. **Re-read after write.** `add`/`update` return the row *as stored* (with
   generated id / timestamps) instead of guessing values.
3. **Rollback discipline.** Failed statements are rolled back before a
   project exception is raised, so the shared connection is never left in
   a broken transaction state.
4. **Parameters everywhere.** No user value is ever formatted into SQL.
