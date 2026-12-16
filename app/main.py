"""
Command-line demonstration of the application core.

Phase 03 has no graphical user interface yet. This script shows that the
whole stack works together:

    config → database initialization → repositories → services → output

It is safe to run the demo any number of times: sample data is only
created when it is not already there, and the demo assignment is returned
immediately so the laptop stays available. The demo maintenance request
runs through its full lifecycle (created → technician assigned → started →
work recorded → completed) and leaves the monitor available again, with
history retained. This script is a demonstration, not part of the business
logic — the real workflows live in the layers below.
"""

from datetime import date, timedelta

from app.core.config import load_config
from app.core.database import Database
from app.core.exceptions import AppError
from app.models.department import Department
from app.models.employee import Employee
from app.models.equipment import EquipmentStatus
from app.repositories.assignment_repository import AssignmentRepository
from app.repositories.department_repository import DepartmentRepository
from app.repositories.employee_repository import EmployeeRepository
from app.repositories.equipment_repository import EquipmentRepository
from app.repositories.maintenance_repository import MaintenanceRepository
from app.services.assignment_service import AssignmentService
from app.services.equipment_service import EquipmentService
from app.services.maintenance_service import MaintenanceService

#: Sample equipment used by the demo; created only when still absent.
DEMO_EQUIPMENT = [
    {
        "asset_code": "LT-0001",
        "name": "Dell Latitude 5440",
        "category": "LAPTOP",
        "brand": "Dell",
        "model": "Latitude 5440",
        "serial_number": "SN-LT-0001",
        "purchase_date": "2024-01-15",
        "purchase_price": 1199.00,
        "warranty_expiry": "2027-01-15",
        "location": "Room 101",
    },
    {
        "asset_code": "MN-0001",
        "name": "Dell UltraSharp U2723QE",
        "category": "MONITOR",
        "brand": "Dell",
        "model": "U2723QE",
        "serial_number": "SN-MN-0001",
        "purchase_date": "2024-02-20",
        "purchase_price": 480.00,
        "location": "Room 101",
    },
    {
        "asset_code": "PR-0001",
        "name": "HP LaserJet M110",
        "category": "PRINTER",
        "brand": "HP",
        "model": "LaserJet M110",
        "serial_number": "SN-PR-0001",
        "purchase_date": "2023-11-05",
        "purchase_price": 129.00,
        "location": "Copy room",
    },
]

#: Mark the demo assignment so the demo never returns somebody else's
#: real assignment.
DEMO_ASSIGNMENT_NOTE = "Demo assignment created by app.main"

#: Mark the demo maintenance request so operators can recognize demo rows.
DEMO_MAINTENANCE_NOTE = "Demo maintenance created by app.main"


def run_demo():
    """Initialize the database and walk through the Phase 02/03 workflows."""
    config = load_config()
    database = Database(config.database_url)
    added_columns = database.initialize()

    if added_columns:
        print(
            "Database migrated; added columns: "
            + ", ".join(added_columns)
        )

    try:
        department_repository = DepartmentRepository(database)
        employee_repository = EmployeeRepository(database)
        equipment_repository = EquipmentRepository(database)
        assignment_repository = AssignmentRepository(database)
        maintenance_repository = MaintenanceRepository(database)

        equipment_service = EquipmentService(equipment_repository)
        assignment_service = AssignmentService(
            database,
            assignment_repository,
            equipment_repository,
            employee_repository,
        )
        maintenance_service = MaintenanceService(
            database,
            maintenance_repository,
            equipment_repository,
            employee_repository,
            assignment_repository,
        )

        department, employee = _demo_master_data(
            department_repository, employee_repository
        )
        _demo_equipment_workflow(equipment_service)
        _demo_assignment_workflow(
            assignment_service, equipment_service, employee
        )
        _demo_maintenance_workflow(
            maintenance_service, equipment_service, employee
        )
        _print_heading(
            f"Environment: {config.environment} | "
            f"database engine: {database.dialect_name}"
        )
    finally:
        database.dispose()


