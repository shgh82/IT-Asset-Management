# Phase 03 Learning Guide — Maintenance Management

This guide explains Phase 03 through the same layered architecture used in
Phases 01 and 02: **models → repositories → validators → services**, backed
by SQLAlchemy Core tables and explicit transactions. It assumes you have
read the Phase 01/02 code or are comfortable with Python dataclasses,
dictionaries, enums and basic SQL.

---

## 1. What you will learn

By the end of this phase you should be able to explain:

1. Why a maintenance request has a strict lifecycle and why only explicit
   transitions are allowed.
2. Why equipment under maintenance is `IN_REPAIR` and cannot be assigned.
3. Why assigned equipment cannot enter maintenance until it is returned.
4. How a single transaction keeps the request, its history event and the
   equipment status consistent.
5. How locking and a partial unique index make concurrent workflows safe.
6. How technician assignment, reassignment and work records are preserved
   in append-only history.
7. How diagnosis, work performed, cost, times and calculated duration fit
   together.
8. How history is queried by equipment, date range, status, priority,
   category and technician.
9. How an existing Phase 01/02 database is upgraded without losing data.
10. What the SQLite and PostgreSQL tests prove.

---

## 2. The problem: a repair is a controlled process

A real IT repair is not just a description and a status. The organisation
needs to know:

- **what** equipment is broken and **when** it was reported;
- **who** reported it and **how urgent** it is;
- **who** is working on it, including **previous technicians** after a
  reassignment;
- **when** work started, what was diagnosed/performed, **how long** it took
  and **how much** it cost;
- **how** it ended — completed with a result or cancelled with a reason;
- that the inventory status was correct the whole time.

Phase 03 adds these capabilities without replacing the existing layers or
duplicating the Phase 02 assignment workflows.

---

## 3. Architecture at a glance

```
Caller (demo / future UI)
        │  plain dicts and IDs
        ▼
MaintenanceService           business rules + transaction boundary
   ├── maintenance_validator pure input checks (no database)
   ├── MaintenanceRepository  SQL rows for requests and events
   ├── EquipmentRepository    reads/locks equipment, updates status
   ├── EmployeeRepository     verifies requester/technician exist
   └── AssignmentRepository   checks for active assignments
        │
        ▼
SQLAlchemy Core tables (SQLite dev/tests, PostgreSQL production)
```

| File | Responsibility |
|---|---|
| `app/models/maintenance.py` | `MaintenanceRequest`, `MaintenanceEvent`, `MaintenanceDetails`, enums, transition graph, `reference`, `duration_minutes` |
| `app/validators/maintenance_validator.py` | Pure validation and normalization of create/update/assign/start/work/complete/cancel inputs and history filters |
| `app/repositories/maintenance_repository.py` | CRUD for requests, append-only events, joined details, filtered history |
| `app/services/maintenance_service.py` | Workflow rules, cross-table transactions, row locks, error translation |
| `app/core/database.py` | `maintenance_requests` and `maintenance_events` tables, CHECK constraints, indexes |
| `app/core/migrations.py` | Additive upgrade of Phase 01/02 databases |
| `app/core/exceptions.py` | `DuplicateActiveMaintenanceError` for precise database conflict translation |
| `app/services/equipment_service.py` | Rejects manual creation/editing/retirement of workflow-managed `IN_REPAIR` state |

The rules of the architecture stay the same:

- Repositories store and retrieve rows; they do not decide whether a
  workflow step is allowed.
- Validators are pure functions; they never touch the database.
- The service coordinates the steps and decides when a transaction starts
  and ends.
- Domain models are dataclasses; the SQLAlchemy ORM is intentionally not
  used.

---

## 4. Data model

### 4.1 Two tables, two jobs

**`maintenance_requests`** stores the current state of each request:

- identity and ownership: `id`, `equipment_id`,
  `requested_by_employee_id`, `assigned_technician_id`;
- classification: `description`, `category`, `priority`, `status`;
- timestamps: `reported_at`, `technician_assigned_at`, `started_at`,
  `completed_at`, `cancelled_at`;
- work details: `diagnosis`, `work_performed`, `repair_date`,
  `repair_result`, `repair_cost`;
