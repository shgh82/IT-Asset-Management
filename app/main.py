"""
Command-line demonstration of the application core.

Milestone 01 has no graphical user interface yet. This script shows that
the whole stack works together:

    config → database initialization → repositories → service → output

It is safe to run the demo any number of times: sample data is only
created when it is not already there. This script is a demonstration, not
part of the business logic — the real workflows live in the layers below
app.core, app.repositories and app.services.
"""

from app.core.config import load_config
from app.core.database import create_connection, init_database
from app.models.department import Department
from app.models.employee import Employee
from app.models.equipment import EquipmentStatus
from app.repositories.department_repository import DepartmentRepository
from app.repositories.employee_repository import EmployeeRepository
from app.repositories.equipment_repository import EquipmentRepository
from app.services.equipment_service import EquipmentService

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


def ensure_data_directory(database_path):
    """Make sure the folder for the database file exists."""
    database_path.parent.mkdir(parents=True, exist_ok=True)


def run_demo():
    """Initialize the database and walk through the equipment workflows."""
    config = load_config()
    ensure_data_directory(config.database_path)
    init_database(config.database_path)
    connection = create_connection(config.database_path)
    try:
        department_repository = DepartmentRepository(connection)
        employee_repository = EmployeeRepository(connection)
        equipment_repository = EquipmentRepository(connection)
        service = EquipmentService(equipment_repository)

        _demo_master_data(department_repository, employee_repository)
        _demo_equipment_workflow(service)
        _print_heading(f"Database file: {config.database_path}")
    finally:
        connection.close()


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


def _demo_equipment_workflow(service: EquipmentService):
    """Create, list, search, filter, update and deactivate equipment."""
    _print_heading("Equipment registration")

    for item_data in DEMO_EQUIPMENT:
        existing = None
        # The service does not 'silently' create records twice: the demo
        # checks first whether the asset code is already used.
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


def _print_heading(title: str):
    """Print a demo section title between blank lines."""
    print()
    print(f"--- {title} " + "-" * max(0, 60 - len(title)))


def main():
    """Entry point of the demonstration script."""
    print("IT Asset & Maintenance Management System — Milestone 01 demo")
    run_demo()
    print()
    print("Demo finished.")


if __name__ == "__main__":
    main()
