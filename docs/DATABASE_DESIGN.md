# Database Design

**Milestone:** 02 — Equipment Assignment Management
**Production engine:** PostgreSQL (via `psycopg` 3)
**Development/test engine:** SQLite
**Schema definition:** `app/core/database.py` (SQLAlchemy Core `Table` objects)
**Migration:** `app/core/migrations.py` (additive upgrade from Phase 01)

## 1. Conventions

| Topic | Rule |
|---|---|
| Database URL | One SQLAlchemy URL from `DATABASE_URL` (or a SQLite fallback). Production with SQLite is rejected. |
| Timestamps | `DateTime` columns store UTC without a timezone. PostgreSQL sessions run with `SET TIME ZONE 'UTC'`; SQLite defaults such as `CURRENT_TIMESTAMP` are UTC too. |
| Business dates | `purchase_date`, `warranty_expiry`, `expected_return_date` are ISO text (`YYYY-MM-DD`), which sorts correctly on both engines. |
| Foreign keys | Always explicit, always `ON DELETE RESTRICT` so history can never dangle. |
| Fixed values | `CHECK (... IN (...))` constraints are generated from the domain enums in `app/models/` — the enums are the single source of truth. |
| Parameters | Repositories use SQLAlchemy expressions and bound parameters. No user value is concatenated into SQL. |
| Naming | Tables follow the milestone specification: `equipment` (singular), `departments`, `employees`, `assignments`, `maintenance_requests` (plural). |
| Model dates | Repositories convert database `datetime` values to `YYYY-MM-DD HH:MM:SS` strings for the dataclasses, so services and the future UI are driver-independent. |

## 2. Entity relationship diagram

```mermaid
erDiagram
    DEPARTMENTS ||--o{ EMPLOYEES : "has"
    EQUIPMENT ||--o{ ASSIGNMENTS : "was assigned via"
    EMPLOYEES ||--o{ ASSIGNMENTS : "received"
    EQUIPMENT ||--o{ MAINTENANCE_REQUESTS : "was repaired via"

    EQUIPMENT {
        INTEGER id PK
        TEXT asset_code UK
        TEXT name
        TEXT category
        TEXT brand
        TEXT model
        TEXT serial_number
        TEXT purchase_date
        REAL purchase_price
        TEXT warranty_expiry
        TEXT location
        TEXT status
        TIMESTAMP created_at
        TIMESTAMP updated_at
    }
    DEPARTMENTS {
        INTEGER id PK
        TEXT name UK
    }
    EMPLOYEES {
        INTEGER id PK
        TEXT employee_code UK
        TEXT full_name
        INTEGER department_id FK
        TEXT phone
    }
    ASSIGNMENTS {
        INTEGER id PK
        INTEGER equipment_id FK
        INTEGER employee_id FK
        TIMESTAMP assigned_at
        TIMESTAMP returned_at
        TEXT expected_return_date
        TEXT condition_at_delivery
        TEXT condition_at_return
        TEXT notes
        TEXT return_notes
    }
    MAINTENANCE_REQUESTS {
        INTEGER id PK
        INTEGER equipment_id FK
        TEXT description
        TEXT priority
        TEXT status
        TIMESTAMP reported_at
        TEXT repair_date
        TEXT repair_result
        REAL repair_cost
    }
```

## 3. Table: `equipment`

Every registered IT asset. This is the central table of the system.