- free request notes: `notes`.

**`maintenance_events`** stores what happened, in order:

- `maintenance_request_id`, `event_type`, `occurred_at`;
- optional `from_status`, `to_status`, `technician_id`, `notes`.

Events are append-only. The repository offers `add_event` and
`list_events` but no update or delete method. Every workflow step writes
its event inside the same transaction as the request/equipment change, so
history cannot silently diverge from the row.

### 4.2 Enum values

Phase 01 already defined:

- status: `OPEN`, `IN_PROGRESS`, `COMPLETED`, `CANCELLED`;
- priority: `LOW`, `MEDIUM`, `HIGH`.

Phase 03 adds:

- category: `PREVENTIVE`, `CORRECTIVE`, `EMERGENCY`, `INSPECTION`;
- event types: `CREATED`, `UPDATED`, `TECHNICIAN_ASSIGNED`,
  `TECHNICIAN_REASSIGNED`, `STARTED`, `WORK_RECORDED`, `COMPLETED`,
  `CANCELLED`.

The enums are the single source of truth: the database CHECK constraints
and validators are generated/derived from the same values.

### 4.3 Status is controlled, duration is calculated

`MaintenanceRequest.status` is stored because it is part of the lifecycle
state, but callers can never set it directly. It changes only through the
service methods.

`duration_minutes` is a **computed property**:

```python
seconds = (completed_at - started_at).total_seconds()
return int(seconds // 60)
```

It is `None` until both timestamps exist. Storing a separate duration
column would create a second fact that could disagree with the timestamps.

`reference` formats the primary key as `MR-000001` for display; it is not
stored as another unique column.

---

## 5. The lifecycle graph

```python
ALLOWED_MAINTENANCE_TRANSITIONS = {
    "OPEN":        ("IN_PROGRESS", "CANCELLED"),
    "IN_PROGRESS": ("COMPLETED", "CANCELLED"),
    "COMPLETED":   (),
    "CANCELLED":   (),
}
```

`COMPLETED` and `CANCELLED` are terminal. The service checks
`request.can_transition_to(target)` before every change and reports the
allowed next statuses in the error message.

The workflow methods are deliberately narrow:

| Method | Allowed starting state | Effect |
|---|---|---|
| `create_maintenance_request` | — | inserts `OPEN`, event `CREATED`, equipment → `IN_REPAIR` |
| `update_maintenance_request` | `OPEN` | edits descriptive fields, event `UPDATED` |
| `assign_technician` / `reassign_technician` | `OPEN` or `IN_PROGRESS` | stores current technician/timestamp, event `TECHNICIAN_ASSIGNED` or `TECHNICIAN_REASSIGNED` |
| `start_maintenance` | `OPEN` with technician | status `IN_PROGRESS`, `started_at`, event `STARTED` |
| `record_work` | `IN_PROGRESS` | updates diagnosis/work/cost/result fields, event `WORK_RECORDED` |
| `complete_maintenance` | `IN_PROGRESS` | status `COMPLETED`, completion fields, event `COMPLETED`, equipment → `IN_STOCK` |
| `cancel_maintenance` | `OPEN` or `IN_PROGRESS` | status `CANCELLED`, `cancelled_at`, event `CANCELLED`, equipment → `IN_STOCK` |

There is no `set_status` method. The database cannot receive an arbitrary
status through the service API.

### Where do notes go?

- Request `notes` are created with the request and can be edited only
  while the request is `OPEN`.
- Notes supplied to workflow actions (`assign_technician`, `start_maintenance`,
  `record_work`, `complete_maintenance`, `cancel_maintenance`) are stored
  on that step's **history event**, so earlier commentary is never
  overwritten.

---

## 6. Validation rules in plain language

The validator (`app/validators/maintenance_validator.py`) checks input
values and rejects unknown fields, so typos do not silently disappear.

### Create request

- required: positive `equipment_id`, non-blank `description`;
- `category` defaults to `CORRECTIVE`; `priority` defaults to `MEDIUM`;
- `reported_at` defaults to current UTC time; timezone-aware inputs are
  converted to naive UTC, stored as `YYYY-MM-DD HH:MM:SS`;
