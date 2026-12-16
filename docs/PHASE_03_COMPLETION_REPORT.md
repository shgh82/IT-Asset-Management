# Phase 03 Completion Report — Maintenance Management

**Project:** IT Asset & Maintenance Management System
**Phase:** 03 — Maintenance Management
**Completion date:** 2026-12-16
**Baseline:** `c7d45ec` (`master`, `feature/phase-02-assignment-management`)
**Working branch:** `feature/phase-03-maintenance-management`
**Production database:** PostgreSQL (verified with PostgreSQL 17.11)
**Development/test database:** SQLite

---

## 1. Outcome

Phase 03 is implemented, documented and verified on both SQLite and a
disposable PostgreSQL 17 instance. The module follows the existing layers
(models → repositories → validators → services) and keeps all Phase 01/02
functionality intact.

Final verification:

- **SQLite (no PostgreSQL env):** 294 tests discovered — **284 passed,
  10 skipped, 0 failed**.
- **PostgreSQL 17.11 disposable instance:** **294 passed, 0 failed,
  0 skipped**.
- `python -m compileall -q app tests`: exit code 0.
- Demo script exercised the full maintenance lifecycle against a temporary
  SQLite database; the real `data/` database was not used.
- Disposable PostgreSQL container and temporary schemas were removed after
  testing.

---

## 2. Delivered scope

| Requirement | Delivered |
|---|---|
| Maintenance requests | Equipment, description, category, priority, requesting employee, status, notes, timestamps |
| Categories | `PREVENTIVE`, `CORRECTIVE`, `EMERGENCY`, `INSPECTION` |
| Priorities | Existing `LOW`, `MEDIUM`, `HIGH` |
| Lifecycle | Explicit `OPEN -> IN_PROGRESS -> COMPLETED` and `OPEN/IN_PROGRESS -> CANCELLED`; terminal `COMPLETED`/`CANCELLED`; direct status input rejected |
| Technician assignment | Assign, reassign, same-technician rejection, existence checks, timestamp rules, append-only history |
| Work recording | Diagnosis, work performed, repair cost, repair result, repair date, start/completion timestamps, calculated duration |
| Notes | Request notes editable while `OPEN`; workflow action notes stored on history events |
| History queries | Per equipment, per technician (including reassigned-away history), and filterable by equipment/date range/status/priority/category/technician/requester |
| Phase 02 integration | Blocks assignment of `IN_REPAIR` equipment; blocks maintenance of assigned equipment or equipment with an active assignment; preserves assignment history; returns equipment to `IN_STOCK` on completion/cancel |
| Transaction/locking | One transaction per workflow with PostgreSQL `FOR UPDATE` row locks and a partial unique index |
| Validation | Pure validator + service DB checks; `ValidationError`, `NotFoundError`, `DatabaseError`; no raw DB exceptions leak in covered flows; rollback on failure |
| Migration | Additive, idempotent upgrade from Phase 01/02 schema on SQLite and PostgreSQL |
| Documentation | Learning guide, completion report, final audit, changelog and README updates |

No GUI, dashboard, Redis, Kubernetes or unrelated refactoring was added.

---

## 3. Files added and changed

### Added

- `app/repositories/maintenance_repository.py` — request/event persistence,
  joined details, filtered history, precise active-request conflict
  detection.
- `app/validators/maintenance_validator.py` — pure input validation and
  normalization for every workflow input and history filter.
- `app/services/maintenance_service.py` — complete workflow orchestration,
  transactions, locking, equipment integration, error translation.
- `tests/test_maintenance_validator.py` (29 tests)
- `tests/test_maintenance_repository.py` (11 tests)
- `tests/test_maintenance_service.py` (37 tests)
- `tests/test_maintenance_integration.py` (3 Phase 02 integration tests)
- `docs/PHASE_03_LEARNING_GUIDE.md`
- `docs/PHASE_03_COMPLETION_REPORT.md`
- `docs/PHASE_03_FINAL_AUDIT.md`

### Changed

- `app/models/maintenance.py` — request/event/details dataclasses, category
  and event enums, transition graph, `reference`, `duration_minutes`.
