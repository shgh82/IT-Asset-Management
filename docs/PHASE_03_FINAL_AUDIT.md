# Phase 03 Final Audit — Maintenance Management

**Project:** IT Asset & Maintenance Management System
**Phase audited:** 03 — Maintenance Management
**Audit date:** 2026-12-16
**Baseline:** `c7d45ec` (`master`, `feature/phase-02-assignment-management`)
**Branch:** `feature/phase-03-maintenance-management`
**Verdict:** **PASS — production-quality for the defined backend scope**, with
the limitations disclosed in §7.

---

## 1. Executive verdict

Phase 03 is implemented, tested and documented on both SQLite and a real
disposable PostgreSQL 17.11 instance. It keeps the project's layered
architecture (dataclasses + validators + repositories + SQLAlchemy Core
services) and integrates with Phase 02 assignment rules without breaking
existing functionality.

Final independent verification results:

| Environment | Ran | Passed | Failed | Skipped | Result |
|---|---:|---:|---:|---:|---|
| SQLite (no `TEST_POSTGRES_URL`) | 294 | 284 | 0 | 10 | `OK (skipped=10)` |
| PostgreSQL 17.11 (disposable container) | 294 | 294 | 0 | 0 | `OK` |

- `python -m compileall -q app tests`: exit code 0.
- Demo script exercised the full maintenance workflow twice against a
  temporary SQLite database; temporary file removed; real `data/` untouched.
- Disposable PostgreSQL container `it-asset-pg17-phase03` and all
  test-created temporary schemas were removed after verification.

No blocking defect remains in the defined scope. The main documented
limitation is that the additive migration cannot add new CHECK constraints
to pre-existing tables; fresh schemas enforce all constraints and
migrated schemas add columns/foreign keys/indexes/partial unique index
while services and validators continue to enforce business rules.

---

## 2. Scope, method and environment

### 2.1 Method

1. Inspected baseline `c7d45ec` and architecture conventions.
2. Implemented schema, model, validator, repository, service, equipment
   guards, migration and demo updates.
3. Ran targeted suites while iterating.
4. Ran full SQLite suite and compile check.
5. Started a disposable `postgres:17-alpine` container on port `55432`,
   confirmed PostgreSQL version via `psql`, set `TEST_POSTGRES_URL`, ran
   the complete suite, confirmed all tests passed, then removed the
   container.
6. Verified additive legacy migration on SQLite (tests) and PostgreSQL
   (unique temporary schema created inside the test).
7. Updated README, CHANGELOG and Phase 03 documentation.

### 2.2 Environment

- OS: Windows, PowerShell
- Working directory: `IT-Asset-Management`
- Python: 3.15
- SQLAlchemy Core: 2.1.10
- psycopg: 3.3.10
- Docker: 29.10.1
- PostgreSQL container: `postgres:17-alpine`, server version reported as
  `PostgreSQL 17.11 on x86_64-pc-linux-musl`
- Real project database in `data/` was never used by tests or
  verification commands.

---

## 3. Requirements traceability

| Phase 03 requirement | Implementation evidence | Verification evidence |
|---|---|---|
| Request fields: equipment, description, category/type, priority, requesting employee, status, notes, timestamps | `maintenance_requests` columns; `MaintenanceRequest`; `validate_new_maintenance_request`; `create_maintenance_request` | validator tests, repository round-trip tests, service create tests, database check tests |
| Lifecycle with explicit valid transitions only | `ALLOWED_MAINTENANCE_TRANSITIONS`; `can_transition_to`; `_ensure_transition`; direct `status` input rejected | validator transition/status tests; service lifecycle/rejection tests |
| Technician assignment, reassignment and history | `assign_technician`, `reassign_technician`; `TECHNICIAN_ASSIGNED`/`TECHNICIAN_REASSIGNED` events; current technician columns | service reassignment/history tests; repository event tests; PostgreSQL full lifecycle |
| Diagnosis/work records: times, duration, cost, result | `record_work`; completion merge; `started_at`/`completed_at`; `duration_minutes`; `repair_cost`/`repair_result`/`repair_date` | validator/model/service tests; concurrency completion test checks final timestamps/result |
| History by equipment, date range, status, priority, category, technician | `list_details` filters; convenience service methods; technician filter matches current holder or any event | repository/service history filter tests; PostgreSQL history checks |
| No assigning equipment under maintenance | `AssignmentService` rejects `IN_REPAIR`; maintenance sets `IN_REPAIR` atomically | SQLite integration test; PostgreSQL integration test; concurrent assign-vs-maintenance test |
| No maintenance on actively assigned equipment | maintenance checks status AND active assignment record | SQLite integration test (including corrupted status); PostgreSQL test; service tests |
| Preserve assignment history | return updates existing row; maintenance never deletes assignment rows | SQLite integration test checks history after maintenance; PostgreSQL lifecycle test checks returned assignment history |
| Consistent equipment status | create → `IN_REPAIR`; complete/cancel → `IN_STOCK` in same transaction; manual CRUD guards | service rollback tests; integration tests; equipment service tests; PostgreSQL full lifecycle and complete-vs-cancel |
| Transaction/locking/DB constraints for concurrency | one transaction per workflow; `FOR UPDATE` on equipment/request rows; partial unique index; CHECK constraints | 3 PostgreSQL concurrency tests (create/create, assign/create, complete/cancel) plus full-lifecycle PostgreSQL test; database tests |
| Validation and error contract | pure validator; service DB rules; `ValidationError`/`NotFoundError`/`DatabaseError`; narrow `DuplicateActiveMaintenanceError` translation | invalid input and rollback tests; precise error translation test on SQLite and PostgreSQL |
| Additive safe migration | `migrate_schema`: columns, defaults, FKs, indexes; `create_all` adds event table; idempotent | SQLite legacy tests (5); PostgreSQL legacy schema migration test (1) |
| Documentation | learning guide, completion report, final audit, CHANGELOG, README | this report and file inventory |