- optional `requested_by_employee_id` (blank becomes `None`);
- optional `notes` (trimmed; blank becomes `None`);
- a caller-supplied `status` is rejected with a clear explanation.

### Edit request

Only `OPEN` requests can be edited. Allowed fields: `description`,
`category`, `priority`, `requested_by_employee_id`, `notes`. At least one
field must be supplied. Equipment, timestamps and status are not editable.

### Technician assignment

- `technician_id` is required and positive;
- `assigned_at` defaults to current UTC time and cannot precede
  `reported_at`;
- when the request has already started (`IN_PROGRESS`), `assigned_at`
  cannot precede `started_at` — this keeps the timeline truthful after a
  mid-work reassignment;
- assigning the technician already on the request is rejected; the service
  records a reassignment when a different technician replaces the old one.

### Start work

`started_at` defaults to current UTC time and cannot precede `reported_at`.
The service also requires an assigned technician before starting.

### Work record

While `IN_PROGRESS`, at least one **real work field** is required:
`diagnosis`, `work_performed`, `repair_cost`, `repair_result` or
`repair_date`. A `notes` field alone is commentary and is rejected.
`repair_cost` must be a finite, non-negative number (booleans and
`NaN`/infinity are rejected).

### Complete

- `completed_at` cannot precede `started_at`;
- `repair_result` is required in the merged record: it can be supplied at
  completion or recorded earlier during `record_work`;
- earlier diagnosis/work/cost details are preserved and completion can
  merge new values;
- if `repair_date` is omitted everywhere, it defaults to the calendar date
  of `completed_at`;
- completion sets equipment back to `IN_STOCK`.

### Cancel

`cancelled_at` cannot precede `reported_at`, and if work had started it
cannot precede `started_at`. Cancellation preserves all existing work
details and event history while freeing the equipment.

### History filters

`validate_history_filters` accepts only known keys:

`equipment_id`, `status`, `priority`, `category`, `technician_id`,
`requested_by_employee_id`, `date_from`, `date_to`.

- `date_from` / `date_to` are calendar dates (`YYYY-MM-DD`) applied
  inclusively to `reported_at`;
- `date_from > date_to` is rejected;
- enum filters are validated against the same enums as the schema.

---

## 7. Walkthrough: creating a request

`MaintenanceService.create_maintenance_request(data)`:

1. `validate_new_maintenance_request(data)` checks and normalizes input
   before touching the database.
2. One transaction is opened.
3. The equipment row is loaded with `for_update=True`. On PostgreSQL this
   locks the row until commit, serializing competing workflows for the
   same device.
4. The optional requesting employee is verified; missing employee raises
   `NotFoundError`.
5. `_check_equipment_can_enter_maintenance` rejects:
   - `RETIRED` equipment;
   - `ASSIGNED` equipment;
   - equipment with any active assignment record (even if its status was
     corrupted to `IN_STOCK`);
   - `IN_REPAIR` equipment;
   - any other status than `IN_STOCK`.
6. The service checks for an existing `OPEN`/`IN_PROGRESS` request.
7. The request is inserted with status `OPEN`.
8. A `CREATED` event is appended at `reported_at`.
9. Equipment is updated to `IN_REPAIR`.
10. The transaction commits. If any step fails, all writes roll back.

Even if two requests race past the application checks, the partial unique
index `uq_active_maintenance_per_equipment` allows only one active request
per equipment item. The repository translates **only** that index
violation into `DuplicateActiveMaintenanceError`; the service turns it
into `ValidationError`. Foreign-key or CHECK failures remain ordinary
`DatabaseError` values.

---

## 8. Walkthrough: technician assignment and reassignment

`assign_technician(request_id, data)`:

1. Lock the request row.
2. Reject terminal requests.
3. Validate the technician payload against the request's timestamps.
4. Look up the technician employee; missing technician raises
   `NotFoundError`.
5. Reject if the same technician is already assigned.
6. Choose `TECHNICIAN_ASSIGNED` (first assignment) or
   `TECHNICIAN_REASSIGNED`.
