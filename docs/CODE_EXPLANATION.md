# Code Explanation (Module by Module)

This documentation explains every implemented Python module in plain
English: what it is responsible for, which classes and functions it
provides, what they take in and give back, what they depend on, and why
the code is split this way. A student should be able to use this file to
explain the whole code base during a presentation.

## Reading order suggestion

1. `app/core` (foundation: config, database, migrations, exceptions)
2. `app/models` (data descriptions)
3. `app/repositories` (database work)
4. `app/validators` (input rules)
5. `app/services` (business rules)
6. `app/main.py` (how everything connects)
7. `tests/` (proof)

---

## app/core/config.py

**Responsibility:** decide *which database* and *which environment* the
application uses — in exactly one module. It also owns the central date
format.

**Important contents**

| Name | Kind | Input → Output | Purpose |
|---|---|---|---|
| `DATE_FORMAT` | constant | — | `"%Y-%m-%d"`; imported by validators, so all modules use one business-date format. |
| `AppConfig` | frozen dataclass | — | Holds `database_url` and `environment`; properties `is_production` and `is_sqlite`; `__repr__` hides the password. |
| `default_database_path()` | function | nothing → `Path` | Returns `<project>/data/it_asset_management.db`. |
| `sqlite_url(path)` | function | `Path` → `str` | Builds `sqlite:///...` with a POSIX path. |
| `_load_dotenv_file(path)` | helper | `Path` → nothing | Loads simple `KEY=value` lines from `.env`; existing environment variables win via `os.environ.setdefault`. |
| `load_config()` | function | nothing → `AppConfig` | Reads `APP_ENV` and `DATABASE_URL`; falls back to the legacy SQLite path variable and then the default file. Rejects unknown environments and production+SQLite. |

**Resolution order for the database:** `DATABASE_URL` → legacy
`IT_ASSET_MANAGEMENT_DB` (SQLite path) → default SQLite file.

**Why separate:** every layer needs the same answers; tests can construct
their own `Database` without touching global configuration. The production
guard is enforced at startup, not left to documentation.

**Depends on:** standard library + SQLAlchemy's URL parser
(`make_url`) + `ConfigurationError`.

---

## app/core/exceptions.py

**Responsibility:** the shared exception family used by all layers.

| Name | Raised by | Meaning |
|---|---|---|
| `AppError` | — | Base class for expected application errors. |
| `ConfigurationError` | `config.py`, `Database.__init__` | Unsafe/invalid configuration (e.g. production + SQLite, invalid URL). |
| `ValidationError` | validators, services | Input breaks a business rule. |
| `NotFoundError` | services, repositories | A requested record does not exist. |
| `DatabaseError` | repositories | A database constraint rejected a write (UNIQUE, CHECK, FK, partial index). |

**Why separate:** the future UI can catch one base class for friendly
messages and let real bugs crash loudly.

---

## app/core/database.py

**Responsibility:** the SQLAlchemy table definitions, the engine, safe
connections/transactions, and database-specific session setup. Everything
SQL-structural lives here once.

**Important contents**

| Name | Kind | Purpose |
|---|---|---|
| `metadata` | `MetaData` | Shared registry; all tables attach to it. |
| `_fixed_values(enum_class)` | helper | Turns an enum into a quoted list for CHECK constraints (values come from our own enums, never user input). |
| `equipment`, `departments`, `employees`, `assignments`, `maintenance_requests` | `Table` objects | The five tables, with columns, keys, CHECK constraints and indexes. |
| `uq_active_assignment_per_equipment` | partial unique `Index` | At most one open assignment per equipment item (`WHERE returned_at IS NULL`). |
| `_enable_sqlite_foreign_keys(...)` | event hook | Runs `PRAGMA foreign_keys = ON` on every SQLite connection. |
| `_set_postgres_utc(...)` | event hook | Runs `SET TIME ZONE 'UTC'` on every PostgreSQL connection. |
| `Database` | class | Owns the engine; `initialize()`, `connect()`, `transaction()`, `dispose()`, `dialect_name`, `engine`. |

**`Database.initialize()`** runs `metadata.create_all(engine)` (idempotent)
and then `migrate_schema(engine)`, returning the list of columns added by
the legacy migration. Fresh databases need no columns, so the list is
empty.

**`Database.connect()`** opens a short read connection and closes it.
**`Database.transaction()`** wraps `engine.begin()`: commit on success,
rollback on exception.

**Why SQLAlchemy Core, not the ORM:** the project already has dataclasses
and repositories; Core gives portable SQL, foreign keys, transactions and
row locks without replacing that structure.

**Depends on:** SQLAlchemy, `app.models.*` enums, `ConfigurationError`.

---

## app/core/migrations.py