---

## 4. Actual test results

### 4.1 SQLite (default / no PostgreSQL)

Command:

```powershell
python -m unittest discover -v
```

Observed summary:

```
Ran 294 tests in 36.621s

OK (skipped=10)
```

Exact counts: **294 total, 284 passed, 10 skipped, 0 failed**. The 10
skipped tests are exactly the tests in `tests/test_postgres_integration.py`;
each skip reports `TEST_POSTGRES_URL is not set; PostgreSQL integration
tests were not run.`

### 4.2 PostgreSQL 17.11 (disposable container)

Commands used:

```powershell
docker run -d --name it-asset-pg17-phase03 `
  -e POSTGRES_PASSWORD=postgres `
  -e POSTGRES_DB=it_asset_test `
  -p 55432:5432 postgres:17-alpine

# Wait until ready:
docker exec it-asset-pg17-phase03 pg_isready -U postgres -d it_asset_test

$env:TEST_POSTGRES_URL = "postgresql+psycopg://postgres:postgres@localhost:55432/it_asset_test"
python -m unittest discover -v

# Cleanup:
docker rm -f it-asset-pg17-phase03
```

Version check:

```powershell
docker exec it-asset-pg17-phase03 psql -U postgres -d it_asset_test `
  -Atc "SELECT version();"
```

Reported: `PostgreSQL 17.11 on x86_64-pc-linux-musl, compiled by gcc
(Alpine 15.2.0) 15.2.0, 64-bit`.

Observed summary:

```
Ran 294 tests in 44.298s

OK
```

Exact counts: **294 total, 294 passed, 0 failed, 0 skipped**.

A targeted PostgreSQL integration run was also executed after adding the
maintenance integration tests; all 10 PostgreSQL tests passed. Container
inspection after cleanup confirmed no `it-asset-pg17-phase03` container
remains, and the test schemas were dropped by their test classes.

### 4.3 Exact test inventory

| Module | Tests | Notes |
|---|---:|---|
| `tests.test_config` | 11 | Environment resolution, production guard |
| `tests.test_equipment_validator` | 20 | Phase 01/02 rules |
| `tests.test_equipment_repository` | 18 | CRUD/search/filter |
| `tests.test_equipment_service` | 29 | Includes new `IN_REPAIR` workflow guard tests |
| `tests.test_assignment_validator` | 29 | Phase 02 rules |
| `tests.test_assignment_repository` | 19 | Phase 02 persistence/history |
| `tests.test_assignment_service` | 36 | Phase 02 workflow/overdue/history |
| `tests.test_database` | 33 | Includes maintenance constraints, FKs, indexes, partial unique index, rollback |
| `tests.test_maintenance_validator` | 29 | New Phase 03 |
| `tests.test_maintenance_repository` | 11 | New Phase 03 |
| `tests.test_maintenance_service` | 37 | New Phase 03 |
| `tests.test_maintenance_integration` | 3 | New Phase 03 + Phase 02 integration on SQLite |
| `tests.test_migrations` | 9 | 4 Phase 02 legacy SQLite + 5 Phase 03 legacy SQLite |
| `tests.test_postgres_integration` | 10 | 2 Phase 02 assignment + 7 Phase 03 maintenance + 1 legacy PostgreSQL migration |
| **Total** | **294** | **284 pass + 10 skip without PostgreSQL; all 294 pass with it** |

