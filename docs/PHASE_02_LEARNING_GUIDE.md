# Phase 02 Learning Guide — Equipment Assignment Management

This guide explains Phase 02 as a learning story. It assumes you have read
the Phase 01 code or are comfortable with Python classes, functions,
dataclasses, dictionaries and basic SQL. Every important operation is
explained twice: first as a business rule, then as code.

---

## 1. What you will learn

By the end of this phase you should be able to explain:

1. Why an assignment needs both a **planned** return date and an
   **actual** return date.
2. Why `ACTIVE`, `OVERDUE` and `RETURNED` are **calculated**, not stored.
3. How a service coordinates several repository calls in one transaction.
4. How a database prevents two people from assigning the same laptop at
   the same time.
5. Why SQLAlchemy Core was introduced, and why the ORM was not.
6. How environment-based configuration keeps SQLite for tests and
   PostgreSQL for production.
7. How an existing Phase 01 database is upgraded without losing history.
8. How the tests prove each of these rules.

---

## 2. The problem: an assignment has a lifecycle

The system already knows what equipment exists. Phase 02 adds the question:

> Who currently has this equipment item, and what happened to it?

A useful assignment record must answer:

- Which equipment item? (`equipment_id`)
- Which employee? (`employee_id`)
- When was it handed over? (`assigned_at`)
- When should it come back? (`expected_return_date`)
- When did it actually come back? (`returned_at`)
- What condition was it in at delivery? (`condition_at_delivery`)
- What condition was it in at return? (`condition_at_return`)
- What notes were recorded at each step? (`notes`, `return_notes`)

The lifecycle looks like this:

```text
              assign                     return
IN_STOCK ───────────────▶ ASSIGNED ───────────────▶ IN_STOCK
                              │
                              │ expected date passes
                              ▼
                       status = OVERDUE
                       (equipment status stays ASSIGNED)
```

Two different "status" ideas exist, and keeping them separate is the key
design decision:

| Concept | Where it lives | Values |
|---|---|---|
| Equipment status | `equipment.status` column | `IN_STOCK`, `ASSIGNED`, `IN_REPAIR`, `RETIRED` |
| Assignment status | calculated from assignment dates | `ACTIVE`, `OVERDUE`, `RETURNED` |

An overdue item is still physically assigned, so `equipment.status`
remains `ASSIGNED`. The assignment's calculated status is `OVERDUE`.

---

## 3. Architecture in one picture

```text
UI / demo
   │  plain dict
   ▼
Service       ← business rules, transaction boundaries
   │
   ├──▶ Validator     ← pure input checks
   │
   └──▶ Repository    ← SQLAlchemy statements, row ↔ dataclass
             │
             ▼
        SQLite / PostgreSQL
```

Each layer has one job:

- **Validator:** "Is this dictionary acceptable? Give me normalized values."
- **Repository:** "Store or fetch rows. Do not decide business rules."
- **Service:** "Does this workflow make sense? Which records must change
  together?"
- **Model:** "What does an assignment look like? How is its status
  calculated?"

When you are asked "where is the rule that...?", the answer should be one
specific layer. Examples:

- "Expected return cannot be before assignment" → validator.
- "Retired equipment cannot be assigned" → assignment service.
- "One equipment item has at most one open assignment" → database partial
  unique index **and** service check.
- "Assignment and equipment status change together" → service transaction.

---

## 4. Data model: facts versus derived status

The `assignments` table stores facts:

```text
id | equipment_id | employee_id | assigned_at | returned_at |
expected_return_date | condition_at_delivery | condition_at_return |
notes | return_notes
```

It deliberately has **no** status column. The status is a method:

```python
def get_status(self, today=None):
    if self.returned_at is not None:
        return "RETURNED"

    reference_day = today if today is not None else date.today()
    if self.expected_return_date is not None:
        expected_day = date.fromisoformat(self.expected_return_date[:10])
        if expected_day < reference_day:
            return "OVERDUE"

    return "ACTIVE"
```

Why is this better than storing a status?

- A stored status can disagree with `returned_at` (for example, status
  `ACTIVE` while a return date exists).
- `OVERDUE` changes with time; a stored flag would need a scheduled job to
  update every row.
- Reports and history screens can ask for the status of any date by passing
  `today`, which is useful for testing.

