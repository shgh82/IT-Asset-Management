# Architecture

**Project:** IT Asset & Maintenance Management System
**Milestone:** 01 — Core Foundation and Asset Management

## 1. Overall architecture

The application uses a **lightweight layered architecture**. Each layer has
one clearly separated responsibility, and layers may only depend on the
layers below:

```
+----------------------------------------------------------+
|  app/main.py                (demo / composition root)     |
|  (later: user interface)                                  |
+------------------------------+---------------------------+
                               v
+----------------------------------------------------------+
|  SERVICES layer          app/services/                    |
|  Business rules, workflows, NotFoundError handling        |
+------------------------------+---------------------------+
                               v
+----------------------------------------------------------+
|  VALIDATORS layer        app/validators/                  |
|  Input validation rules (one source of truth)              |
+------------------------------+---------------------------+
                               v
+----------------------------------------------------------+
|  REPOSITORIES layer      app/repositories/                |
|  All SQL statements, row <-> model conversion              |
+------------------------------+---------------------------+
                               v
+----------------------------------------------------------+
|  MODELS layer            app/models/                      |
|  Dataclasses + fixed enums (Equipment, Employee, ...)      |
+------------------------------+                           |
|  CORE layer              app/core/                        |
|  config.py, database.py (schema, connections), exceptions  |
+----------------------------------------------------------+
```

The user interface is **not** part of Milestone 01. `app/main.py` plays the
role of the future UI: it wires all layers together and calls the services,
which shows that the interface layer can be added later without touching
the business logic.

## 2. Responsibility of each layer

| Layer | Files | Responsibility | Not allowed to |
|---|---|---|---|
| Core | `app/core/config.py`, `app/core/database.py`, `app/core/exceptions.py` | Know where the database is, how to create it, how to open safe connections, and which shared exceptions exist | Contain SQL for business workflows, business rules |
| Models | `app/models/*.py` | Describe what a record *is*: dataclasses + fixed status/category values | Talk to the database, validate input |
| Repositories | `app/repositories/*.py` | Store and retrieve records; the **only** place with SQL statements; convert rows to models | Decide business rules, print anything |
| Services | `app/services/equipment_service.py` | Enforce business rules (uniqueness checks, deactivation rules), orchestrate repositories and validators | Write SQL statements themselves |
| Validators | `app/validators/equipment_validator.py` | Check whether input data is acceptable; normalize it | Touch the database |
| Demo / UI | `app/main.py` | Compose the layers, show results | Contain SQL or business rules |

## 3. How data flows through the application

Example: the future UI (today `app/main.py`) calls
`EquipmentService.update_equipment(item_id, {"location": "Room 205"})`.

1. The service loads the existing record through
   `EquipmentRepository.get(item_id)`; a missing id becomes a
   `NotFoundError`.
2. The service merges the record's fields with the changes into one
   dictionary (unknown field names are rejected later by the validator).
3. The merged record is validated by `validate_equipment_data`
   (validators layer), which returns a normalized dictionary.
4. The service checks that the asset code is not owned by a *different*
   item (repository lookup).
5. `dataclasses.replace(...)` builds the updated `Equipment` object, which
   the repository writes with a parameterized `UPDATE` statement; the
   repository refreshes `updated_at` and returns the stored row converted
   back into an `Equipment` object.
6. The caller receives that `Equipment` object and renders it.

The flow for the other operations is the same shape: **UI/dict → service
(rule checks, orchestration) → validator (data check) → repository (SQL) →
SQLite**, and the result travels back as a model object or as a project
exception.

## 4. Why this architecture was selected

- **Separation of concerns.** SQL exists in one layer only; business rules
  in one layer only. When the GUI milestone arrives, only the outermost
  layer changes.
- **Testability.** Validators are pure functions without a database;
  repositories and services are tested against fresh temporary databases
  (see `tests/`).
- **Explainability (most important reason).** A student can follow one
  operation by reading exactly four small modules. Constructor-based
  wiring (`EquipmentService(repository)`), dataclasses and plain functions
  keep the code base on an introductory level — no frameworks, no plugins,
  no metaprogramming.
- **Single source of truth.** The database checks its fixed values against
  the *same* enums that the validator uses (`app/models/`), and the schema
  plus the validator both read from `app/models/`.

## 5. How the future UI will integrate

The UI milestone will add a presentation layer that:

1. receives user input (forms, dialogs) and builds plain dictionaries with
   values (strings from text fields, numbers from price fields);
2. calls **only** service methods (`create_equipment`, `search_equipment`,
   `filter_equipment`, `update_equipment`, `deactivate_equipment`, ...);
3. renders returned `Equipment` objects;
4. catches the shared exceptions and shows their messages:
   `ValidationError` (add red spinner to the broken field),
   `NotFoundError` (wrong selection), `DatabaseError` (fatal notice).

The UI will follow the exact wiring that `run_demo()` in `app/main.py`
already demonstrates: open one database connection at startup via
`create_connection(...)` from the central helper, hand it to the
repositories, close it on exit. The services and
repositories remain untouched by the UI choice.

## 6. Documented deviations from the suggested structure

- **`app/models/maintenance.py`** was added. Milestone 01 ships the
  `maintenance_requests` *table* (schema only), so the fixed status and
  priority values must already live somewhere; this module keeps them
  until their workflow milestone replaces it with the full model.
- Everything else follows the suggested structure exactly.

## 7. Deliberate simplifications

- Timestamps (`created_at`, `updated_at`, `assigned_at`, `reported_at`)
  are produced by SQLite itself (`datetime('now')`, always UTC) instead of
  Python code — one consistent format with zero extra code.
- `updated_at` is refreshed by the repository's explicit UPDATE statement
  (not by a database trigger), because the repository is the only update
  path and this is easier to explain.
- There is **no** hard-delete method for equipment: items are deactivated
  ("RETIRED"), and foreign keys additionally make it *impossible* to
  delete rows that history references.