| Column | Type | Constraints | Purpose |
|---|---|---|---|
| `id` | INTEGER | PRIMARY KEY | Technical identity. |
| `asset_code` | VARCHAR | NOT NULL, UNIQUE | Business key shown to users (e.g. `LT-0001`). |
| `name` | VARCHAR | NOT NULL | Human-friendly item name. |
| `category` | VARCHAR | NOT NULL, CHECK in the 7 category values | Fixed inventory category. |
| `brand` | VARCHAR | NULL allowed | Manufacturer. |
| `model` | VARCHAR | NULL allowed | Model designation. |
| `serial_number` | VARCHAR | NULL allowed | Individual device identifier. |
| `purchase_date` | VARCHAR | NOT NULL | Purchase date (`YYYY-MM-DD`). |
| `purchase_price` | FLOAT | CHECK `IS NULL OR >= 0` | Optional, never negative. |
| `warranty_expiry` | VARCHAR | NULL allowed | Warranty end date; validator enforces it is not before `purchase_date`. |
| `location` | VARCHAR | NULL allowed | Where the item physically is. |
| `status` | VARCHAR | NOT NULL, DEFAULT `IN_STOCK`, CHECK in 4 values | `IN_STOCK`, `ASSIGNED`, `IN_REPAIR`, `RETIRED`. |
| `created_at` | TIMESTAMP | NOT NULL, DEFAULT `now()` | Registering timestamp. |
| `updated_at` | TIMESTAMP | NOT NULL, DEFAULT `now()` | Refreshed by the repository UPDATE statement. |

## 4. Table: `departments`

| Column | Type | Constraints | Purpose |
|---|---|---|---|
| `id` | INTEGER | PRIMARY KEY | — |
| `name` | VARCHAR | NOT NULL, UNIQUE | Department name; duplicates would make reports misleading. |

## 5. Table: `employees`

| Column | Type | Constraints | Purpose |
|---|---|---|---|
| `id` | INTEGER | PRIMARY KEY | — |
| `employee_code` | VARCHAR | NOT NULL, UNIQUE | Business key (e.g. `EMP-0001`). |
| `full_name` | VARCHAR | NOT NULL | Person's name. |
| `phone` | VARCHAR | NULL allowed | Contact number. |
| `department_id` | INTEGER | NOT NULL, FK → `departments(id)` ON DELETE RESTRICT | Each employee belongs to exactly one department. |

**Missing department records are impossible:** the foreign key rejects an
unknown `department_id`, and `ON DELETE RESTRICT` blocks deleting a
department while employees belong to it.

## 6. Table: `assignments`

History of "which employee used which device, and when, and in what
condition".

| Column | Type | Constraints | Purpose |
|---|---|---|---|
| `id` | INTEGER | PRIMARY KEY | — |
| `equipment_id` | INTEGER | NOT NULL, FK → `equipment(id)` ON DELETE RESTRICT | The assigned device. |
| `employee_id` | INTEGER | NOT NULL, FK → `employees(id)` ON DELETE RESTRICT | The receiver. |
| `assigned_at` | TIMESTAMP | NOT NULL, DEFAULT `now()` | Start of the assignment. |
| `returned_at` | TIMESTAMP | NULL; CHECK `>= assigned_at` when set | Actual return; empty = currently out. |
| `expected_return_date` | VARCHAR(10) | NULL | Planned return date (`YYYY-MM-DD`); optional. |
| `condition_at_delivery` | VARCHAR(20) | NOT NULL, DEFAULT `GOOD`, CHECK in 5 values | Condition when handed over. |
| `condition_at_return` | VARCHAR(20) | NULL, CHECK in 5 values when set | Condition when returned. |
| `notes` | TEXT | NULL | Notes at delivery. |
| `return_notes` | TEXT | NULL | Notes at return. |

**Condition values:** `NEW`, `GOOD`, `FAIR`, `POOR`, `DAMAGED`.
`DEFAULT_DELIVERY_CONDITION = 'GOOD'` exists only to upgrade legacy rows;
new assignments must supply a condition through the validator.

### Status is calculated, not stored

There is no `status` column. `Assignment.get_status(today)` derives it:

| Condition | Status |
|---|---|
| `returned_at` is set | `RETURNED` |
| Not returned and `expected_return_date < today` | `OVERDUE` |
| Not returned, no expected date, or expected date is today/future | `ACTIVE` |

This design makes contradictory rows impossible: a returned assignment can
never be reported as active, and an open assignment becomes overdue
automatically as time passes.