**Responsibility:** upgrade a Phase 01 database without losing history.

**Important contents**

| Name | Kind | Purpose |
|---|---|---|
| `ASSIGNMENT_MIGRATION_COLUMNS` | dict | Four new assignment columns and their portable SQL definitions. |
| `ASSIGNMENT_MIGRATION_INDEXES` | tuple | `CREATE INDEX IF NOT EXISTS` statements for employee history and overdue lookup. |
| `migrate_schema(engine)` | function | Inspects `assignments`, adds only missing columns, creates the indexes, returns applied column names. |

The migration is **additive** (no deletes, no dropped columns), **idempotent**
(second run does nothing) and **portable** (same DDL on SQLite/PostgreSQL).
It intentionally uses one `engine.begin()` connection so inspection and
alteration happen together and the connection closes before tests delete
temporary files on Windows.

**Why no Alembic:** Phase 01 had no migration framework; this phase adds
only four columns and two indexes. A small, auditable function is enough
for the course project. Rollback steps are in
[DATABASE_DESIGN.md](DATABASE_DESIGN.md#12-migration-from-phase-01).

---

## app/models/equipment.py

**Responsibility:** describe an equipment item and own the fixed status and
category values. No database access, no validation.

| Name | Kind | Purpose |
|---|---|---|
| `EquipmentStatus` | Enum | `IN_STOCK`, `ASSIGNED`, `IN_REPAIR`, `RETIRED`. |
| `EquipmentCategory` | Enum | 7 category values (`LAPTOP` … `OTHER`). |
| `DEFAULT_EQUIPMENT_STATUS` | constant | `IN_STOCK`; used by schema default and validator. |
| `Equipment` | dataclass | 14 fields; mandatory ones have no default, `id`/timestamps default to `None`. |

## app/models/assignment.py

**Responsibility:** describe one assignment and calculate its status.

| Name | Kind | Purpose |
|---|---|---|
| `AssignmentStatus` | Enum | `ACTIVE`, `OVERDUE`, `RETURNED` — **derived**, never stored. |
| `EquipmentCondition` | Enum | `NEW`, `GOOD`, `FAIR`, `POOR`, `DAMAGED`. |
| `DEFAULT_DELIVERY_CONDITION` | constant | `GOOD`; only for migrating legacy rows. |
| `Assignment` | dataclass | Equipment/employee IDs, assigned/returned timestamps, expected date, delivery/return conditions, notes, ID. |
| `Assignment.get_status(today=None)` | method | Returned if `returned_at` set; overdue if open and expected date is before the reference day; otherwise active. |
| `Assignment.is_overdue(today=None)` | method | Convenience wrapper around `get_status`. |
| `AssignmentDetails` | dataclass | An assignment plus `asset_code`, `equipment_name`, `employee_code`, `employee_name`; `status` property calls `get_status()`. |

**Why status is calculated:** storing a status creates a second source of
truth that can contradict the dates. The calculation makes `OVERDUE`
automatic and `RETURNED` impossible to fake.

## app/models/employee.py / department.py / maintenance.py

Small dataclasses and fixed enums for the remaining tables. Employee and
department have no timestamps in this schema. Maintenance stays schema-only
until its own phase; its enums are needed now by the CHECK constraints.

## app/models/__init__.py

Re-exports the models/enums for convenient imports. Cosmetic only; the
definitions live in their own modules.

---

## app/repositories/base.py

**Responsibility:** one place that decides who owns a transaction.

| Name | Kind | Purpose |
|---|---|---|
| `BaseRepository` | class | Stores the `Database`; provides `_read_connection(connection=None)` and `_write_connection(connection=None)`. |
| `parse_datetime(value)` | function | Converts validated text/datetime to a `datetime` for SQLAlchemy `DateTime` columns. |
| `format_datetime(value)` | function | Converts a database datetime back to `YYYY-MM-DD HH:MM:SS` text for the models. |

**Connection rule:** without a connection, a read opens its own short
connection and a write opens its own committing transaction. With a
connection, the caller owns commit/rollback/close. This is what allows the
assignment service to group writes safely.

---

## app/repositories/equipment_repository.py

**Responsibility:** the only module that knows how equipment rows are
stored. It uses SQLAlchemy expressions, never string-concatenated SQL.

**Methods:** `add(equipment)`, `get(id, connection=None, for_update=False)`,
`get_by_asset_code(code)`, `list_all()`, `update(equipment)`,
`search_by_text(term)`, `filter_by(category, status)`.

- `add` inserts, then re-reads the row so the returned object contains the
  database-generated ID and timestamps.
- `update` writes all business columns and sets `updated_at = func.now()`;
  zero affected rows raises `NotFoundError`.
- `search_by_text` builds an `OR` of `ilike('%term%')` over asset code,
  name, category, brand, model and serial number. `ilike` works
  case-insensitively on SQLite and PostgreSQL.
- Every write catches SQLAlchemy `IntegrityError` and raises
  `DatabaseError` with a readable message.

## app/repositories/employee_repository.py

`add`, `get`, `get_by_code`, `list_all`. Deliberately **no delete method**:
assignment history must keep making sense (foreign keys also restrict
deletion). Writes translate integrity errors.

## app/repositories/department_repository.py

`add`, `get`, `get_by_name`, `list_all`, `delete`. Deleting a department
that still has employees raises `DatabaseError` through the RESTRICT
foreign key.

## app/repositories/assignment_repository.py

**Responsibility:** store and retrieve assignment rows, including joined
history views. Business rules stay in the service.

| Method | Purpose |
|---|---|
| `add(assignment, connection=None)` | Insert; returns the stored row. The partial unique index violation becomes `DatabaseError`. |
| `get(id, connection=None, for_update=False)` | Fetch one assignment; optional row lock. |
| `get_active_for_equipment(equipment_id, ..., for_update=False)` | Fetch the open assignment, if any. |
| `update_return(assignment, connection=None)` | Write only `returned_at`, `condition_at_return`, `return_notes`; preserve original facts; unknown ID → `NotFoundError`. |
| `list_all_details()` | All assignments with names, newest first. |
| `list_by_equipment(id)` | Equipment history with names, newest first. |
| `list_by_employee(id)` | Employee history with names, newest first. |
| `list_active()` | Every open assignment. |
| `list_active_for_employee(id)` | Equipment currently held by one employee. |
| `list_overdue(today)` | Open rows whose expected date is before `today`. |

**Helpers:** `_details_select()` builds one reusable JOIN over assignments,
equipment and employees. `_row_to_assignment`, `_row_to_details` and
`_assignment_values` keep conversion in one place.

---

## app/validators/equipment_validator.py

**Responsibility:** the single source of truth for "is this equipment data
acceptable?" plus normalization. Pure functions, no database.

Key functions: `validate_equipment_data(data)` (complete record),
`validate_equipment_filters(category, status)`, and private helpers for
required/optional text, enum choices, dates and prices.

Normalization: strings are trimmed; empty optionals become `None`; a
missing status becomes `IN_STOCK`; dates are parsed with the central
`DATE_FORMAT`; warranty-before-purchase is rejected; prices accept numeric
strings but reject bools and negatives; unknown fields are rejected.

## app/validators/assignment_validator.py

**Responsibility:** check and normalize assignment/return input. No
database.

| Function | Input → Output | Rules |
|---|---|---|
| `validate_new_assignment(data)` | dict → normalized dict | Required positive integer IDs; required condition; optional `assigned_at` defaults to current UTC; optional expected date; expected date cannot be before assignment date; notes trimmed; unknown fields and a caller-supplied `status` are rejected. |
| `validate_return_data(assignment, data)` | assignment + dict → normalized dict | Required return condition; optional `returned_at` defaults to now; return cannot be before `assigned_at`; unknown fields/status rejected. |
| `validate_assignment_id(value)` | value → positive int | Used by service read methods. |
| `validate_report_date(value)` | value → ISO date string | Accepts `None` (today), `date`, `datetime` or `YYYY-MM-DD`; rejects other formats. |

**Why `status` is rejected:** status is derived from dates, so accepting
it as input would let a caller create contradictory data.

**Datetime normalization:** timezone-aware input is converted to UTC and
stored as naive text (`YYYY-MM-DD HH:MM:SS`); date-only input becomes
midnight. This matches the database's UTC convention.

---

## app/services/equipment_service.py

**Responsibility:** business workflows for the Asset Management module.

| Method | Business rules |
|---|---|
| `create_equipment(data)` | Validate; reject a new item created directly as `ASSIGNED`; asset code must be unused; insert. |
| `get_equipment(id)` | Missing ID → `NotFoundError`. |
| `list_equipment()` | Plain list. |
| `search_equipment(term)` | Blank term → `ValidationError` (use `list_equipment` for everything). |
| `filter_equipment(category, status)` | At least one filter; values validated. |
| `update_equipment(id, changes)` | Load; reject manual transitions into/out of `ASSIGNED`; merge changes into existing record; validate the complete result; asset code must be free for this item; update. |
| `deactivate_equipment(id)` | Missing → `NotFoundError`; already retired → `ValidationError`; currently assigned → `ValidationError` (return it first); otherwise status `RETIRED`. |

The Phase 02 guards keep the equipment status consistent with assignment
history: `ASSIGNED` may only be set by `AssignmentService`, and may only
be cleared by returning the item.

---

## app/services/assignment_service.py

**Responsibility:** all assignment workflows and transaction boundaries.

| Method | Business rules |
|---|---|
| `assign_equipment(data)` | Validate input; inside one transaction: employee exists, equipment exists and is locked, equipment is `IN_STOCK`, no open assignment exists; insert assignment; set equipment `ASSIGNED`; commit. Database duplicate violation is translated to a friendly `ValidationError`. |
| `return_equipment(id, data)` | Inside one transaction: assignment exists and is locked; not already returned; validate return data; equipment exists, is locked and is really `ASSIGNED`; update return fields; set equipment `IN_STOCK`; commit. |
| `get_assignment(id)` | Missing → `NotFoundError`. |
| `list_active_assignments()` | All open assignments with names. |
| `get_active_assignment_for_equipment(id)` | Verifies equipment exists; returns open assignment or `None`. |
| `list_all_assignments()` | Full history. |
| `get_equipment_history(id)` | Verifies equipment exists; returns its history. |
| `get_employee_history(id)` | Verifies employee exists; returns their history. |
| `list_employee_active_assignments(id)` | Verifies employee exists; returns currently held items. |
| `list_overdue_assignments(today=None)` | Validates the report date; returns open assignments whose expected date has passed. |

**Private helpers:** `_check_equipment_is_available`,
`_get_existing_equipment`, `_get_existing_employee` keep the public methods
short and the error messages consistent.

**Transaction safety:** every multi-table operation uses
`with self._database.transaction() as connection` and passes the same
connection to every repository call. If the second write fails, the first
is rolled back. `for_update=True` locks the relevant rows on PostgreSQL.

---

## app/main.py

**Responsibility:** demonstration/composition root ("what the UI will look
like"). It loads configuration, constructs `Database`, calls
`initialize()` (which may migrate an old database), wires repositories and
services, runs sample workflows, and calls `dispose()` in `finally`.

Demonstrated steps:

1. create/lookup department and employee;
2. create/lookup three equipment items;
3. list, search and filter equipment;
4. update a location and retire the printer;
5. assign the laptop (if not already assigned);
6. list active assignments;
7. return the demo assignment (only if the demo created it);
8. show equipment history, employee history and overdue assignments.

Every step is safe to repeat. Expected business errors (`AppError`) are
printed; unexpected bugs still crash loudly.

---

## tests/

All tests use an isolated temporary SQLite database. Counts are from the
final local run (`python -m unittest discover -v`):

| File | Tests | What it proves |
|---|---:|---|
| `test_database.py` | 27 | Five tables, idempotent initialization, FK enforcement, UNIQUE/CHECK/NOT NULL, partial unique index, date-order constraint, rollback. |
| `test_equipment_repository.py` | 18 | Equipment CRUD, ordering, duplicate/unknown-ID errors, search, filters. |
| `test_equipment_service.py` | 26 | Service happy/error paths, merge validation, soft delete, Phase 02 status guards. |
| `test_equipment_validator.py` | 20 | Pure equipment validation rules. |
| `test_assignment_validator.py` | 26 | Assignment/return validation, date rules, status calculation. |
| `test_assignment_repository.py` | 19 | Assignment CRUD, history joins, duplicate index, return updates, rollback. |
| `test_assignment_service.py` | 30 | Assign/return workflows, availability, duplicate prevention, history, overdue, cross-service guards, rollback. |
| `test_migrations.py` | 4 | Phase 01 database upgrade, data preservation, idempotence, indexes. |
| `test_config.py` | 9 | Environment resolution, production guard, password masking, SQLite URL. |
| `test_postgres_integration.py` | 2 | Real PostgreSQL assignment + two-thread concurrency (skipped unless `TEST_POSTGRES_URL` is set). |
| **Total** | **181** | 179 executed + 2 skipped locally. |

`tests/support.py` provides `DatabaseTestCase`, which creates a fresh
temporary database per test and helper methods for department, employee
and equipment rows.

---

## Cross-cutting patterns worth being able to explain

1. **Two safety nets.** Validators explain errors to users; database
   constraints are the second line of defense.
2. **Re-read after write.** `add`/`update` return the row *as stored*
   (generated IDs/timestamps) instead of guessing values.
3. **Transaction ownership.** Repositories never commit a caller's
   transaction; services own multi-table atomicity.
4. **Derived status.** `ACTIVE`/`OVERDUE`/`RETURNED` come from dates, so
   there is no stored status to contradict.
5. **Parameters everywhere.** SQLAlchemy binds all values; table and
   column names are code constants.
6. **Portable by construction.** The same expressions and constraints work
   on SQLite and PostgreSQL; engine-specific session setup lives in one
   place.
