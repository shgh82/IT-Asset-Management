# Phase 02 Final Audit — Equipment Assignment Management

**Project:** IT Asset & Maintenance Management System
**Phase audited:** 02 — Equipment Assignment Management
**Audit date:** 2026-12-13
**Audit baseline:** `9884815` (`master` and `feature/phase-02-assignment-management`)
**Audit type:** Independent source review, runtime verification, and delivery review
**Phase 03 status:** Not started

---

## 1. Executive verdict

Phase 02 is **functionally complete and verified on both SQLite and
PostgreSQL 17**. The audit independently reran the complete suite against a
disposable PostgreSQL instance: **192 tests passed**, including the
two-thread concurrent-assignment test and the additive migration check.

The audit found and fixed **six genuine Phase 02 defects**:

1. invalid assignment/return payloads raised raw `TypeError`/`ValueError`
   instead of the project's `ValidationError`;
2. a same-day return earlier than `assigned_at` passed validation and then
   failed as a raw database `CHECK` error;
3. production mode accepted non-PostgreSQL backends such as MySQL;
4. every assignment insert error was reported as "already assigned",
   masking foreign-key and `CHECK` failures;
5. the migration did not guarantee the complete assignment index set;
6. equipment/employee ID validation always named `assignment_id` in its
   message.

All six fixes have regression tests. The working tree was clean at the start
of the audit. Audit changes were committed and pushed without rewriting
history or force-pushing.

**Verdict: PASS for the Phase 02 scope, with the limitations listed in §7.**
Phase 03 should not start until the project owner accepts this report.

---

## 2. Scope and method

The audit did not trust the existing completion reports. It checked:

- assignment lifecycle rules in the service, validator, repository, and
  database layers;
- schema integrity rules, foreign keys, `CHECK` constraints, indexes, and
  transaction boundaries;
- PostgreSQL readiness, including live execution rather than DDL inspection
  alone;
- the additive Phase 01 → Phase 02 migration on both database engines;
- test quality, input edge cases, and error translation;
- documentation claims, Git state, tracked files, and secret exposure.

The audit did **not** rebuild the application, add Phase 03 features, or
modify unrelated Docker/Kubernetes project infrastructure. A disposable
PostgreSQL container was used only for verification and was removed
afterwards.

### Verification environment

| Item | Value |
|---|---|
| Operating system | Windows (win32) |
| Python | 3.15.0 |
| SQLAlchemy | 2.1.10 |
| psycopg | 3.3.10 |
| Docker engine | 29.10.1 (Docker Desktop was started for this audit) |
| PostgreSQL image | `postgres:17-alpine` |
| PostgreSQL access | Disposable container on `localhost:55432`, unique temporary schema per test |
| Host `psql` client | Not installed; `psql` was used inside the container |
| SQLite | Local file databases in temporary directories |

---

## 3. Verified functionality

| Area | Evidence | Result |
|---|---|---|
| Assignment creation | Service + repository + database tests; live SQLite and PostgreSQL runs | **PASS** |
| Assignment return | Service + repository + database tests; live SQLite and PostgreSQL runs | **PASS** |
| Derived status (`ACTIVE`, `OVERDUE`, `RETURNED`) | Model and service tests; status is never stored | **PASS** |
| Equipment/employee history | Joined repository queries and service tests | **PASS** |
| Overdue report | Date-controlled service and repository tests | **PASS** |
| Equipment availability guards | Retired, in-repair, manually-assigned cases rejected | **PASS** |
| Transaction atomicity | Rollback tests on failed equipment update; one transaction per workflow | **PASS** |
| Duplicate open assignment prevention | Service pre-check, partial unique index, PostgreSQL race test | **PASS** |
| Required fields, enums, dates, conditions | Validator and database `CHECK` tests | **PASS** |
| Foreign-key protection | SQLite and PostgreSQL schema tests; delete restrictions | **PASS** |
| Additive Phase 01 migration | Legacy SQLite test; live PostgreSQL legacy-schema probe | **PASS** |
| PostgreSQL production configuration | URL handling, UTC session, production guard | **PASS** |
| SQLite foreign-key enforcement | Per-connection `PRAGMA foreign_keys = ON` | **PASS** |
| CLI end-to-end demo | Manual run against a temporary SQLite file | **PASS** |

The assignment status remains correctly derived from `returned_at` and
`expected_return_date`; there is no stored status column that could
contradict history.