**Boundary detail:** an item expected back *today* is still `ACTIVE`.
It becomes `OVERDUE` the next day. A returned item is never overdue, even
if it came back late.

The `AssignmentDetails` dataclass bundles the assignment with joined
display names:

```python
AssignmentDetails(
    assignment=...,
    asset_code="LT-0001",
    equipment_name="Dell Latitude 5440",
    employee_code="EMP-0001",
    employee_name="Jane Doe",
)
```

Its `status` property simply calls `assignment.get_status()`.

---

## 5. Database portability: why SQLAlchemy Core?

Phase 01 used Python's built-in `sqlite3`. That was perfect for a local
file database, but production needs PostgreSQL. Writing every query twice
would be error-prone.

**SQLAlchemy Core** is a SQL toolkit:

- table definitions are Python objects;
- queries are expressions such as
  `select(equipment).where(equipment.c.id == 1)`;
- values are always bound parameters;
- the same expressions compile to SQLite or PostgreSQL SQL.

The **ORM** (mapping classes to rows automatically) was not used because
the project already has dataclasses and repositories. Keeping them avoids
a large rewrite and keeps the flow visible:

```python
# Repository, simplified
row = connection.execute(
    select(equipment).where(equipment.c.id == equipment_id)
).mappings().first()
return _row_to_equipment(row)
```

A table is defined once:

```python
assignments = Table(
    "assignments",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("equipment_id", Integer,
           ForeignKey("equipment.id", ondelete="RESTRICT"), nullable=False),
    Column("assigned_at", DateTime, nullable=False,
           server_default=func.now()),
    Column("returned_at", DateTime, nullable=True),
    Column("expected_return_date", String(10), nullable=True),
    Column("condition_at_delivery", String(20), nullable=False,
           server_default="GOOD"),
    # ...
)
```

The partial unique index is the database-level duplicate protection:

```python
Index(
    "uq_active_assignment_per_equipment",
    assignments.c.equipment_id,
    unique=True,
    sqlite_where=assignments.c.returned_at.is_(None),
    postgresql_where=assignments.c.returned_at.is_(None),
)
```

It means: "for rows where `returned_at IS NULL`, `equipment_id` must be
unique." Historical returned rows are ignored, so an item can be assigned
again later.

---

## 6. Configuration: one code base, two databases

`app/core/config.py` resolves the database URL in this order:

1. `DATABASE_URL` — full SQLAlchemy URL (recommended, required in
   production).
2. `IT_ASSET_MANAGEMENT_DB` — Phase 01 SQLite path override.
3. Default SQLite file `data/it_asset_management.db`.

`APP_ENV` selects `development`, `testing` or `production`.

The important safety rule:

```python
if config.is_production and config.is_sqlite:
    raise ConfigurationError(
        "Production requires PostgreSQL. ..."
    )
```

This prevents the most common deployment mistake: production silently
writing to a local file. The error appears at startup, before any data is
touched.

Credentials are never hard-coded. A local `.env` file is supported, but
real environment variables win, and `.env` is in `.gitignore`. The
configuration object masks passwords when printed:

```python
AppConfig(environment='production',
          database_url='postgresql+psycopg://user:***@host/db')
```

---

## 7. Walkthrough: assigning equipment

### 7.1 The service entry point

```python
assignment = assignment_service.assign_equipment({
    "equipment_id": 1,
    "employee_id": 1,
    "condition_at_delivery": "GOOD",
    "expected_return_date": "2027-01-15",
    "notes": "Handed over at the IT desk",
})
```

### 7.2 Step 1 — validation

`validate_new_assignment`:

- rejects unknown fields and a caller-supplied `status`;
- requires positive integer IDs;
- requires a valid condition;
- defaults `assigned_at` to the current UTC time;
- parses `expected_return_date`;
- rejects an expected date before the assignment date;
- trims optional notes.

If anything is wrong, a `ValidationError` is raised **before** the
database is touched.

### 7.3 Step 2 — one transaction

```python
with self._database.transaction() as connection:
    ...
```

`Database.transaction()` uses SQLAlchemy's `engine.begin()`: commit if the
block finishes, rollback if any exception escapes. Every repository call
inside receives `connection=connection`, so they do not commit on their
own.

