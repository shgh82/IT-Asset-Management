# Database Design

**Milestone:** 01 — Core Foundation and Asset Management
**Database engine:** SQLite (file-based, standard library `sqlite3`)
**Schema location:** `app/core/database.py` (`SCHEMA_SQL`)

## 1. Conventions

| Topic | Rule |
|---|---|
| Timestamps | All timestamp columns are `TEXT` in the format `YYYY-MM-DD HH:MM:SS`, UTC, produced by SQLite's `datetime('now')`. |
| Foreign keys | Defined explicitly, always with `ON DELETE RESTRICT` so that history can never dangle. Enforcement is switched ON per connection (see § 6). |
| Fixed values | `CHECK (... IN (...))` constraints are generated in Python from the domain enums in `app/models/` — the enums are the single source of truth. |
| Parameters | Every query binds values with `?` placeholders. No value is ever concatenated into SQL. |
| Naming | Table names follow the milestone specification: `equipment` (singular), `departments`, `employees`, `assignments`, `maintenance_requests` (plural). |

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
        TEXT created_at
        TEXT updated_at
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
        TEXT assigned_at
        TEXT returned_at
        TEXT notes
    }
    MAINTENANCE_REQUESTS {
        INTEGER id PK
        INTEGER equipment_id FK
        TEXT description
        TEXT priority
        TEXT status
        TEXT reported_at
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
| `asset_code` | TEXT | NOT NULL, UNIQUE | Business key shown to users (e.g. `LT-0001`). Unique because reports and labels rely on it. |
| `name` | TEXT | NOT NULL | Human-friendly item name. |
| `category` | TEXT | NOT NULL, CHECK in the 7 category values | Fixed inventory category (LAPTOP, DESKTOP, MONITOR, PRINTER, NETWORK_DEVICE, PERIPHERAL, OTHER). |
| `brand` | TEXT | NULL allowed | Manufacturer. |
| `model` | TEXT | NULL allowed | Model designation. |
| `serial_number` | TEXT | NULL allowed | Individual device identifier (when known). |
| `purchase_date` | TEXT | NOT NULL | Purchase date in `YYYY-MM-DD` format, required by the schema and validated in the validator. |
| `purchase_price` | REAL | CHECK `IS NULL OR >= 0` | Optional; may be unknown, but never negative. |
| `warranty_expiry` | TEXT | NULL allowed | Date the warranty ends; validator enforces it is not before `purchase_date`. |
| `location` | TEXT | NULL allowed | Where the item physically is. |
| `status` | TEXT | NOT NULL, DEFAULT `IN_STOCK`, CHECK in 4 values | Lifecycle state: `IN_STOCK`, `ASSIGNED`, `IN_REPAIR`, `RETIRED`. |
| `created_at` | TEXT | NOT NULL, DEFAULT `datetime('now')` | Registering timestamp. |
| `updated_at` | TEXT | NOT NULL, DEFAULT `datetime('now')` | Refreshed by the repository UPDATE statement. |

## 4. Table: `departments`

| Column | Type | Constraints | Purpose |
|---|---|---|---|
| `id` | INTEGER | PRIMARY KEY | — |
| `name` | TEXT | NOT NULL, UNIQUE | Department name; duplicates would make reports misleading. |

## 5. Table: `employees`

| Column | Type | Constraints | Purpose |
|---|---|---|---|
| `id` | INTEGER | PRIMARY KEY | — |
| `employee_code` | TEXT | NOT NULL, UNIQUE | Business key (e.g. `EMP-0001`). |
| `full_name` | TEXT | NOT NULL | Person's name. |
| `phone` | TEXT | NULL allowed | Contact number. |
| `department_id` | INTEGER | NOT NULL, FK → `departments(id)` ON DELETE RESTRICT | Each employee belongs to exactly one mandatory department. |

**Missing department records are impossible:** the foreign key rejects an
unknown `department_id` on insert, and `ON DELETE RESTRICT` blocks deleting
a department while employees still belong to it.

## 6. Table: `assignments` (schema only in Milestone 01)

History of "which employee used which device, and when".

| Column | Type | Constraints | Purpose |
|---|---|---|---|
| `id` | INTEGER | PRIMARY KEY | — |
| `equipment_id` | INTEGER | NOT NULL, FK → `equipment(id)` ON DELETE RESTRICT | The assigned device. |
| `employee_id` | INTEGER | NOT NULL, FK → `employees(id)` ON DELETE RESTRICT | The receiver. |
| `assigned_at` | TEXT | NOT NULL, DEFAULT `datetime('now')` | Start of the assignment. |
| `returned_at` | TEXT | NULL | Set when the device comes back; empty = currently assigned. |
| `notes` | TEXT | NULL | Free text. |

**Rule: an item has at most ONE open assignment.** Implemented as a *partial
unique index* — uniqueness applies only while `returned_at` is NULL, so
returned (historical) assignment rows are never blocked:

```sql
CREATE UNIQUE INDEX uq_active_assignment_per_equipment
    ON assignments (equipment_id) WHERE returned_at IS NULL;
```

**Rule: history is never destroyed.** Because both foreign keys are
`ON DELETE RESTRICT`, a device that ever was assigned or repaired cannot be
hard-deleted. Equipment leaves the inventory only via `status = 'RETIRED'`
(soft delete) — the service layer offers deactivation, not deletion.

## 7. Table: `maintenance_requests` (schema only in Milestone 01)

| Column | Type | Constraints | Purpose |
|---|---|---|---|
| `id` | INTEGER | PRIMARY KEY | — |
| `equipment_id` | INTEGER | NOT NULL, FK → `equipment(id)` ON DELETE RESTRICT | The ticket belongs to exactly one existing device. |
| `description` | TEXT | NOT NULL | What is broken / requested. |
| `priority` | TEXT | NOT NULL, DEFAULT `MEDIUM`, CHECK in 3 values | `LOW`, `MEDIUM`, `HIGH`. |
| `status` | TEXT | NOT NULL, DEFAULT `OPEN`, CHECK in 4 values | `OPEN`, `IN_PROGRESS`, `COMPLETED`, `CANCELLED`. |
| `reported_at` | TEXT | NOT NULL, DEFAULT `datetime('now')` | When the ticket was created. |
| `repair_date` | TEXT | NULL | When it was repaired. |
| `repair_result` | TEXT | NULL | Outcome description. |
| `repair_cost` | REAL | CHECK `IS NULL OR >= 0` | Optional cost; may be unknown, never negative. |

**Rule: one device, many tickets.** There is no uniqueness restriction on
`equipment_id` here (by design — a device returns for repair repeatedly).

## 8. Indexes

| Index | Table | Reason |
|---|---|---|
| implicit | `equipment(asset_code)`, `employees(employee_code)`, `departments(name)` | Created by the UNIQUE constraints. |
| `idx_equipment_status` | `equipment(status)` | Status filters are the most common list operation. |
| `idx_equipment_category` | `equipment(category)` | Category filters. |
| `uq_active_assignment_per_equipment` | `assignments` | Partial unique index (see § 6). |
| `idx_assignments_equipment` | `assignments(equipment_id)` | Fast history lookup per device. |
| `idx_maintenance_equipment` | `maintenance_requests(equipment_id)` | Fast history lookup per device. |

## 9. Integrity rules and who enforces them

The DB constraints and the service-level validation deliberately
**complement** each other — defense in depth:

| Rule | Database enforcement | Service/validator enforcement |
|---|---|---|
| Unique asset code | UNIQUE constraint | Pre-check in `create_equipment` / `update_equipment` with a friendly message |
| Unique employee code, department name | UNIQUE constraint | Sanity messages through `DatabaseError` |
| `purchase_price >= 0` | CHECK constraint | `validate_equipment_data` |
| Missing required fields | NOT NULL | `validate_equipment_data` |
| Fixed status/category/priority | CHECK constraints generated from enums | `validate_equipment_data`, `validate_equipment_filters` |
| Date format | — | `validate_equipment_data` (parsed with `datetime.strptime`) |
| Warranty after purchase | — | `validate_equipment_data` cross-field rule |
| FK targets exist | FK ON with `PRAGMA foreign_keys = ON` | Not needed (inputs come from IDs loaded through services) |
| History cannot dangle | FK `ON DELETE RESTRICT` | No delete API for equipment/employees |
| One open assignment per device | Partial unique index | Future assignment workflow |

## 10. The foreign-key connection detail

`PRAGMA foreign_keys` is a **connection** setting in SQLite, not a stored
database property. That is why every connection is opened through
`create_connection()` in `app/core/database.py`, which runs

```sql
PRAGMA foreign_keys = ON;
```

Connections created elsewhere (for example with a plain
`sqlite3.connect(...)`) would silently *not* enforce foreign keys — this
exact behavior was demonstrated during verification: a raw external
connection reports `PRAGMA foreign_keys = 0` on this database while every
application connection reports `1`.

## 11. Known design simplifications

- Prices are stored as `REAL`. For a university demonstration this is
  acceptable; a production system would store currency amounts as integer
  minor units (cents) to avoid floating point rounding.
- Dates are stored as `TEXT` in ISO format, which also sorts correctly.
- `assignments` and `maintenance_requests` are read/write at SQL level
  (their integrity rules are enforced and tested) but have no dedicated
  repositories, services or workflows yet — that is the following
  milestone.