---

## 4. Actual test results

### 4.1 Baseline before fixes

The pre-audit suite contained 181 tests:

```
Ran 181 tests in 13.451s
OK (skipped=2)
```

The two skips were the PostgreSQL integration tests, because
`TEST_POSTGRES_URL` was not set and no PostgreSQL server was running.

### 4.2 Final suite without PostgreSQL

After the fixes and the new regression tests:

```
Ran 192 tests in 7.113s
OK (skipped=2)
```

Result: **192 discovered, 190 passed, 2 skipped by design.**

### 4.3 Final suite with PostgreSQL

A disposable PostgreSQL 17 container was started, the integration URL was
set, and the complete suite was rerun:

```
Ran 192 tests in 8.519s
OK
```

Result: **192 discovered, 192 passed, 0 skipped.**

The two PostgreSQL integration tests also pass in isolation:

```
Ran 2 tests in 0.780s
OK
```

That run includes `test_concurrent_assignment_has_exactly_one_winner`,
which starts two threads against the same equipment item and confirms
exactly one assignment is committed.

### 4.4 PostgreSQL migration verification

A legacy PostgreSQL schema was created with the Phase 01 `assignments`
shape (no Phase 02 columns or assignment indexes), one legacy assignment
row, and real master data. `Database.initialize()` produced:

- all four Phase 02 columns:
  `expected_return_date`, `condition_at_delivery`,
  `condition_at_return`, `return_notes`;
- all four assignment indexes:
  `idx_assignments_equipment`, `idx_assignments_employee`,
  `idx_assignments_expected_return`, and
  `uq_active_assignment_per_equipment`;
- the legacy row preserved (`notes = 'Legacy note'`) and
  `condition_at_delivery = 'GOOD'` applied by the column default;
- a second `initialize()` returned `[]` (idempotent);
- a second open assignment for the same equipment was rejected by the
  partial unique index.

The PostgreSQL index definition was confirmed as:

```sql
CREATE UNIQUE INDEX uq_active_assignment_per_equipment
ON assignments USING btree (equipment_id)
WHERE (returned_at IS NULL);
```

### 4.5 Compile check

```
python -m compileall -q app tests
```

Result: exit code 0.

### 4.6 New regression tests

The suite grew from 181 to 192 tests. The 11 new test methods cover:

- non-dict assignment payload → `ValidationError`;
- non-dict return payload → `ValidationError`;
- same-day return earlier than `assigned_at` → `ValidationError`
  (validator);
- same-day return earlier than `assigned_at` → `ValidationError`
  (service);
- return exactly at `assigned_at` → allowed (validator);
- return exactly at `assigned_at` → allowed (service);
- duplicate-index error translated to `ValidationError`;
- unrelated `DatabaseError` not misreported as a duplicate;
- production MySQL URL → `ConfigurationError`;
- production invalid URL → `ConfigurationError`;
- field-specific ID error message.

Existing tests were also strengthened: the repository duplicate test now
asserts the specific exception, the migration test asserts all four
indexes, and the default configuration test asserts `is_postgresql` is
false. A live PostgreSQL probe (not part of the suite) confirmed the
duplicate classification and the distinction from a `CHECK` failure.

---

## 5. PostgreSQL status

**Status: VERIFIED.**

PostgreSQL was not merely inspected: the two integration tests, the full
192-test suite, the migration, and the duplicate-error classification all
ran against a real PostgreSQL 17 server. The server was a disposable
Docker container; its temporary schema and container were removed after
the audit.

The integration tests create a unique schema such as
`phase02_test_<random>` and drop only that schema. They never touch the
`public` schema or application data.

### Exact commands used (PowerShell)

Start a disposable PostgreSQL instance:

```powershell
docker run --name it-asset-audit-pg `
  -e POSTGRES_PASSWORD=CHANGE_ME `
  -e POSTGRES_DB=it_asset_audit `
  -p 55432:5432 `
  -d postgres:17-alpine
```

Wait until it accepts connections:

```powershell
docker exec it-asset-audit-pg pg_isready -U postgres -d it_asset_audit
```

Configure the test connection and run the integration tests:

```powershell
$env:TEST_POSTGRES_URL = "postgresql+psycopg://postgres:CHANGE_ME@localhost:55432/it_asset_audit"
python -m unittest tests.test_postgres_integration -v
```