### 7.4 Step 3 — existence and availability

```python
employee = self._employees.get(employee_id, connection=connection)
if employee is None:
    raise NotFoundError(...)

equipment_item = self._equipment.get(
    equipment_id, connection=connection, for_update=True
)
self._check_equipment_is_available(equipment_item)
```

Only `IN_STOCK` passes. `RETIRED`, `IN_REPAIR` and `ASSIGNED` produce
specific messages.

`for_update=True` adds `FOR UPDATE` on PostgreSQL. It locks the equipment
row until the transaction ends, so a second transaction cannot read the
same row as available and then write a competing assignment.

### 7.5 Step 4 — duplicate check and insert

```python
active_assignment = self._assignments.get_active_for_equipment(
    equipment_item.id, connection=connection
)
if active_assignment is not None:
    raise ValidationError("... already assigned ...")

saved_assignment = self._assignments.add(
    new_assignment, connection=connection
)
```

The service check gives a friendly error. The partial unique index is the
final guarantee if two requests pass the check simultaneously. The
repository translates that `IntegrityError` into `DatabaseError`, and the
service turns it into a user-facing `ValidationError`.

### 7.6 Step 5 — update equipment in the same transaction

```python
updated_equipment = replace(
    equipment_item, status=EquipmentStatus.ASSIGNED.value
)
self._equipment.update(updated_equipment, connection=connection)
```

If this update fails, the transaction rolls back and the assignment insert
disappears. That is the whole point of passing one connection.

### 7.7 What the caller gets

The stored `Assignment` object, including the generated `id`. The
equipment in the database is now `ASSIGNED`.

---

## 8. Walkthrough: returning equipment

```python
returned = assignment_service.return_equipment(
    assignment.id,
    {
        "returned_at": "2027-01-10 16:30:00",
        "condition_at_return": "FAIR",
        "return_notes": "Small scratch on the lid",
    },
)
```

Inside one transaction:

1. Load the assignment with `for_update=True`.
2. If it is missing → `NotFoundError`.
3. If `returned_at` is already set → `ValidationError`.
4. Validate the return data; default the return time to UTC now; reject a
   return before the assignment started.
5. Load the equipment with a lock.
6. Verify the equipment is really `ASSIGNED`. If someone changed it
   manually, report the inconsistency instead of silently "fixing" it.
7. Update **only** `returned_at`, `condition_at_return`, `return_notes`.
8. Set equipment status back to `IN_STOCK`.
9. Commit.

Why only those columns? Because history means the original facts stay
true: who received the item, when, in what condition, and with what notes.
Rewriting them during a return would destroy the audit trail.

---

## 9. Walkthrough: history, employee view and overdue

### Equipment history

```python
for details in assignment_service.get_equipment_history(equipment_id):
    print(details.employee_code, details.assignment.assigned_at,
          details.assignment.returned_at, details.status)
```

The repository joins assignments, equipment and employees, orders by
`assigned_at DESC`, and returns `AssignmentDetails` objects. The service
first verifies that the equipment exists, so an unknown ID produces
`NotFoundError` rather than an empty list that hides a mistake.

### Employee history and current holdings

- `get_employee_history(employee_id)` → everything the employee ever
  received, newest first.
- `list_employee_active_assignments(employee_id)` → only what they hold
  now.

### Overdue report

```python
overdue = assignment_service.list_overdue_assignments(date(2027, 1, 20))
```

The query is:

```sql
SELECT ...
FROM assignments
JOIN equipment ...
JOIN employees ...
WHERE returned_at IS NULL
  AND expected_return_date IS NOT NULL
  AND expected_return_date < :today
```

The comparison is a string comparison on ISO dates (`YYYY-MM-DD`), which
is correct on SQLite and PostgreSQL. Passing `today` explicitly keeps
tests and reports deterministic.

---

## 10. Concurrency: how double assignment is prevented

Imagine two administrators click "Assign" for the same laptop at the same
moment. Three things cooperate:

1. **Row lock (PostgreSQL).** The first transaction locks the equipment
   row with `FOR UPDATE`. The second waits.
2. **Service check.** After the lock is released, the second transaction
   sees `equipment.status = ASSIGNED` and raises a friendly error.
3. **Partial unique index.** Even if a future code path skipped the check,
   the database refuses a second open assignment row.