def _demo_master_data(department_repository, employee_repository):
    """Create demo department and employee only if they do not exist."""
    _print_heading("Master data (department + employee)")

    department = department_repository.get_by_name("IT Support")
    if department is None:
        department = department_repository.add(
            Department(name="IT Support")
        )
        print(f"  created department: #{department.id} {department.name}")
    else:
        print(f"  department already present: #{department.id} {department.name}")

    employee = employee_repository.get_by_code("EMP-0001")
    if employee is None:
        employee = employee_repository.add(
            Employee(
                employee_code="EMP-0001",
                full_name="Jane Doe",
                department_id=department.id,
                phone="+1 555 0100",
            )
        )
        print(f"  created employee:   #{employee.id} {employee.employee_code}")
    else:
        print(f"  employee already present: #{employee.id} {employee.employee_code}")

    return department, employee


def _demo_equipment_workflow(service: EquipmentService):
    """Create, list, search, filter, update and deactivate equipment."""
    _print_heading("Equipment registration")

    for item_data in DEMO_EQUIPMENT:
        existing = None
        for item in service.list_equipment():
            if item.asset_code == item_data["asset_code"]:
                existing = item
                break
        if existing is None:
            saved = service.create_equipment(item_data)
            print(f"  created: #{saved.id} {saved.asset_code} {saved.name}")
        else:
            print(f"  already present: {existing.asset_code} {existing.name}")

    _print_heading("Full equipment list")
    for item in service.list_equipment():
        print(
            f"  #{item.id} {item.asset_code:<8} {item.category:<10} "
            f"{item.status:<10} {item.name}"
        )

    _print_heading("Search: 'printer' (partial, case-insensitive)")
    for item in service.search_equipment("printer"):
        print(f"  #{item.id} {item.asset_code} {item.name}")

    _print_heading("Filter: category=MONITOR")
    for item in service.filter_equipment(category="MONITOR"):
        print(f"  #{item.id} {item.asset_code} {item.name}")

    _print_heading("Update: move LT-0001 to 'Room 205'")
    for item in service.list_equipment():
        if item.asset_code == "LT-0001" and item.location != "Room 205":
            updated = service.update_equipment(item.id, {"location": "Room 205"})
            print(f"  updated: #{updated.id} location -> {updated.location}")
            break
    else:
        print("  LT-0001 is already in Room 205 (nothing to update)")

    _print_heading("Deactivate (soft delete) the printer PR-0001")
    for item in service.list_equipment():
        if item.asset_code == "PR-0001":
            if item.status != EquipmentStatus.RETIRED.value:
                retired = service.deactivate_equipment(item.id)
                print(f"  retired: #{retired.id} {retired.asset_code}")
            else:
                print("  PR-0001 is already retired (nothing to do)")
            break


def _demo_assignment_workflow(
    service: AssignmentService,
    equipment_service: EquipmentService,
    employee,
):
    """Assign, list, return and audit one demo laptop."""
    _print_heading("Assignment workflow (LT-0001 → EMP-0001)")

    equipment_item = None
    for item in equipment_service.list_equipment():
        if item.asset_code == "LT-0001":
            equipment_item = item
            break

    if equipment_item is None:
        print("  LT-0001 is missing; assignment demo skipped.")
        return

    active_assignment = service.get_active_assignment_for_equipment(
        equipment_item.id
    )
    if active_assignment is None:
        try:
            assignment = service.assign_equipment(
                {
                    "equipment_id": equipment_item.id,
                    "employee_id": employee.id,
                    "condition_at_delivery": "GOOD",
                    "expected_return_date": (
                        date.today() + timedelta(days=30)
                    ).isoformat(),
                    "notes": DEMO_ASSIGNMENT_NOTE,
                }
            )
        except AppError as error:
            # Expected business errors are shown like the future UI will
            # show them. Unexpected bugs still crash loudly.
            print(f"  could not assign LT-0001: {error}")
            return
        print(
            f"  assigned: assignment #{assignment.id} "
            f"{equipment_item.asset_code} -> {employee.employee_code}"
        )
    else:
        assignment = active_assignment
        print(
            f"  LT-0001 is already assigned (assignment #{assignment.id})"
        )

    _print_heading("Active assignments")
    active_assignments = service.list_active_assignments()
    if not active_assignments:
        print("  none")
    for details in active_assignments:
        print(
            f"  #{details.assignment.id} {details.asset_code} -> "
            f"{details.employee_code} {details.employee_name} "
            f"[{details.status}]"
        )

    if assignment.notes == DEMO_ASSIGNMENT_NOTE:
        returned = service.return_equipment(
            assignment.id,
            {
                "condition_at_return": "GOOD",
                "return_notes": "Demo return created by app.main",
            },
        )
        print(
            f"  returned: assignment #{returned.id} on "
            f"{returned.returned_at} (condition: "
            f"{returned.condition_at_return})"
        )
    else:
        print("  active assignment was not created by the demo; left untouched")

    _print_heading("Equipment assignment history (LT-0001)")
    for details in service.get_equipment_history(equipment_item.id):
        print(
            f"  #{details.assignment.id} {details.employee_code} "
            f"{details.assignment.assigned_at} → "
            f"{details.assignment.returned_at or 'open'} [{details.status}]"
        )

    _print_heading("Employee assignment history (EMP-0001)")
    for details in service.get_employee_history(employee.id):
        print(
            f"  #{details.assignment.id} {details.asset_code} "
            f"{details.assignment.assigned_at} → "
            f"{details.assignment.returned_at or 'open'} [{details.status}]"
        )

    _print_heading("Overdue assignments (as of today)")
    overdue = service.list_overdue_assignments()
    if not overdue:
        print("  none")
    for details in overdue:
        print(
            f"  #{details.assignment.id} {details.asset_code} expected "
            f"{details.assignment.expected_return_date}"
        )