- `app/models/__init__.py` — export new maintenance types/constants.
- `app/core/database.py` — full `maintenance_requests` schema, new
  `maintenance_events` table, CHECK constraints, indexes and partial unique
  index.
- `app/core/migrations.py` — additive Phase 03 columns/indexes and event
  indexes.
- `app/core/exceptions.py` — `DuplicateActiveMaintenanceError`.
- `app/services/equipment_service.py` — guards for workflow-managed
  `IN_REPAIR` state on create/update/retire.
- `app/main.py` — demo now runs the maintenance lifecycle and prints
  request/event/history information.
- `tests/test_database.py` — six-table expectation, maintenance constraint,
  index, foreign-key and lifecycle-consistency tests.
- `tests/test_migrations.py` — legacy SQLite Phase 02 upgrade tests.
- `tests/test_equipment_service.py` — `IN_REPAIR` workflow guard tests.
- `tests/test_postgres_integration.py` — PostgreSQL maintenance lifecycle,
  Phase 02 integration, concurrency, precise error translation and legacy
  schema migration tests.
- `CHANGELOG.md` — Phase 03 entry.
- `README.md` — current state, features, structure, upgrade instructions,
  test counts and documentation links.

---

## 4. Database design changes

### 4.1 `maintenance_requests`

Existing Phase 01 columns kept: `id`, `equipment_id`, `description`,
`priority`, `status`, `reported_at`, `repair_date`, `repair_result`,
`repair_cost`.

Added columns:

- `category VARCHAR(20) NOT NULL DEFAULT 'CORRECTIVE'`
- `requested_by_employee_id INTEGER NULL REFERENCES employees(id) ON DELETE RESTRICT`
- `assigned_technician_id INTEGER NULL REFERENCES employees(id) ON DELETE RESTRICT`
- `technician_assigned_at TIMESTAMP NULL`
- `started_at TIMESTAMP NULL`
- `completed_at TIMESTAMP NULL`
- `cancelled_at TIMESTAMP NULL`
- `diagnosis TEXT NULL`
- `work_performed TEXT NULL`
- `notes TEXT NULL`

Fresh-schema CHECK constraints:

- `ck_maintenance_category`, `ck_maintenance_priority`,
  `ck_maintenance_status` (enum values)
- `ck_maintenance_cost` (`repair_cost IS NULL OR repair_cost >= 0`)
- `ck_maintenance_completed_after_started`
- `ck_maintenance_cancelled_after_reported`
- `ck_maintenance_technician_timestamp`
- `ck_maintenance_started_after_reported`
- `ck_maintenance_technician_after_reported`
- `ck_maintenance_started_technician`
- `ck_maintenance_cancelled_after_started`
- `ck_maintenance_open_fields`
- `ck_maintenance_in_progress_fields`
- `ck_maintenance_completed_fields`
- `ck_maintenance_cancelled_fields`

### 4.2 `maintenance_events`

New table: `id`, `maintenance_request_id` (FK `ON DELETE RESTRICT`),
`event_type`, `from_status`, `to_status`, `technician_id` (FK
`ON DELETE RESTRICT`), `notes`, `occurred_at`.

CHECK constraints: `ck_maintenance_events_type`,
`ck_maintenance_events_from_status`, `ck_maintenance_events_to_status`.

### 4.3 Indexes

On `maintenance_requests`: equipment, status, priority, category,
technician, requested-by, reported-at, plus partial unique index
`uq_active_maintenance_per_equipment` on `(equipment_id)` where status is
`OPEN` or `IN_PROGRESS`.

On `maintenance_events`: request, technician, occurred-at.

### 4.4 Migration

`Database.initialize()` runs `metadata.create_all()` and then
`migrate_schema()`. Existing Phase 01/02 databases receive the missing
columns with defaults/FKs, the event table (via `create_all`), and all
indexes. No rows are deleted or rewritten; existing maintenance rows keep
their old values and gain `category = 'CORRECTIVE'`. The active partial
unique index is added by the migration and enforced on migrated databases.

