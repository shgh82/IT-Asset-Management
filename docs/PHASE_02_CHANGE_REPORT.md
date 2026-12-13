# Phase 02 Change Report — Equipment Assignment Management

**Date:** 2026-12-13
**Branch:** `feature/phase-02-assignment-management`
**Scope:** Phase 02 only; Phase 01 behavior is preserved except for the
documented persistence and status-consistency changes below.

---

## 1. Objective

Add a complete, safe equipment assignment lifecycle on top of the existing
asset-management core:

- assign available equipment to existing employees;
- record planned and actual return dates;
- record delivery and return conditions and notes;
- calculate `ACTIVE` / `OVERDUE` / `RETURNED` without storing a redundant
  status;
- show assignment history per equipment and per employee;
- report overdue assignments;
- support PostgreSQL in production while keeping SQLite for development and
  tests;
- protect consistency, history and concurrent requests;
- preserve the existing architecture, naming and Phase 01 features.

**Out of scope (not implemented):** maintenance workflow, employee and
department management workflows, dashboard, reports UI, and graphical user
interface.

---

## 2. Summary of delivered changes

| Area | Change |
|---|---|
| Persistence | Raw `sqlite3` replaced by **SQLAlchemy Core 2.x**; repositories keep their structure and convert rows to existing dataclasses. |
| Database engines | PostgreSQL is the production target; SQLite remains the default for development and tests. |
| Configuration | `APP_ENV`, `DATABASE_URL`, legacy `IT_ASSET_MANAGEMENT_DB`, optional `.env`, production SQLite guard, password masking. |
| Schema | Four new assignment columns, three new constraints, two new indexes; partial unique index preserved. |
| Assignment model | `Assignment`, `AssignmentStatus`, `EquipmentCondition`, `AssignmentDetails`. |
| Assignment repository | Insert, read, return update, active/history/overdue queries with joins. |
| Assignment validator | New-assignment and return validation, ID/report-date helpers, UTC normalization. |
| Assignment service | Assign, return, histories, active lists, overdue list, transaction ownership and concurrency handling. |
| Equipment service | Guards against manual `ASSIGNED` transitions and retiring assigned items. |
| Migration | Additive, idempotent Phase 01 → Phase 02 upgrade. |
| Demo | `app/main.py` now demonstrates the assignment lifecycle and migration notice. |
| Tests | 181 discovered (179 executed, 2 skipped locally); existing tests adapted and new suites added. |
| Documentation | README, architecture, database design, algorithms, code explanation, changelog, learning guide, this report and the completion report. |

---

## 3. File inventory

### Added

| File | Purpose |
|---|---|
| `app/models/assignment.py` | Assignment dataclass, calculated status, condition enum, display details. |
| `app/repositories/base.py` | Shared read/write connection management and datetime conversion. |
| `app/repositories/assignment_repository.py` | Assignment persistence and joined history queries. |
| `app/validators/assignment_validator.py` | Assignment/return input validation and normalization. |
| `app/services/assignment_service.py` | Assignment workflows and transaction boundaries. |
| `app/core/migrations.py` | Additive upgrade for existing Phase 01 databases. |
| `tests/support.py` | `DatabaseTestCase` and reusable test data helpers. |
| `tests/test_assignment_validator.py` | Validator tests. |
| `tests/test_assignment_repository.py` | Repository tests. |
| `tests/test_assignment_service.py` | Service/workflow tests. |
| `tests/test_config.py` | Configuration and production-guard tests. |
| `tests/test_migrations.py` | Legacy database migration tests. |
| `tests/test_postgres_integration.py` | Optional real-PostgreSQL tests. |
| `.env.example` | Safe configuration template. |
| `CHANGELOG.md` | Project changelog. |
| `docs/PHASE_02_LEARNING_GUIDE.md` | Beginner-oriented explanation of the phase. |
| `docs/PHASE_02_CHANGE_REPORT.md` | This report. |
| `PHASE_02_COMPLETION_REPORT.md` | Requirement-by-requirement completion matrix. |

### Modified