### Rule: at most one open assignment per equipment

Implemented as a **partial unique index** — uniqueness applies only while
`returned_at` is NULL, so returned historical rows are never blocked:

```sql
CREATE UNIQUE INDEX uq_active_assignment_per_equipment
    ON assignments (equipment_id)
    WHERE returned_at IS NULL;
```

SQLite and PostgreSQL both support partial indexes.

### Rule: return cannot precede assignment

A table CHECK constraint (`returned_at IS NULL OR returned_at >=
assigned_at`) protects the date order even if a caller bypasses the
validator.

### Rule: history is never destroyed

Both foreign keys use `ON DELETE RESTRICT`. An item or employee that was
ever assigned cannot be hard-deleted. Equipment leaves inventory only via
`status = 'RETIRED'` (soft delete).

## 7. Table: `maintenance_requests` (schema only in Phase 02)

| Column | Type | Constraints | Purpose |
|---|---|---|---|
| `id` | INTEGER | PRIMARY KEY | — |
| `equipment_id` | INTEGER | NOT NULL, FK → `equipment(id)` ON DELETE RESTRICT | The ticket belongs to exactly one device. |
| `description` | TEXT | NOT NULL | What is broken / requested. |
| `priority` | VARCHAR | NOT NULL, DEFAULT `MEDIUM`, CHECK in 3 values | `LOW`, `MEDIUM`, `HIGH`. |
| `status` | VARCHAR | NOT NULL, DEFAULT `OPEN`, CHECK in 4 values | `OPEN`, `IN_PROGRESS`, `COMPLETED`, `CANCELLED`. |
| `reported_at` | TIMESTAMP | NOT NULL, DEFAULT `now()` | When the ticket was created. |
| `repair_date` | VARCHAR | NULL | When it was repaired. |
| `repair_result` | TEXT | NULL | Outcome description. |
| `repair_cost` | FLOAT | CHECK `IS NULL OR >= 0` | Optional cost. |

**Rule: one device, many tickets.** There is intentionally no uniqueness
constraint on `equipment_id` here.

## 8. Indexes

| Index | Table | Reason |
|---|---|---|
| implicit | `equipment(asset_code)`, `employees(employee_code)`, `departments(name)` | Created by the UNIQUE constraints. |
| `idx_equipment_status` | `equipment(status)` | Status filters are a common list operation. |
| `idx_equipment_category` | `equipment(category)` | Category filters. |
| `uq_active_assignment_per_equipment` | `assignments` | Partial unique index: one open assignment per item. |
| `idx_assignments_equipment` | `assignments(equipment_id)` | Equipment history lookup. |
| `idx_assignments_employee` | `assignments(employee_id)` | Employee history lookup (Phase 02). |
| `idx_assignments_expected_return` | `assignments(expected_return_date)` | Overdue report (Phase 02). |
| `idx_maintenance_equipment` | `maintenance_requests(equipment_id)` | Maintenance history lookup. |

## 9. Integrity rules and who enforces them

The database constraints and the service/validator checks deliberately
complement each other — defense in depth:

| Rule | Database enforcement | Service/validator enforcement |
|---|---|---|
| Unique asset code | UNIQUE constraint | Friendly pre-check in `create_equipment` / `update_equipment` |
| Unique employee code, department name | UNIQUE constraint | Translated to `DatabaseError` |
| `purchase_price >= 0` | CHECK constraint | `validate_equipment_data` |
| Missing required fields | NOT NULL | Validators |
| Fixed status/category/condition | CHECK constraints generated from enums | Validators |
| Date formats | — | Validators (`datetime.fromisoformat` / `strptime`) |
| Warranty after purchase | — | `validate_equipment_data` cross-field rule |
| Expected return not before assignment | — | `validate_new_assignment` |
| Return not before assignment | CHECK constraint | `validate_return_data` |
| Return condition valid | CHECK constraint | `validate_return_data` |
| FK targets exist | Foreign keys | Service existence checks |
| One open assignment per item | Partial unique index | Availability + open-assignment check inside a transaction |
| Assigned state consistency | — | Assignment service writes both tables in one transaction; equipment service refuses manual `ASSIGNED` changes |
| History cannot dangle | `ON DELETE RESTRICT` | No delete API for equipment/employees |
| Production uses PostgreSQL | — | `load_config()` raises `ConfigurationError` for SQLite in production |