Run the complete suite against PostgreSQL:

```powershell
python -m unittest discover -v
```

Inspect the migrated schema from inside the container (no host `psql`
required):

```powershell
docker exec it-asset-audit-pg psql -U postgres -d it_asset_audit `
  -c "SELECT column_name FROM information_schema.columns WHERE table_name = 'assignments' ORDER BY ordinal_position;"
docker exec it-asset-audit-pg psql -U postgres -d it_asset_audit `
  -c "SELECT indexname, indexdef FROM pg_indexes WHERE tablename = 'assignments';"
```

Stop and remove the disposable instance:

```powershell
docker rm -f it-asset-audit-pg
```

For a local PostgreSQL installation instead of Docker, use the same
`TEST_POSTGRES_URL` shape and point it at a disposable database:

```powershell
$env:TEST_POSTGRES_URL = "postgresql+psycopg://user:CHANGE_ME@localhost:5432/it_asset_management_test"
```

Production configuration uses the same URL with `APP_ENV=production`:

```powershell
$env:APP_ENV = "production"
$env:DATABASE_URL = "postgresql+psycopg://user:CHANGE_ME@localhost:5432/it_asset_management"
python -c "from app.core.config import load_config; print(load_config())"
```

**Operational note:** never point `TEST_POSTGRES_URL` at a database whose
`public` schema or data you need to keep. The tests are designed for a
disposable database.

---

## 6. Defects found and fixed

| ID | Severity | Defect | Fix | Regression evidence |
|---|---|---|---|---|
| D1 | Medium | `AssignmentService` called `dict(data)` before validation, so `None`, strings, and lists raised raw `TypeError`/`ValueError`. | Pass the original payload to the validator, which already checks `isinstance(data, dict)`. | Non-dict assignment and return service tests |
| D2 | Medium | `validate_return_data` compared only dates (`[:10]`), so a same-day return earlier than `assigned_at` reached the database `CHECK` and surfaced as `DatabaseError`. | Compare full timestamps. Equal timestamps remain allowed, matching `returned_at >= assigned_at`. | Validator and service tests for earlier and exact times |
| D3 | High | Production guard rejected SQLite but accepted MySQL and other backends, despite the message saying PostgreSQL is required. | Added `database_backend` and `is_postgresql`; production now rejects every non-PostgreSQL or invalid URL. | Production MySQL and invalid-URL configuration tests |
| D4 | Medium | The service caught every `DatabaseError` from assignment insert and reported "already assigned", hiding foreign-key/`CHECK` failures. | Added `DuplicateActiveAssignmentError`; the repository classifies only the partial unique index, and the service catches only that subclass. | SQLite repository test, service propagation test, live PostgreSQL classification probe |
| D5 | Medium | The migration did not ensure `idx_assignments_equipment` or `uq_active_assignment_per_equipment`. Phase 01 already contained both, so this was not a regression, but the migration did not guarantee the complete Phase 02 schema. | Added both with `IF NOT EXISTS`; the migration now ensures all four assignment indexes. | Extended SQLite migration test; live PostgreSQL legacy-schema probe |
| D6 | Low | Equipment/employee history lookups reused `validate_assignment_id`, so invalid IDs were reported as `assignment_id`. | Added an optional field name to `validate_assignment_id`; service callers pass `equipment_id` or `employee_id`. | Public-ID validator test |

### Before/after evidence

**D1 — invalid payloads:**

Before: `NoneType TypeError`, `str ValueError`, `list ValueError`.
After: all three raise `ValidationError("Assignment data must be given as
a dict.")`.

**D2 — same-day early return:**

Before: `DatabaseError: CHECK constraint failed:
ck_assignments_return_after_assignment`.
After: `ValidationError: returned_at must not be before the assignment's
assigned_at.` The assignment remains open and the equipment remains
`ASSIGNED`.

**D3 — production backends:**

Before: `AppConfig(environment='production', database_url='mysql://...')`
was accepted.
After: both MySQL and an invalid URL raise `ConfigurationError:
Production requires PostgreSQL...`.

**D4 — duplicate classification on PostgreSQL:**

```
duplicate: DuplicateActiveAssignmentError -> An active assignment for this equipment already exists.
check: generic DatabaseError (not duplicate) -> ... CheckViolation ...
```

This confirms the PostgreSQL constraint-diagnostics path works and that a
`CHECK` failure is not mislabelled.