7. Update the current technician fields on the request row.
8. Append the event with the new technician and notes/timestamp.
9. Commit.

The request row keeps only the *current* technician, while the event table
keeps every previous assignment. `reassign_technician` is an explicit
alias for readability.

---

## 9. Walkthrough: start, work and completion

### Start

- Lock request, ensure `OPEN → IN_PROGRESS` is legal.
- Require a technician.
- Validate `started_at`.
- Lock equipment and verify it is `IN_REPAIR` and still has no active
  assignment. If the equipment state is inconsistent, the transaction is
  refused rather than making the inconsistency worse.
- Store `IN_PROGRESS`, `started_at`, and the `STARTED` event.

### Record work

- Only `IN_PROGRESS` requests.
- Validate the work fields.
- Update the current work fields and append a `WORK_RECORDED` event.
- No equipment status change is needed.

### Complete

- Lock request and verify `IN_PROGRESS → COMPLETED`.
- Validate completion data **before** applying writes, merging existing
  work fields with the completion payload.
- Lock equipment and verify `IN_REPAIR` plus no active assignment.
- Update request with `COMPLETED` and completion fields.
- Append the `COMPLETED` event.
- Set equipment back to `IN_STOCK`.
- Commit all three writes together.

A completion failure (for example a missing `repair_result`) leaves the
request `IN_PROGRESS`, equipment `IN_REPAIR` and history unchanged.

---

## 10. Walkthrough: cancellation

`cancel_maintenance` works from either `OPEN` or `IN_PROGRESS`:

- lock request, check transition to `CANCELLED`;
- validate `cancelled_at` and optional event notes;
- lock equipment and verify it is under maintenance and not assigned;
- set status `CANCELLED`, store `cancelled_at`;
- append a `CANCELLED` event (recording the previous status);
- set equipment `IN_STOCK`;
- commit.

After completion or cancellation, the equipment can be assigned or enter a
new maintenance cycle. Old requests stay terminal and remain in history.

---

## 11. History queries

`MaintenanceRepository.list_details(filters)` builds one joined query
returning `MaintenanceDetails`: the request plus `asset_code`,
`equipment_name`, requester and technician code/name. Results are ordered
newest first (`reported_at DESC, id DESC`).

Supported filters:

- `equipment_id` — complete history of one asset;
- `status`, `priority`, `category`;
- `date_from` / `date_to` — inclusive bounds on `reported_at`, implemented
  as `>= start of date_from` and `< start of day after date_to`;
- `requested_by_employee_id`;
- `technician_id` — matches requests currently assigned to the technician
  **or** any request with an event involving that technician. This is why
  a technician still sees a request after it was reassigned away.

Convenience service methods wrap these filters:
`get_equipment_maintenance_history`, `get_technician_maintenance_history`,
`list_maintenance_history(filters=None, **criteria)`.

Events are ordered by ascending primary key (`id`), i.e. append order.
Using `id` instead of `occurred_at` avoids ambiguity when two events share
the same timestamp (for example a creation and immediate assignment in a
script or test).

---

## 12. Phase 02 integration and concurrency

The two modules share `equipment.status`:

- **Under maintenance → cannot be assigned.** `AssignmentService` already
  requires `IN_STOCK`; maintenance sets `IN_REPAIR`, so assignment is
  rejected. It also rejects missing/retired/assigned equipment.
- **Actively assigned → cannot enter maintenance.** The maintenance service
  checks equipment status *and* asks `AssignmentRepository` for an active
  assignment, so even corrupted status cannot bypass the rule.
- **History preserved.** Returning an assignment never deletes its row;
  completing/cancelling maintenance never deletes request/event rows.
- **Consistent freeing.** Completion and cancellation set the equipment to
  `IN_STOCK` in the same transaction as the request update.
- **Manual status guards.** `EquipmentService` refuses to create `IN_REPAIR`
  or `ASSIGNED` items, refuses to set `IN_REPAIR`/`ASSIGNED` manually, and
  refuses to retire or change status out of `IN_REPAIR` or `ASSIGNED`.
  Metadata edits (e.g. location) remain allowed.

### Concurrency on PostgreSQL