## 10. Foreign-key and timezone connection details

SQLite foreign keys are a **per-connection** setting, not a stored
database property. `Database` installs a SQLAlchemy `connect` event that
runs:

```sql
PRAGMA foreign_keys = ON;
```

For PostgreSQL, the same mechanism pins each session to UTC:

```sql
SET TIME ZONE 'UTC';
```

This keeps `now()` defaults consistent with the naive-UTC timestamps that
the Python validators produce, regardless of the server's local timezone.

## 11. Transactions

Repositories accept an optional SQLAlchemy connection:

- without one, reads use a short connection and writes use their own
  transaction;
- with one, the caller owns the transaction.

The assignment workflows open `database.transaction()` and pass the same
connection to every repository call. `with_for_update()` locks the
equipment or assignment row on PostgreSQL. If any statement fails, the
whole block rolls back. See [ARCHITECTURE.md § 5](ARCHITECTURE.md#5-connection-and-transaction-ownership).

## 12. Migration from Phase 01

Phase 01 databases have an `assignments` table with only
`id, equipment_id, employee_id, assigned_at, returned_at, notes`.
`Database.initialize()` therefore:

1. runs `metadata.create_all()` (creates missing tables; leaves existing
   ones untouched);
2. calls `migrate_schema()`, which inspects `assignments` and adds only
   missing columns:
   - `expected_return_date VARCHAR(10)`
   - `condition_at_delivery VARCHAR(20) NOT NULL DEFAULT 'GOOD'`
   - `condition_at_return VARCHAR(20)`
   - `return_notes TEXT`
3. creates the two new indexes with `CREATE INDEX IF NOT EXISTS`.

Properties:

- **Additive:** no row is deleted or rewritten, no column dropped.
- **Idempotent:** a second run adds nothing.
- **Portable:** the same DDL works on SQLite and PostgreSQL.
- **Verified:** a copy of the real Phase 01 database was upgraded; the
  original file hash stayed unchanged.

### Rollback

The migration is forward-only by design. To roll back a development
database, restore the backup taken before the upgrade. For a database
without a backup, the added columns/indexes can be removed manually:

```sql
DROP INDEX IF EXISTS idx_assignments_expected_return;
DROP INDEX IF EXISTS idx_assignments_employee;
ALTER TABLE assignments DROP COLUMN return_notes;
ALTER TABLE assignments DROP COLUMN condition_at_return;
ALTER TABLE assignments DROP COLUMN condition_at_delivery;
ALTER TABLE assignments DROP COLUMN expected_return_date;
```

Dropping columns discards the Phase 02 data in them; history rows
themselves survive. On PostgreSQL, dropping the `condition_at_delivery`
default first may be required depending on the server version. Always
make a backup before manual rollback.

## 13. Known design simplifications

- Prices are stored as `FLOAT`/`REAL`. A production accounting system
  would use integer minor units (cents) to avoid floating-point rounding.
- Business dates are ISO text rather than SQL `DATE`, because the project
  already validates and displays them as text and both engines compare
  them correctly.
- The legacy migration adds columns but not the Phase 02 CHECK
  constraints to an already-existing SQLite table (SQLite cannot add
  table constraints with `ALTER TABLE`). The validator and service still
  enforce the rules; fresh databases get all constraints.
- Maintenance remains schema-only until its own phase.
- `assignments` has no update method for original facts (employee,
  equipment, delivery condition). Correcting history is intentionally not
  part of this phase; only return fields are writable.