---

## 7. Remaining defects and limitations

These are not blockers for Phase 02, but they should be addressed before
or during Phase 03.

1. **No graphical user interface yet.** Phase 02 is a service/repository
   core plus a CLI demo. This is expected by the phase plan.
2. **No Alembic or general migration framework.** The additive
   `migrate_schema` helper handles this single Phase 01 → Phase 02 upgrade.
   A second schema change should trigger a proper migration decision.
3. **Generic database errors can expose SQL/driver details.** The
   repository's `DatabaseError` message includes the raw SQLAlchemy error
   for unexpected failures. The future UI must sanitize these before
   display or logging. The duplicate path is already translated.
4. **Legacy duplicate data blocks the unique-index migration.** If a real
   Phase 01 database already contains two open assignments for one item,
   creating `uq_active_assignment_per_equipment` will fail loudly. A
   pre-migration duplicate report/cleanup procedure is recommended before
   upgrading such a database.
5. **No PostgreSQL CI job.** PostgreSQL verification is reproducible but
   currently manual. A CI service container should run the same suite on
   every push.
6. **Concurrency coverage is two threads.** The assignment race test is
   meaningful but small. A dedicated concurrent-return test would further
   exercise row-lock behavior on PostgreSQL.
7. **Ruff reports pre-existing style modernization suggestions** such as
   `UP035`, `UP045`, and `SIM117`. They are not runtime defects and were
   not mass-rewritten during this audit.
8. **SQLite remains development/test only.** Production is guarded to
   PostgreSQL; this is intentional.

---

## 8. Security review

| Check | Result |
|---|---|
| Tracked `.env` file | **None** |
| Tracked SQLite/database files | **None** |
| Tracked private keys/certificates | **None** |
| `.env`, `*.db`, `*.sqlite` ignored | **Yes** (`.env.example` remains versioned with placeholders) |
| Production requires PostgreSQL | **Yes**, including rejection of other backends and invalid URLs |
| Passwords hidden in config `repr` | **Yes**, replaced with `***` |
| SQL injection surface | Low: SQLAlchemy bound parameters; DDL/check text uses constants only |
| Foreign-key enforcement | SQLite `PRAGMA foreign_keys = ON` per connection; PostgreSQL native |
| Duplicate open assignment protection | Partial unique index on both engines; PostgreSQL row lock |
| Database `CHECK` constraints | Delivery/return conditions, return date order, status/category values |
| Git object integrity | `git fsck` clean |
| Commit history | Linear; no force-push and no history rewrite |
| Repository visibility | Public GitHub repository |

The audit report and commands use only placeholder passwords
(`CHANGE_ME`). The disposable container password used during verification
was local and the container was removed.

---

## 9. Code quality and complexity

Measured over 37 Python files (application + tests):

| Metric | Value |
|---|---|
| Total Python lines | 5,978 |
| Functions/methods | 347 |
| Functions longer than 50 lines | 5 |
| Longest function | `app/main.py::_demo_assignment_workflow` — 101 lines |
| Assignment workflow | `assign_equipment` — 77 lines, ~5 decision paths |
| Return workflow | `return_equipment` — 62 lines, ~5 decision paths |

Assessment:

- The layering is consistent: config → database → models → repositories →
  validators → services → CLI.
- Persistence is SQLAlchemy Core with simple dataclasses; the ORM is not
  mixed in.
- Validators are pure and independently testable.
- Transaction ownership is centralized in the service and the repository
  connection helpers.
- The new `DuplicateActiveAssignmentError` keeps error translation narrow
  instead of adding special-case parsing to the service.
- The longest function is the demonstration workflow, not business logic.
  If the CLI demo grows further, extract its sections into helper
  functions. No refactor is required for Phase 02.

---

## 10. Manual testing

The CLI demo was run against a temporary SQLite database, so the real
`data/it_asset_management.db` was untouched:

```powershell
$tmp = Join-Path $env:TEMP "it_asset_audit_demo.db"
$env:DATABASE_URL = "sqlite:///" + ($tmp -replace '\\','/')
python -m app.main
Remove-Item -LiteralPath $tmp
```

Observed result:

- department and employee master data created;
- three equipment items created (laptop, monitor, printer);
- full list, case-insensitive search, category filter, update, and retire
  operations shown;