| File | Change |
|---|---|
| `app/core/config.py` | Rewritten for environment/database URL resolution, `.env`, production guard, safe repr. |
| `app/core/database.py` | Rewritten with SQLAlchemy tables, engine, connection/transaction API, SQLite FK and PostgreSQL UTC hooks. |
| `app/core/exceptions.py` | Added `ConfigurationError`; updated `DatabaseError` wording for both engines. |
| `app/models/__init__.py` | Re-exports assignment model/enums. |
| `app/repositories/equipment_repository.py` | Migrated to SQLAlchemy Core; added optional connection and `for_update`; `updated_at` refreshed with `func.now()`. |
| `app/repositories/employee_repository.py` | Migrated to SQLAlchemy Core; optional connection support. |
| `app/repositories/department_repository.py` | Migrated to SQLAlchemy Core; optional connection support. |
| `app/services/equipment_service.py` | Phase 02 status guards in create/update/deactivate. |
| `app/main.py` | Uses `Database`, demonstrates assignment lifecycle, migration notice, safe demo behavior. |
| `tests/test_database.py` | Adapted to SQLAlchemy schema and expanded for assignment constraints. |
| `tests/test_equipment_repository.py` | Adapted to `Database`/`BaseRepository`. |
| `tests/test_equipment_service.py` | Adapted to `Database`; added Phase 02 status-guard tests. |
| `requirements.txt` | SQLAlchemy and `psycopg[binary]`. |
| `.gitignore` | Ignores `.env`, database files, caches and tooling output. |
| `README.md` | Rewritten for Phase 02 setup, features, tests and documentation. |
| `docs/ARCHITECTURE.md` | Rewritten for Phase 02 layers, transactions and portability. |
| `docs/DATABASE_DESIGN.md` | Updated schema, constraints, indexes, migration and rollback. |
| `docs/CODE_EXPLANATION.md` | Updated module explanations and test inventory. |
| `docs/ALGORITHMS.md` | Added assignment, return, status, history and migration algorithms. |

### Unchanged on purpose

- Existing equipment, employee, department and maintenance model files
  (except assignment re-exports).
- `tests/test_equipment_validator.py` (still fully valid).
- Phase 01 docs that remain historical: `docs/MILESTONE_01_REPORT.md`.

---

## 4. Database changes

### New `assignments` columns

| Column | Type | Constraint | Reason |
|---|---|---|---|
| `expected_return_date` | `VARCHAR(10)` | nullable | Planned return date for overdue calculation. |
| `condition_at_delivery` | `VARCHAR(20)` | NOT NULL, default `'GOOD'`, CHECK in 5 values | Condition when handed over. |
| `condition_at_return` | `VARCHAR(20)` | nullable, CHECK when set | Condition when returned. |
| `return_notes` | `TEXT` | nullable | Notes recorded at return. |

### New constraints/indexes

- `ck_assignments_delivery_condition`
- `ck_assignments_return_condition`
- `ck_assignments_return_after_assignment` (`returned_at >= assigned_at`)
- `idx_assignments_employee`
- `idx_assignments_expected_return`

The existing partial unique index
`uq_active_assignment_per_equipment` remains the core duplicate protection.

### Migration strategy

`metadata.create_all()` handles fresh databases. For existing databases,
`migrate_schema()` inspects the `assignments` table and adds only missing
columns and indexes. It is additive and idempotent. No row is deleted or
rewritten.

**Why not Alembic:** the project had no migration framework, and this phase
adds one small, additive change. A 90-line, auditable migration was chosen
over introducing a new tool and configuration. The completion report
documents this as a deviation, including rollback SQL.

**Legacy limitation:** SQLite cannot add CHECK constraints to an existing
table with `ALTER TABLE`. Upgraded databases therefore lack the new CHECK
constraints on the new columns; fresh databases have them. Validators and
services enforce the same rules for all databases.

---

## 5. Behavior changes

### Assignment workflow

- Only `IN_STOCK` equipment can be assigned.
- Retired and in-repair equipment is rejected with a specific message.
- Employees and equipment must exist.
- A second open assignment for the same equipment is rejected by the
  service and by the partial unique index.
- `assigned_at` defaults to current UTC if omitted.
- `expected_return_date` must not be before the assignment date.
- Delivery and return conditions are mandatory and validated.
- Returning twice is rejected.
- Return before assignment is rejected by validator **and** database.
- Equipment must really be `ASSIGNED` before a return is recorded.

### Equipment workflow

- New equipment cannot be created directly as `ASSIGNED`.
- Manual updates cannot move equipment into or out of `ASSIGNED`.
- Assigned equipment cannot be retired.
- These guards prevent equipment status from contradicting assignment
  history through the normal APIs.

### Demo

`app/main.py` now:

- calls `Database.initialize()` and prints migrated columns when an old
  database is upgraded;
- creates the demo assignment only when none exists;
- lists active assignments;
- returns the assignment only when the demo itself created it;
- prints equipment history, employee history and overdue assignments.

### Tests