**Rollback guidance:** because the migration is additive, rolling back the
application to Phase 02 code leaves extra nullable/defaulted columns and
the new event table in place; no Phase 02 query is broken by them. If a
full schema rollback is required, back up first, drop the new event
table/indexes and the added columns using engine-specific DDL after
confirming no Phase 03 data must be retained. The project does not
downgrade data automatically.

**Limitation:** SQLite's portable `ALTER TABLE ADD COLUMN` path cannot add
new CHECK constraints to an already existing table. Migrated databases
therefore rely on validators/services for those cross-field rules; fresh
schemas enforce all CHECK constraints. PostgreSQL migrated databases also
do not gain the new table-level CHECK constraints from the additive
column migration, while the partial unique index and foreign keys are
present. This is explicitly covered in tests and accepted as a documented
limitation.

---

## 5. Workflow behavior and error contract

- `create_maintenance_request` — requires `IN_STOCK` equipment with no
  active assignment and no existing active request; writes request +
  `CREATED` event + equipment `IN_REPAIR` atomically.
- `update_maintenance_request` — only `OPEN`; writes `UPDATED` event.
- `assign_technician` / `reassign_technician` — only non-terminal; writes
  `TECHNICIAN_ASSIGNED`/`TECHNICIAN_REASSIGNED` event; rejects same
  technician and timestamps that violate the timeline.
- `start_maintenance` — requires `OPEN`, assigned technician, consistent
  `IN_REPAIR` equipment; writes `STARTED` event.
- `record_work` — only `IN_PROGRESS`; requires at least one real work
  field; writes `WORK_RECORDED` event.
- `complete_maintenance` — requires `IN_PROGRESS` and merged
  `repair_result`; writes `COMPLETED` event and equipment `IN_STOCK`
  atomically; computes duration from timestamps.
- `cancel_maintenance` — allowed from `OPEN`/`IN_PROGRESS`; writes
  `CANCELLED` event and equipment `IN_STOCK` atomically.
- Read methods — `get_maintenance_request`, `get_maintenance_details`,
  `get_maintenance_events`, `get_active_maintenance_request_for_equipment`,
  `get_equipment_maintenance_history`,
  `get_technician_maintenance_history`, `list_maintenance_history`.

Errors:

- invalid inputs/rules → `ValidationError`;
- missing request/equipment/employee → `NotFoundError`;
- unrelated integrity failures → `DatabaseError`;
- only the active-maintenance partial unique conflict is translated from
  `DuplicateActiveMaintenanceError` into `ValidationError`.

---

## 6. Phase 02 integration and concurrency

- `AssignmentService` rejects `IN_REPAIR` equipment; maintenance service
  additionally checks assignment history so corrupted status alone cannot
  bypass the "no active assignment" rule.
- `EquipmentService` rejects manual creation/update/retirement that would
  forge or break workflow-managed `ASSIGNED`/`IN_REPAIR` states.
- Creating, completing and cancelling maintenance change equipment status
  in the same transaction as request/event writes.
- Returned assignments and completed/cancelled maintenance requests remain
  in history.
- Equipment row locking in both assign and maintenance-create workflows
  ensures one winner in a race; request row locking ensures one winner in
  completion-vs-cancel races; the partial unique index is the final
  database guard.

PostgreSQL tests explicitly verify:

1. full lifecycle and assignment history on PostgreSQL;
2. equipment under maintenance cannot be assigned;
3. assigned equipment cannot enter maintenance;
4. precise partial-unique vs FK/CHECK error translation;
5. concurrent maintenance create → exactly one winner;
6. concurrent assignment vs maintenance create → exactly one winner;
7. concurrent completion vs cancellation → exactly one winner;
8. legacy Phase 02 PostgreSQL schema migrates additively without data
   loss and enforces the migrated partial unique index.

---

## 7. Exact verification results

### 7.1 SQLite / unit + integration suite

Command:

```powershell
python -m unittest discover -v
```

Result: `Ran 294 tests in 36.621s` — `OK (skipped=10)`.

Interpretation: 284 passed, 10 skipped (all PostgreSQL integration tests,
skipped by design when `TEST_POSTGRES_URL` is unset), 0 failed.