- `create_maintenance_request` locks the equipment row `FOR UPDATE`. Two
  concurrent creates serialize; the second sees `IN_REPAIR` / active
  request and is rejected. The partial unique index is the final guard.
- `AssignmentService.assign_equipment` locks the same equipment row first,
  so an assign-vs-maintenance race has exactly one winner.
- Completion, cancellation, start, edit, technician changes and work
  records lock the request row `FOR UPDATE`; a concurrent
  complete-vs-cancel race serializes and exactly one terminal transition
  wins.
- Repositories accept the service's connection, so locks and writes stay in
  one transaction (`app/repositories/base.py`).

The SQLite tests cover the same business rules sequentially. Real
row-locking behavior is verified only on PostgreSQL, which is why the
PostgreSQL integration tests exist.

---

## 13. Database schema and migration

Fresh databases created by `metadata.create_all()` contain six tables:
`equipment`, `departments`, `employees`, `assignments`,
`maintenance_requests`, `maintenance_events`.

The fresh `maintenance_requests` table includes CHECK constraints for:

- enum values (`category`, `priority`, `status`);
- non-negative `repair_cost`;
- completion requires a start and `completed_at >= started_at`;
- cancellation cannot precede `reported_at`;
- technician timestamp requires a technician and cannot precede
  `reported_at`;
- work cannot start before `reported_at`, started work requires a
  technician, and cancellation after start cannot precede `started_at`;
- status/timestamp consistency for `OPEN`, `IN_PROGRESS`, `COMPLETED`,
  `CANCELLED` (e.g. `COMPLETED` requires start, completion, repair result
  and technician; `CANCELLED` requires `cancelled_at` and no
  `completed_at`).

`maintenance_events` has CHECK constraints for `event_type`, `from_status`
and `to_status`, foreign keys with `ON DELETE RESTRICT`, and indexes on
request, technician and timestamp.

### Upgrading a Phase 01/02 database

`Database.initialize()` runs `metadata.create_all()` then
`migrate_schema()`:

1. Missing `maintenance_events` table and indexes are created.
2. Missing columns are added to `maintenance_requests`:
   `category` (with `DEFAULT 'CORRECTIVE'`), `requested_by_employee_id`
   and `assigned_technician_id` (FKs), `technician_assigned_at`,
   `started_at`, `completed_at`, `cancelled_at`, `diagnosis`,
   `work_performed`, `notes`.
3. Eight maintenance indexes are ensured, including the partial unique
   index `uq_active_maintenance_per_equipment` on
   `equipment_id WHERE status IN ('OPEN', 'IN_PROGRESS')`.

Migration is additive and idempotent. Existing rows keep their values;
legacy rows get category `CORRECTIVE` via the column default. The
migration returns the list of columns actually added; a second call
returns `[]`.

**Limitation:** SQLite (and the portable `ALTER TABLE ADD COLUMN`
approach) cannot add new CHECK constraints to an existing table. Upgraded
databases get all columns, foreign keys, indexes and the partial unique
index, and validators/services still enforce every rule, but the new
status/timestamp CHECK constraints are present only on freshly created
schemas. This is verified and documented rather than hidden.

---

## 14. Tests: what they prove

Final suite: **294 tests**. Without `TEST_POSTGRES_URL`: 294 discovered,
284 passed, 10 skipped (all PostgreSQL tests). With a disposable
PostgreSQL 17.11 instance: **294 passed, 0 failed, 0 skipped**.

| Group | Tests |
|---|---:|
| Configuration | 11 |
| Equipment validator/repository/service | 20 / 18 / 29 |
| Assignment validator/repository/service | 29 / 19 / 36 |
| Database schema, constraints, indexes, rollback | 33 |
| Maintenance validator/repository/service | 29 / 11 / 37 |
| Maintenance Phase 02 integration | 3 |
| Migrations (SQLite legacy Phase 01/02) | 9 |
| PostgreSQL integration (assignment, maintenance, concurrency, legacy migration) | 10 |
| **Total** | **294** |

The maintenance tests cover:

- enum/default/transition graph and duration calculation;
- create/update validation rules and timestamp normalization;
- create success with event + equipment `IN_REPAIR`;
- unknown equipment/requester/technician errors;
- retired, assigned, active-assignment and in-repair rejection;
- duplicate active request rejection and precise translation of the
  partial-index conflict;
- rollback when equipment update fails mid-transaction;
- update only while `OPEN`, with event history;
- technician assignment/reassignment history and same-technician
  rejection;
- start requirements, work recording only while `IN_PROGRESS`,
  completion merging earlier work, result requirement, default repair
  date, duration;
- cancellation from `OPEN` and `IN_PROGRESS`, validation and rollback;
- new cycles allowed after completion/cancellation;
- history filters, joined details, technician history after reassignment;
- fresh schema constraints/foreign keys/indexes;
- additive SQLite migration and legacy Phase 02 database upgrade;
- PostgreSQL full lifecycle, cross-module assignment rules, precise
  error translation, concurrent create, concurrent assignment vs
  maintenance create, concurrent complete vs cancel, and PostgreSQL
  legacy schema migration.

---

## 15. Design notes and limitations

- A request stores one current set of work fields plus an append-only
  event log. Multiple `record_work` calls overwrite the current
  diagnosis/work/cost fields but each call leaves a dated event; there is
  no separate line-item work table.
- Action notes live on events, not on the request row; only request
  `notes` are editable while `OPEN`.
- Migrated databases do not receive new CHECK constraints (see §13); the
  partial unique index and FKs are added.
- `EquipmentService` manual status checks are read-then-write and are not
  wrapped in a transaction with a row lock; concurrent manual metadata
  edits could still race with workflow updates outside the service
  workflows. The maintenance and assignment services themselves use
  transactions and locks.
- There is no authentication/authorization layer and no GUI, API server,
  Redis or background scheduler in this phase.
- Database credentials remain environment-based; production rejects
  unsupported/non-PostgreSQL backends via `app/core/config.py`.

---

## 16. Hands-on exercises

1. Create a request for an `IN_STOCK` monitor and print the returned
   request, its event list and equipment status.
2. Try to create a second request for the same equipment. Explain which
   service check rejects it and which database index backs it up.
3. Assign technician A, start work, reassign to technician B, complete.
   Query history for both technicians and explain why both see the
   request.
4. Record a work result without `repair_result`, then try to complete with
   no result. Confirm nothing changed.
5. Record `repair_result` during work, then complete with only
   `completed_at`. Inspect `duration_minutes` and `repair_date`.
6. Cancel an `OPEN` request and confirm the equipment returns to
   `IN_STOCK` while the request stays in history.
7. Assign an item to an employee, then attempt maintenance. Return it and
   try again. Confirm assignment history survived.
8. Run the legacy migration tests and inspect which columns/indexes were
   added and why CHECK constraints are absent on migrated SQLite tables.
9. Start two threads that create the same equipment's maintenance request
   on PostgreSQL. Confirm exactly one succeeds and one is rejected.

---

## 17. Glossary and checklist

- **Active request** — status `OPEN` or `IN_PROGRESS`; at most one per
  equipment item.
- **Terminal request** — `COMPLETED` or `CANCELLED`; never changes again.
- **Workflow-managed state** — `ASSIGNED` (assignment workflow) or
  `IN_REPAIR` (maintenance workflow); not directly creatable/editable by
  equipment CRUD.
- **Append-only** — rows are only inserted and read; no update/delete
  repository method.
- **Partial unique index** — uniqueness over only the rows matching a
  condition (`status IN ('OPEN','IN_PROGRESS')`).
- **Row lock** — `SELECT ... FOR UPDATE` on PostgreSQL held until
  transaction end.

Checklist before presenting Phase 03:

- [ ] Can you draw the lifecycle graph from memory?
- [ ] Can you explain why equipment becomes `IN_REPAIR` inside the create
      transaction?
- [ ] Can you trace a complete request through validation, service,
      repository, database constraints and event history?
- [ ] Can you explain how the concurrent create and complete-vs-cancel
      tests work?
- [ ] Can you describe the additive migration and its CHECK-constraint
      limitation?
- [ ] Can you run both the SQLite suite and the PostgreSQL suite and read
      the summary counts?