- Existing Phase 01 tests were updated to the new database API; their
  coverage and assertions were preserved where they still apply.
- New assignment, migration and configuration tests were added.
- Total local suite: 181 discovered; 179 passed; 2 skipped.

---

## 6. Verification evidence

### Commands and results

| Check | Command | Result |
|---|---|---|
| Compile | `python -m compileall -q app tests` | PASS (exit code 0) |
| Full suite | `python -m unittest discover -v` | PASS — 181 discovered, 179 executed, 2 skipped, `OK (skipped=2)` |
| Demo, fresh SQLite | `python -m app.main` with temp database | PASS — full assignment lifecycle printed |
| Demo, Phase 01 database copy | copy real DB, run demo | PASS — four columns added, existing data preserved |
| Original DB integrity | SHA-256 before/after copy test | PASS — original file unchanged |
| PostgreSQL live server | `TEST_POSTGRES_URL` run | **NOT TESTED** — no server/`psql` in environment |

### Test distribution

| Test module | Tests |
|---|---:|
| `test_database.py` | 27 |
| `test_equipment_repository.py` | 18 |
| `test_equipment_service.py` | 26 |
| `test_equipment_validator.py` | 20 |
| `test_assignment_validator.py` | 26 |
| `test_assignment_repository.py` | 19 |
| `test_assignment_service.py` | 30 |
| `test_migrations.py` | 4 |
| `test_config.py` | 9 |
| `test_postgres_integration.py` | 2 (skipped) |
| **Total** | **181** |

### What the tests specifically demonstrate

- Foreign keys are enforced on every SQLite connection.
- The partial unique index rejects a second open assignment.
- Returned historical assignments do not block a new assignment.
- A failed second write rolls back the first (assignment + equipment
  consistency).
- Duplicate assignment, unknown employee/equipment, invalid condition,
  invalid dates and double return produce the expected project exceptions.
- Equipment status guards prevent manual assignment-state manipulation.
- A legacy Phase 01 schema upgrades without losing rows.
- Production mode rejects SQLite.

---

## 7. Issues found and fixed during implementation

| Issue | Resolution |
|---|---|
| Initial `Database.initialize()` held SQLite schema-inspection connections open, causing Windows `PermissionError` when deleting temp databases. | Inspect and migrate through one explicit `engine.begin()` connection so it closes deterministically. |
| A shared test helper initially both built and stored equipment, causing duplicate asset-code errors. | Split into `build_equipment()` (construct only) and `make_equipment()` (store and return). |
| Validator's generic unknown-field check fired before the specific `status` explanation. | Check `status` first, then unknown fields. |
| A validator test supplied a past expected return date while defaulting `assigned_at` to now. | Removed the expected date from that test; added a separate explicit date-order test. |
| Repository test expected `DatabaseError` around direct FK deletions incorrectly. | Corrected to expect SQLAlchemy `IntegrityError` at the schema level. |

---

## 8. Risks, limitations and follow-ups

### Known limitations

- **PostgreSQL was not executed locally.** PostgreSQL support is
  implemented with SQLAlchemy Core, psycopg and optional integration tests,
  but no server was available. This must not be reported as verified.
- The legacy migration cannot add CHECK constraints to an existing SQLite
  table; service/validator rules cover the gap.
- Assignment history cannot be corrected through the public API; only
  return fields are writable. A corrections feature would need its own
  audited workflow.
- Maintenance, employee/department workflows, dashboards and reports remain
  future work.
- The GUI remains absent by design.

### Follow-up recommendations

1. Run `tests.test_postgres_integration` against a disposable PostgreSQL
   database in CI or on a developer machine with a server.
2. Add a CI job that runs the full suite on SQLite and the integration
   tests on PostgreSQL.
3. Consider a real migration tool if schema changes grow beyond additive
   columns.
4. Add an audited "correct assignment data" workflow only if the business
   requires it; never allow silent history edits.

---

## 9. Rollback guidance

Application rollback:

1. Check out the previous commit/branch.
2. Restore the previous dependency set if needed
   (`SQLAlchemy`/`psycopg` are only required by Phase 02 code).
3. The old code cannot read the new columns but ignores them; no data is
   lost as long as Phase 02 rows are acceptable to keep.

Database rollback:

- Preferred: restore the pre-upgrade backup.
- Manual SQL rollback for development databases is documented in
  [DATABASE_DESIGN.md § 12](DATABASE_DESIGN.md#12-migration-from-phase-01).
  Dropping the new columns discards Phase 02 data in them but keeps the
  original assignment history rows.

No force-push or history rewrite is used during delivery.