- laptop assigned, listed as active, returned, and shown in equipment and
  employee history;
- overdue report returned none for the demo dates;
- environment line showed `development | sqlite`;
- process exited with code 0;
- temporary database was removed.

No GUI exists yet, so no GUI manual test was possible.

---

## 11. GitHub and delivery state

At the start of the audit:

- `master` and `feature/phase-02-assignment-management` both pointed at
  `9884815`;
- the working tree was clean;
- 51 files were tracked;
- the GitHub API confirmed the repository is public, `master` is the
  default branch, and both remote branches pointed at `9884815`.

The audit changes were committed as `cc32318` and pushed to both branches.
No force-push or history rewrite was used. The follow-up
delivery-verification commit records this SHA and the remote state.

**Audit commit:** `cc32318` — `fix: close Phase 02 audit defects and verify PostgreSQL`

After the audit commit, 52 files are tracked (the additional file is this
report). Both remote branches were confirmed at `cc32318` immediately
after the audit push, and again after the follow-up documentation commit;
they currently point at the same commit.

---

## 12. Next steps

Phase 03 has **not** been started. Before it begins:

1. Accept this audit as the Phase 02 baseline.
2. Add a PostgreSQL CI job using a service container and
   `TEST_POSTGRES_URL`.
3. Sanitize generic database errors at the future UI boundary.
4. Add a pre-migration duplicate-active-assignment check and a documented
   cleanup/backup procedure.
5. Add a dedicated concurrent-return test on PostgreSQL.
6. Decide whether the next schema change requires Alembic.

Phase 03 can then proceed with the maintenance workflow and GUI work
defined by the project plan.

---

## Appendix A — Reproduction commands

### SQLite / default development

```powershell
python -m pip install -r requirements.txt
python -m unittest discover -v
python -m compileall -q app tests
```

Expected without PostgreSQL: `Ran 192 tests ... OK (skipped=2)`.

### PostgreSQL integration

```powershell
docker run --name it-asset-audit-pg `
  -e POSTGRES_PASSWORD=CHANGE_ME `
  -e POSTGRES_DB=it_asset_audit `
  -p 55432:5432 `
  -d postgres:17-alpine

docker exec it-asset-audit-pg pg_isready -U postgres -d it_asset_audit

$env:TEST_POSTGRES_URL = "postgresql+psycopg://postgres:CHANGE_ME@localhost:55432/it_asset_audit"
python -m unittest tests.test_postgres_integration -v
python -m unittest discover -v

docker rm -f it-asset-audit-pg
```

Expected with PostgreSQL: `Ran 192 tests ... OK`.

### Migration inspection

```powershell
docker exec it-asset-audit-pg psql -U postgres -d it_asset_audit `
  -c "SELECT column_name FROM information_schema.columns WHERE table_name = 'assignments' ORDER BY ordinal_position;"

docker exec it-asset-audit-pg psql -U postgres -d it_asset_audit `
  -c "SELECT indexname, indexdef FROM pg_indexes WHERE tablename = 'assignments';"
```

Expected indexes:

- `idx_assignments_equipment`
- `idx_assignments_employee`
- `idx_assignments_expected_return`
- `uq_active_assignment_per_equipment` (unique, partial
  `WHERE returned_at IS NULL`)

### Production configuration

```powershell
$env:APP_ENV = "production"
$env:DATABASE_URL = "postgresql+psycopg://user:CHANGE_ME@localhost:5432/it_asset_management"
python -c "from app.core.config import load_config; print(load_config())"
```

A production configuration with SQLite, MySQL, another backend, or an
invalid URL must raise `ConfigurationError`.

---

## Appendix B — Test inventory summary

| Group | Count | Notes |
|---|---:|---|
| Configuration | 11 | Environment resolution, production guard, URL handling |
| Database schema and transactions | 27 | SQLite FK, `CHECK`, partial index, rollback |
| Equipment validator/repository/service | 64 | Full CRUD and validation path |
| Assignment validator/repository/service | 84 | Lifecycle, history, overdue, rollback |
| Migration | 4 | Legacy columns, data preservation, idempotency, indexes |
| PostgreSQL integration | 2 | Assign/return and concurrent assignment |
| **Total** | **192** | **190 pass without PostgreSQL; 192 pass with it** |

The exact per-module counts are available from:

```powershell
python -m unittest discover -v
```

---

*End of Phase 02 final audit.*