def _demo_maintenance_workflow(
    service: MaintenanceService,
    equipment_service: EquipmentService,
    employee,
):
    """Run one monitor through the complete maintenance lifecycle."""
    _print_heading("Maintenance workflow (MN-0001)")

    equipment_item = None
    for item in equipment_service.list_equipment():
        if item.asset_code == "MN-0001":
            equipment_item = item
            break

    if equipment_item is None:
        print("  MN-0001 is missing; maintenance demo skipped.")
        return

    active_request = service.get_active_maintenance_request_for_equipment(
        equipment_item.id
    )
    if active_request is not None:
        print(
            f"  MN-0001 already has active maintenance request "
            f"#{active_request.id} [{active_request.status}]; "
            f"left untouched"
        )
    else:
        try:
            request = service.create_maintenance_request(
                {
                    "equipment_id": equipment_item.id,
                    "description": "Demo: monitor flickers at startup",
                    "category": "CORRECTIVE",
                    "priority": "MEDIUM",
                    "requested_by_employee_id": employee.id,
                    "notes": DEMO_MAINTENANCE_NOTE,
                }
            )
            print(
                f"  created: #{request.id} {request.reference} "
                f"[{request.status}] {request.description}"
            )
            service.assign_technician(
                request.id,
                {
                    "technician_id": employee.id,
                    "notes": "Demo technician assignment",
                },
            )
            service.start_maintenance(
                request.id, {"notes": "Demo maintenance started"}
            )
            service.record_work(
                request.id,
                {
                    "diagnosis": "Loose display cable",
                    "work_performed": "Reseated display cable",
                    "repair_cost": 0.0,
                    "notes": "Demo work record",
                },
            )
            completed = service.complete_maintenance(
                request.id,
                {
                    "repair_result": "Display stable",
                    "notes": "Demo maintenance completed",
                },
            )
            print(
                f"  completed: #{completed.id} {completed.reference} "
                f"[{completed.status}] duration="
                f"{completed.duration_minutes} min cost="
                f"{completed.repair_cost}"
            )
            for event in service.get_maintenance_events(completed.id):
                print(
                    f"    event: {event.event_type:<22} "
                    f"{event.from_status or '-':<11} -> "
                    f"{event.to_status or '-':<11} {event.occurred_at}"
                )
        except AppError as error:
            print(f"  could not run maintenance demo: {error}")
            return

    _print_heading("Maintenance history (MN-0001)")
    history = service.get_equipment_maintenance_history(equipment_item.id)
    if not history:
        print("  none")
    for details in history:
        request = details.request
        print(
            f"  #{request.id} {request.reference} "
            f"{request.category:<10} {request.priority:<6} "
            f"[{request.status}] {request.reported_at}"
        )
    print(
        f"  MN-0001 current status: "
        f"{equipment_service.get_equipment(equipment_item.id).status}"
    )


def _print_heading(title: str):
    """Print a demo section title between blank lines."""
    print()
    print(f"--- {title} " + "-" * max(0, 60 - len(title)))


def main():
    """Entry point of the demonstration script."""
    print("IT Asset & Maintenance Management System — Phase 03 demo")
    run_demo()
    print()
    print("Demo finished.")


if __name__ == "__main__":
    main()