### 7.2 PostgreSQL 17.11 disposable verification

Commands:

```powershell
docker run -d --name it-asset-pg17-phase03 `
  -e POSTGRES_PASSWORD=postgres `
  -e POSTGRES_DB=it_asset_test `
  -p 55432:5432 postgres:17-alpine

docker exec it-asset-pg17-phase03 pg_isready -U postgres -d it_asset_test

$env:TEST_POSTGRES_URL = "postgresql+psycopg://postgres:postgres@localhost:55432/it_asset_test"
python -m unittest discover -v

docker rm -f it-asset-pg17-phase03
```

Result: `Ran 294 tests in 44.298s` — `OK` (294 passed, 0 failed,
0 skipped).

PostgreSQL version confirmed as `PostgreSQL 17.11 on x86_64-pc-linux-musl`.
Tests use isolated temporary schemas and drop only their own schemas.
The container was removed after the run.

### 7.3 Compile and demo checks

- `python -m compileall -q app tests`: exit code 0.
- `app.main` demo run twice against a temporary SQLite file via
  `DATABASE_URL`; it created/reused demo data, ran the complete
  maintenance lifecycle and left equipment available. Temporary database
  removed; `data/` was not touched.

### 7.4 Test inventory

| Module | Tests |
|---|---:|
| `test_config` | 11 |
| `test_equipment_validator` | 20 |
| `test_equipment_repository` | 18 |
| `test_equipment_service` | 29 |
| `test_assignment_validator` | 29 |
| `test_assignment_repository` | 19 |
| `test_assignment_service` | 36 |
| `test_database` | 33 |
| `test_maintenance_validator` | 29 |
| `test_maintenance_repository` | 11 |
| `test_maintenance_service` | 37 |
| `test_maintenance_integration` | 3 |
| `test_migrations` | 9 |
| `test_postgres_integration` | 10 |
| **Total** | **294** |

---

## 8. Issues found and fixed during implementation

1. **Manual equipment workflow could forge or break `IN_REPAIR`.**
   `EquipmentService` allowed creating equipment as `IN_REPAIR` or freely
   changing/retiring it. Guards were added for create, update and
   deactivate, with dedicated tests.
2. **Technician reassignment timestamp could precede `started_at`.**
   The validator checked `assigned_at >= reported_at` but not the started
   work timeline after reassignment; fixed to reject such reassignments
   before any write, with tests.
3. **Active-maintenance conflict handling needed precision.** Added the
   partial unique index and `DuplicateActiveMaintenanceError`; the service
   translates only that conflict into `ValidationError`, leaving FK/CHECK
   failures as `DatabaseError`.
4. **History event order was ambiguous for equal timestamps.** Event lists
   now order by append ID, guaranteeing deterministic chronological append
   order.
5. **Migration default for legacy rows.** The `category` column is added
   with `NOT NULL DEFAULT 'CORRECTIVE'` so existing maintenance rows gain a
   valid category without rewriting data.

---

## 9. Git delivery

Branch `feature/phase-03-maintenance-management` was created from verified
Phase 02 baseline `c7d45ec` after fetching the remote. Changes were
committed as logical groups and pushed to the new remote branch without
force-push or history rewrite. Exact commit hashes and remote sync
evidence are recorded in `docs/PHASE_03_FINAL_AUDIT.md`.

---

## 10. Known limitations and follow-ups

- Migrated SQLite/PostgreSQL databases do not gain the new cross-field
  CHECK constraints on `maintenance_requests` (see §4.4); fresh schemas do.
- Manual `EquipmentService` status edits are read-then-write without a
  lock; workflow services are transaction/lock protected, but a future UI
  should route status changes through workflows only.
- Work records are stored as the current work fields on the request plus
  append-only events; there is no separate line-item parts/labour table.
- Requests/events have no application update/delete for events and no
  delete API; direct database access with elevated credentials is out of
  scope.
- No authentication/authorization, GUI, reporting dashboard, Redis or
  background scheduler was added in this phase.
- Future work: dedicated concurrent return test on PostgreSQL, CI service
  container for PostgreSQL, optional parts/labour detail table, and a
  user interface layer.
