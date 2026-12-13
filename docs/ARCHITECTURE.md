# Architecture

**Project:** IT Asset & Maintenance Management System
**Milestone:** 02 — Equipment Assignment Management

## 1. Overall architecture

The application keeps the lightweight layered architecture from Phase 01.
Each layer has one responsibility, and dependencies point downwards:

```
+--------------------------------------------------------------+
|  app/main.py                  (demo / composition root)       |
|  (later: user interface)                                      |
+-------------------------------+------------------------------+
                                v
+--------------------------------------------------------------+
|  SERVICES layer            app/services/                      |
|  Business rules, workflows, transaction boundaries            |
|  equipment_service.py · assignment_service.py                 |
+-------------------------------+------------------------------+
                                v
+--------------------------------------------------------------+
|  VALIDATORS layer          app/validators/                    |
|  Pure input checks + normalization (no database)              |
|  equipment_validator.py · assignment_validator.py             |
+-------------------------------+------------------------------+
                                v
+--------------------------------------------------------------+
|  REPOSITORIES layer        app/repositories/                  |
|  All SQLAlchemy statements, row ↔ model conversion            |
|  base.py · equipment · employee · department · assignment     |
+-------------------------------+------------------------------+
                                v
+--------------------------------------------------------------+
|  MODELS layer              app/models/                        |
|  Dataclasses + fixed enums (Equipment, Assignment, ...)       |
+--------------------------------------------------------------+
|  CORE layer                app/core/                          |
|  config.py · database.py · migrations.py · exceptions.py      |
+--------------------------------------------------------------+
```

The user interface is still not part of this phase. `app/main.py` plays
the role of the future UI: it wires the layers and calls the services,
demonstrating the integration point.

## 2. Responsibility of each layer

| Layer | Files | Responsibility | Not allowed to |
|---|---|---|---|
| Core | `app/core/config.py`, `database.py`, `migrations.py`, `exceptions.py` | Decide which database/environment is used, define the schema, open connections and transactions, migrate existing databases, share exceptions | Contain business workflows |
| Models | `app/models/*.py` | Describe what a record *is*: dataclasses + fixed status/condition values; calculate assignment status from dates | Talk to the database, validate user input |
| Repositories | `app/repositories/*.py` | Store/retrieve records; the **only** layer with SQLAlchemy statements; convert rows to models; translate integrity errors | Decide business rules, print anything, decide when a multi-step transaction ends |
| Services | `app/services/*.py` | Enforce business rules, orchestrate repositories and validators, own transaction boundaries for multi-table workflows | Write SQL themselves, validate date formats (validators do that) |
| Validators | `app/validators/*.py` | Check and normalize plain input dictionaries; pure functions | Touch the database |
| Demo / UI | `app/main.py` | Compose the layers, show results | Contain SQL or business rules |

## 3. Data flow: assigning equipment

The future UI (today `app/main.py`) calls
`AssignmentService.assign_equipment(data)` with a dictionary.

1. `validate_new_assignment(data)` checks IDs, condition, date formats and
   date order, and returns normalized values.
2. The service opens **one transaction**:
   `with database.transaction() as connection`.
3. It loads the employee through `EmployeeRepository.get(...)` using that
   connection. A missing employee raises `NotFoundError`.
4. It loads the equipment with `for_update=True`. On PostgreSQL this locks
   the row for the duration of the transaction; SQLite ignores the clause
   but serializes writes.
5. It checks availability: only `IN_STOCK` may be assigned. Retired,
   in-repair and already-assigned items produce a `ValidationError`.
6. It checks for an existing open assignment for the item. The partial
   unique index is the final database-level protection against two
   simultaneous requests.
7. It inserts the `Assignment` row, then updates the equipment status to
   `ASSIGNED` — both on the same connection.
8. The transaction commits when the block ends. If any step raised, the
   whole block rolls back: no assignment without equipment status, and no
   equipment status without an assignment.

The caller receives the stored `Assignment` object.

## 4. Data flow: returning equipment

`AssignmentService.return_equipment(assignment_id, data)`:

1. Validate the numeric assignment ID.
2. Open one transaction and load the assignment **with a row lock**
   (`for_update=True`, effective on PostgreSQL).
3. Missing assignment → `NotFoundError`; already returned →
   `ValidationError`.
4. `validate_return_data(assignment, data)` checks the return condition,
   return date format and the rule "return cannot happen before the
   assignment started".
5. Load the equipment row with a lock and verify it is actually in state
   `ASSIGNED`. A manually corrupted state is reported instead of being
   silently "fixed".
6. Update only the return columns of the assignment (`returned_at`,
   `condition_at_return`, `return_notes`), then set the equipment back to
   `IN_STOCK`, both on the same connection.
7. Commit. The assignment's original facts (employee, delivery condition,
   delivery notes, assigned date) are preserved as history.

## 5. Connection and transaction ownership

`Database` owns a SQLAlchemy engine and offers two context managers:

| Method | Behaviour |
|---|---|
| `database.connect()` | Opens a short read connection and closes it at the end. No commit is needed. |
| `database.transaction()` | Opens a transaction (`engine.begin()`): commits on success, rolls back on any exception. |
| `database.dispose()` | Closes pooled connections (important on Windows tests). |

Repositories inherit from `BaseRepository`, which accepts an optional
`connection` argument:

- **No connection supplied** — the repository opens its own read
  connection or write transaction. This supports simple single-table
  operations and tests.
- **Connection supplied** — the caller (normally an assignment service
  workflow) owns the transaction. The repository neither commits nor
  closes it.

This rule is central to Phase 02: assigning and returning each touch two
tables and must be atomic, so the **service** owns the transaction and
passes one connection to all repository calls.

## 6. Database portability

The persistence layer was migrated from raw `sqlite3` to **SQLAlchemy
Core**:

- the same table definitions create SQLite and PostgreSQL schemas;
- repositories use Core expressions (`select`, `insert`, `update`) with
  bound parameters instead of hand-written SQL strings;
- `ilike` provides case-insensitive search on both engines;
- partial unique indexes (`WHERE returned_at IS NULL`) are supported by
  both engines;
- `with_for_update()` produces `FOR UPDATE` on PostgreSQL and is ignored
  by SQLite.

The ORM was deliberately **not** introduced. The existing dataclasses and
repository structure already worked well; SQLAlchemy Core adds database
portability and real transactions without rewriting the domain model or
hiding SQL behind session objects.

Database selection is environment-driven (`app/core/config.py`):
PostgreSQL in production, SQLite for development and tests. Production
with a SQLite URL is rejected at startup (`ConfigurationError`).

## 7. Why this architecture was selected

- **Separation of concerns.** SQL exists in the repository layer only;
  business rules in the service layer only. A GUI or REST layer can be
  added without touching those rules.
- **Testability.** Validators are pure functions; repositories and
  services are tested against fresh temporary databases.
- **Explainability.** A student can follow one workflow through four small
  modules. Constructor wiring, dataclasses and plain functions keep the
  code on an introductory level.
- **Two safety nets.** Validators produce friendly messages; database
  constraints (NOT NULL, UNIQUE, CHECK, foreign keys, partial unique
  index) protect data even if a caller bypasses the validator.
- **Single source of truth.** The schema's CHECK constraints are generated
  from the same enums the validators use.

## 8. Concurrency protection

Two administrators cannot successfully assign the same item at the same
time, because three mechanisms cooperate:

1. The service locks the equipment row (`SELECT ... FOR UPDATE`) on
   PostgreSQL before checking availability.
2. The service checks for an existing open assignment.
3. The partial unique index
   `uq_active_assignment_per_equipment` makes a second open row
   impossible. The repository translates that `IntegrityError` into a
   `DatabaseError`, and the service presents it as a duplicate-assignment
   `ValidationError`.

SQLite does not implement row-level `FOR UPDATE`, but its write
transactions are serialized, and the same partial unique index still
prevents duplicate open assignments. The PostgreSQL two-thread test is
shipped but skipped locally because no server is available.

## 9. How the future UI will integrate

The UI milestone will add a presentation layer that:

1. builds plain dictionaries from forms/dialogs;
2. calls **only** service methods;
3. renders returned model objects (`Equipment`, `Assignment`,
   `AssignmentDetails`);
4. catches the shared exceptions:
   - `ValidationError` → show a field/rule message;
   - `NotFoundError` → wrong selection/ID;
   - `ConfigurationError` → startup configuration problem;
   - `DatabaseError` → unexpected integrity failure.

The wiring will mirror `run_demo()`: load config, construct `Database`,
call `initialize()`, construct repositories and services, and call
`dispose()` on exit.

## 10. Documented deviations and simplifications

- **SQLAlchemy Core instead of raw `sqlite3`.** Required to support
  PostgreSQL without duplicating SQL and to obtain real transactions and
  row locks. Deviates from Phase 01's standard-library-only constraint.
- **No Alembic.** The project had no migration framework and Phase 02
  adds only four columns plus two indexes. A small additive migration
  (`app/core/migrations.py`) is easier to audit for this project. The
  trade-off and rollback steps are documented in
  [DATABASE_DESIGN.md](DATABASE_DESIGN.md#12-migration-from-phase-01).
- **Assignment status is derived, not stored.** `ACTIVE`, `OVERDUE` and
  `RETURNED` are calculated from `returned_at` and
  `expected_return_date`. This removes a whole class of contradictory
  states.
- **`updated_at` is set by the repository statement** (`func.now()`), not
  by a trigger, for the same reason as Phase 01: one explicit update path
  is easier to explain.
- **No hard delete for equipment or employees.** History rows are
  protected by foreign keys; equipment leaves inventory via `RETIRED`.
- **Timestamps are stored as naive UTC.** Validators normalize input to
  UTC text; PostgreSQL sessions are pinned to UTC, and SQLite's
  `CURRENT_TIMESTAMP` is UTC.
- **Business dates** (`expected_return_date`, `purchase_date`, ...) are
  stored as ISO text (`YYYY-MM-DD`), which sorts correctly and behaves
  identically on both engines.