SQLite does not support `FOR UPDATE`, but it serializes write transactions,
and the partial unique index still protects the data. The PostgreSQL
two-thread test in `tests/test_postgres_integration.py` verifies the exact
"one winner, one rejection" outcome when a server is available.

**Why not rely on the service check alone?** Two requests can both read
"available" before either writes. A check-then-act sequence is not atomic
without a lock or a constraint. The index makes correctness independent of
timing.

---

## 11. Transactions: why repositories accept a connection

A repository method that opens its own transaction is convenient:

```python
equipment_repository.add(item)   # commits immediately
```

But this would be wrong inside a workflow:

```python
assignment_repository.add(assignment)   # commits
equipment_repository.update(equipment)  # fails -> assignment already saved!
```

The base repository solves this:

```python
with self._write_connection(connection) as active_connection:
    ...
```

- `connection is None` → open a transaction and commit/rollback here.
- `connection is not None` → use the caller's transaction; do not commit.

The assignment service always passes a connection, so both writes share
one commit boundary. The tests simulate a failure in the second write and
assert that the first write is gone (`test_transaction_rollback_when_equipment_update_fails`).

---

## 12. Validation rules in plain language

A new assignment is rejected when:

- it is not a dictionary;
- it contains unknown fields (typos) or a `status` field;
- `equipment_id` or `employee_id` is missing, zero, negative, boolean or
  not numeric;
- `condition_at_delivery` is missing or not one of `NEW`, `GOOD`, `FAIR`,
  `POOR`, `DAMAGED`;
- `assigned_at` cannot be parsed as a date/time;
- `expected_return_date` is not `YYYY-MM-DD` or is before `assigned_at`.

A return is rejected when:

- it contains unknown fields or a `status` field;
- `condition_at_return` is missing or invalid;
- `returned_at` cannot be parsed;
- `returned_at` is before the assignment's `assigned_at`.

The database adds a second layer:

- `condition_at_delivery` and `condition_at_return` CHECK constraints;
- `returned_at >= assigned_at` CHECK constraint;
- foreign keys for equipment and employee;
- the partial unique index for open assignments.

**Why both layers?** Validators produce good error messages; constraints
protect the data even if a future script, import or direct SQL statement
bypasses the service.

---

## 13. Migration: upgrading a Phase 01 database

Phase 01's `assignments` table had six columns:
`id, equipment_id, employee_id, assigned_at, returned_at, notes`.

Phase 02 needs four more. Rebuilding the table would destroy history, so
`migrate_schema` is additive:

```text
inspect assignments
for each missing column:
    ALTER TABLE assignments ADD COLUMN ...
create two indexes if missing
```

`condition_at_delivery` is added as `NOT NULL DEFAULT 'GOOD'`, so existing
rows receive a sensible value without a manual data-fix step. The function
returns the names of the columns it added, which the demo prints.

The migration is idempotent: running it twice adds nothing the second
time. It was tested by:

1. building a Phase 01 schema with raw `sqlite3`;
2. inserting a department, employee, equipment item and assignment;
3. calling `Database.initialize()`;
4. checking the new columns, preserved data, second-run idempotence and
   indexes.

The real `data/it_asset_management.db` was not modified during this test;
a copy was upgraded and the original file hash stayed identical.

**Trade-off:** on an existing SQLite table, new CHECK constraints cannot
be added with `ALTER TABLE`. Fresh databases get them; upgraded databases
rely on service/validator checks for the new columns. This is documented
rather than hidden.

---

## 14. Tests: what they prove

Run all tests:

```powershell
python -m unittest discover -v
```

Expected local result: `Ran 181 tests ... OK (skipped=2)`.

The two skipped tests need a real PostgreSQL server:

```powershell
$env:TEST_POSTGRES_URL = "postgresql+psycopg://user:pass@localhost:5432/it_asset_management_test"
python -m unittest tests.test_postgres_integration -v
```

Important test groups:

| Group | Examples of what it proves |
|---|---|
| Database | Five tables, FK enforcement, CHECK constraints, partial unique index, rollback. |
| Assignment validator | Date rules, required conditions, ID checks, status rejection, UTC conversion. |
| Assignment repository | Insert/read, joined history, duplicate open row rejection, return updates preserve facts, rollback. |
| Assignment service | Availability, existence checks, duplicate prevention, return twice, overdue, histories, cross-service guards. |
| Migration | Phase 01 database upgrade, data preservation, idempotence, indexes. |
| Config | Environment resolution, production guard, password masking. |
| PostgreSQL integration | Real database + two-thread race (skipped locally). |

**How to read a test name:** `test_return_twice_is_rejected` tells you the
scenario and the expected outcome. The body shows the exact calls and
assertions.

---

## 15. Hands-on exercises

Use a temporary database so you never touch real data:

```powershell
$env:IT_ASSET_MANAGEMENT_DB = "$env:TEMP\phase02_exercise.db"
python -m app.main
```

### Exercise 1 — Successful assignment

1. Create a department and employee (the demo does this).
2. Create an `IN_STOCK` laptop.
3. Assign it with condition `GOOD` and an expected date next month.
4. Check the equipment status and the active assignment list.

Expected: assignment ID returned, equipment `ASSIGNED`, one active
assignment, status `ACTIVE`.

### Exercise 2 — Duplicate assignment

Try to assign the same laptop to another employee.

Expected: `ValidationError` mentioning that the equipment is already
assigned. No second assignment row exists.

### Exercise 3 — Return and reassign

1. Return the assignment with condition `FAIR`.
2. Assign the same laptop to another employee.

Expected: first assignment status `RETURNED`, equipment `IN_STOCK`, second
assignment `ACTIVE`, equipment history shows both rows newest first.

### Exercise 4 — Overdue calculation

1. Assign an item with `assigned_at="2020-01-01 09:00:00"` and
   `expected_return_date="2020-01-05"`.
2. Call `list_overdue_assignments(date(2020, 1, 10))`.

Expected: the assignment appears; its calculated status is `OVERDUE`.
Calling with `date(2020, 1, 5)` returns nothing because the item is due
that day, not late yet.

### Exercise 5 — Status consistency

1. Assign an item.
2. Try `equipment_service.deactivate_equipment(id)`.
3. Try `equipment_service.update_equipment(id, {"status": "IN_STOCK"})`.

Expected: both raise `ValidationError`; the item stays `ASSIGNED` until it
is returned.

### Exercise 6 — Read the rollback test

Open `tests/test_assignment_service.py` and find
`test_transaction_rollback_when_equipment_update_fails`. Explain in your
own words why the assignment insert disappears. Then explain what would
happen if `EquipmentRepository.update` committed its own transaction
internally.

---

## 16. Glossary

| Term | Meaning |
|---|---|
| **Assignment** | A historical record that an employee received an equipment item. |
| **Active** | Assignment open and not past its expected return date (or no expected date). |
| **Overdue** | Assignment open and the expected return date is before today. |
| **Returned** | Assignment with an actual return timestamp. |
| **Partial unique index** | A unique index that applies only to rows matching a condition (`returned_at IS NULL`). |
| **Transaction** | A group of database changes that commit together or roll back together. |
| **Row lock** | `SELECT ... FOR UPDATE`; prevents another transaction from changing the same row until commit/rollback. |
| **Repository** | Layer that stores/fetches rows and converts them to models. |
| **Service** | Layer that enforces business rules and coordinates repositories. |
| **Validator** | Pure function that checks and normalizes input. |
| **Soft delete** | Marking a row inactive (`RETIRED`) instead of deleting it. |
| **Migration** | A controlled schema change for an existing database. |

---

## 17. Presentation checklist

If you need to explain Phase 02 in a few minutes, cover:

1. The assignment lifecycle and the two status concepts.
2. Why status is derived, with the boundary rule for "due today".
3. The assign workflow: validate → transaction → existence → availability
   → duplicate check → insert → equipment update → commit.
4. The return workflow and why only return columns are updated.
5. The three duplicate protections: service check, row lock, partial unique
   index.
6. The equipment-service guards that keep `ASSIGNED` owned by the
   assignment workflow.
7. SQLAlchemy Core for portability; why no ORM.
8. Environment configuration and the production SQLite guard.
9. The additive migration and how it was verified.
10. Test results, including the honest PostgreSQL limitation.

A good final sentence: **"The database stores facts; the application
derives status from those facts, and transactions keep the facts
consistent."**