The suite grew from 192 tests at the Phase 02 baseline to 294 tests — 102
net additional tests, including 80 tests in the new maintenance test
files and expanded existing coverage.

### 4.4 Compile and demo checks

- `python -m compileall -q app tests` completed with exit code 0.
- `python -m app.main` run against a temporary SQLite database (set via
  `DATABASE_URL`) exercised the complete maintenance lifecycle and
  printed request reference, status, duration, cost, event trail, history
  and final equipment status. It was run twice; the second run remained
  safe with existing rows. Temporary database was removed afterward.

---

## 5. Migration verification

### 5.1 SQLite legacy Phase 02 schema

`LegacyPhaseTwoMaintenanceMigrationTests` (5 tests) creates a Phase 02
style SQLite database with existing department, employee, equipment,
assignment and legacy maintenance rows (including a completed legacy
maintenance row and an open assignment return history), runs
`Database.initialize()`, and verifies:

- all 10 maintenance columns are added exactly as reported;
- existing maintenance row fields are preserved (`description`, `priority`,
  `status`, `reported_at`, `repair_date`, `repair_result`, `repair_cost`);
- legacy row receives `category = 'CORRECTIVE'` and new fields default
  `None`;
- assignment row and legacy notes/timestamps remain unchanged;
- `maintenance_events` table and all expected indexes exist;
- migrated partial unique index enforces at most one active request per
  equipment while preserving the legacy row;
- second `initialize()` adds no columns (idempotent).

### 5.2 PostgreSQL legacy Phase 02 schema

`PostgresLegacyMaintenanceMigrationTests` (1 test) creates an isolated
temporary PostgreSQL schema with legacy Phase 02 DDL and rows, then runs
`Database.initialize()`. It verifies the same additive column set,
preserved legacy row data, created event table/indexes, assignment history
preservation, partial unique index enforcement via an actual
`IntegrityError` on a duplicate active insert, and idempotence.

### 5.3 Migration limitation

The additive `ALTER TABLE ... ADD COLUMN` migration cannot attach new
CHECK constraints to existing tables on SQLite or PostgreSQL. Fresh
schemas have all 15 `maintenance_requests` CHECK constraints and all 3
`maintenance_events` CHECK constraints. Migrated schemas gain columns,
foreign keys, indexes, the event table and the partial unique index;
cross-field rules continue to be enforced by validators/services. This
limitation is explicit in code comments, README and reports rather than
hidden.

---

## 6. Concurrency verification on PostgreSQL

Three real PostgreSQL concurrency tests use separate threads, separate
engines and `threading.Barrier` to force overlapping work:

1. **Concurrent maintenance create** — two threads create a request for
   the same equipment; exactly one succeeds and one is rejected; exactly
   one request and one `CREATED` event remain; equipment stays `IN_REPAIR`.
2. **Concurrent assignment vs maintenance create** — one thread assigns
   the equipment while another creates maintenance; exactly one succeeds;
   database state matches the winner (`ASSIGNED` + active assignment, or
   `IN_REPAIR` + one request) with no mixed state.
3. **Concurrent completion vs cancellation** — one thread completes an
   in-progress request while another cancels it; exactly one terminal
   transition wins; final status/timestamps match the winner; equipment
   returns `IN_STOCK`; event trail contains the winner only once.

The PostgreSQL maintenance suite also includes a sequential full-lifecycle
test (assignment, completion, subsequent assignment, history and second
maintenance cycle).

The implementation relies on equipment-row and request-row `FOR UPDATE`
locks plus `uq_active_maintenance_per_equipment` as the final database
guard. SQLite tests cover the same business rules sequentially.

---

## 7. Limitations and residual risks

1. **CHECK constraints on migrated tables** — described in §5.3. No data
   loss or blocking functional gap, but direct SQL writes to migrated
   tables bypass the new cross-field CHECK constraints.
2. **Manual equipment status edits are not row-locked** — `EquipmentService`
   reads then updates without an explicit transaction/row lock. It blocks
   normal API misuse of `ASSIGNED`/`IN_REPAIR`, but a concurrent manual
   status edit and workflow operation could race at the service level.
   Workflow services themselves are transaction/lock protected.
3. **Single current work record** — diagnosis/work_performed/cost/result
   are current columns plus append-only event history; there is no
   separate parts/labour line-item table or multiple-work-order lines.
4. **Notes placement** — request `notes` are editable only while `OPEN`;
   action notes are immutable event notes. Callers wanting permanent
   commentary after start should read events.
5. **No UI/auth/API** — no GUI, HTTP API, authentication, authorization or
   reporting dashboard in this phase; repositories/services are the
   backend contract.
6. **No CI automation** — PostgreSQL verification was performed locally
   with Docker and is reproducible via the commands in §9; no GitHub
   Actions workflow was added.
7. **Concurrent return test** — Phase 02 concurrency covered assignment;
   concurrent return was not added as a new PostgreSQL test in this phase
   (existing return rules and locking remain tested).
8. **Unrelated database errors** — `DatabaseError` messages include the
   underlying driver text for diagnostics; a future UI should present
   sanitized messages. This matches existing Phase 02 behavior.

---

## 8. Code quality, security and data integrity review

- Layering preserved: models contain no database access; validator is pure;
  repositories only persist/query; service owns transactions and rules.
- No raw SQL string formatting with user input; repositories use SQLAlchemy
  expressions and bound parameters. Migration DDL uses constants defined in
  `app/core/migrations.py`.
- All new foreign keys use `ON DELETE RESTRICT`; repository has no
  event update/delete methods, preserving append-only history.
- Error boundaries translate the single partial-unique conflict precisely;
  FK/CHECK failures remain distinct `DatabaseError` values and are tested
  on SQLite and PostgreSQL.
- Timestamps normalized to UTC; duration derived from stored timestamps.
- Production backend guard unchanged (`app/core/config.py`); tests and
  verification used temporary SQLite files/schemas only.

---

## 9. Reproduction commands

### 9.1 SQLite / default

```powershell
python -m unittest discover -v
python -m compileall -q app tests
```

Expected: `Ran 294 tests ... OK (skipped=10)`.

### 9.2 PostgreSQL 17 disposable verification

```powershell
docker run -d --name it-asset-pg17-phase03 `
  -e POSTGRES_PASSWORD=postgres `
  -e POSTGRES_DB=it_asset_test `
  -p 55432:5432 postgres:17-alpine

docker exec it-asset-pg17-phase03 pg_isready -U postgres -d it_asset_test

$env:TEST_POSTGRES_URL = "postgresql+psycopg://postgres:postgres@localhost:55432/it_asset_test"
python -m unittest tests.test_postgres_integration -v
python -m unittest discover -v

docker rm -f it-asset-pg17-phase03
```

Expected: `Ran 294 tests ... OK` (0 skipped).

### 9.3 Demo against a temporary database

```powershell
$demoDb = Join-Path $env:TEMP "it_asset_phase03_demo.db"
Remove-Item -LiteralPath $demoDb -ErrorAction SilentlyContinue
$env:DATABASE_URL = "sqlite:///" + ($demoDb -replace '\\', '/')
python -m app.main
Remove-Item -LiteralPath $demoDb -ErrorAction SilentlyContinue
```

---

## 10. GitHub and delivery state

- Remote inspected before work: `origin/master` and
  `origin/feature/phase-02-assignment-management` both at `c7d45ec`; no
  remote `feature/phase-03-maintenance-management` existed.
- Working branch created from `c7d45ec`: `feature/phase-03-maintenance-management`.
- Commits created in logical groups:
  - `c6bef02` — `feat(maintenance): add domain model, schema and additive migration`
  - `855373c` — `feat(maintenance): implement lifecycle, technician history and work records`
  - `808c7bd` — `test(maintenance): verify lifecycle, constraints, migration and PostgreSQL concurrency`
  - `e79398d` — `docs(maintenance): add Phase 03 guides, audit and delivery notes`
- Push performed without force-push or history rewrite:

  ```powershell
  git push -u origin feature/phase-03-maintenance-management
  ```

  Result: new remote branch created
  `origin/feature/phase-03-maintenance-management`, tracking configured,
  remote at `e79398d`, `origin/master` unchanged at `c7d45ec`.
- This audit section is updated by a small follow-up documentation commit
  on the same branch; the final response reports the exact branch HEAD and
  clean/remote-sync verification. No history rewrite or force-push is used.

---

## 11. Next steps

1. Add a PostgreSQL CI job using a service container and `TEST_POSTGRES_URL`.
2. Route all future UI status changes through the assignment/maintenance
   services and avoid direct equipment status edits.
3. Consider Alembic or a table-rebuild migration if migrated databases
   must enforce CHECK constraints at the database level.
4. Add optional line-item work/parts tables if detailed repair billing is
   required.
5. Add the future GUI/API layer with authentication and sanitized error
   presentation.

---

*End of Phase 03 final audit.*
