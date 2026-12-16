"""Shared helpers for tests that need an isolated database.

Every test gets its own temporary SQLite file. The application database in
``data/`` is never touched. The engine is disposed before the temporary
folder is removed, which is important on Windows (open files cannot be
deleted).
"""

import tempfile
import unittest
from pathlib import Path

from app.core.database import Database
from app.models.department import Department, DepartmentStatus
from app.models.employee import Employee, EmployeeStatus
from app.models.equipment import Equipment, EquipmentCategory, EquipmentStatus
from app.repositories.department_repository import DepartmentRepository
from app.repositories.employee_repository import EmployeeRepository
from app.repositories.equipment_repository import EquipmentRepository
from app.services.department_service import DepartmentService
from app.services.employee_service import EmployeeService


class DatabaseTestCase(unittest.TestCase):
    """Base class: a fresh SQLite database for every test."""

    database_filename = "test_database.db"

    def setUp(self):
        self._temp_dir = tempfile.TemporaryDirectory()
        self.database_path = Path(self._temp_dir.name) / self.database_filename
        self.database_url = "sqlite:///" + self.database_path.as_posix()
        self.database = Database(self.database_url)
        self.database.initialize()

    def tearDown(self):
        self.database.dispose()
        self._temp_dir.cleanup()

    # --- reusable master data ------------------------------------------

    def make_department(
        self,
        name: str = "IT Support",
        description: str = None,
        status: str = DepartmentStatus.ACTIVE.value,
    ) -> Department:
        """Create and return a department with a unique name."""
        return DepartmentRepository(self.database).add(
            Department(
                name=name,
                description=description,
                status=status,
            )
        )

    def make_employee(
        self,
        department_id: int = None,
        employee_code: str = "EMP-0001",
        full_name: str = "Jane Doe",
        phone: str = None,
        status: str = EmployeeStatus.ACTIVE.value,
    ) -> Employee:
        """Create and return an employee (department is created if omitted)."""
        if department_id is None:
            department_id = self.make_department().id
        return EmployeeRepository(self.database).add(
            Employee(
                employee_code=employee_code,
                full_name=full_name,
                department_id=department_id,
                phone=phone,
                status=status,
            )
        )

    def make_department_service(self) -> DepartmentService:
        """Build a department service against this test database."""
        return DepartmentService(
            self.database,
            DepartmentRepository(self.database),
            EmployeeRepository(self.database),
        )

    def make_employee_service(self) -> EmployeeService:
        """Build an employee service against this test database."""
        return EmployeeService(
            self.database,
            EmployeeRepository(self.database),
            DepartmentRepository(self.database),
        )

    def build_equipment(self, **overrides) -> Equipment:
        """Build a valid ``Equipment`` object without saving it."""
        values = {
            "asset_code": "LT-0001",
            "name": "Demo Laptop",
            "category": EquipmentCategory.LAPTOP.value,
            "purchase_date": "2024-01-15",
            "status": EquipmentStatus.IN_STOCK.value,
        }
        values.update(overrides)
        return Equipment(**values)

    def make_equipment(self, **overrides) -> Equipment:
        """Create and return a saved equipment item that tests can tweak."""
        return EquipmentRepository(self.database).add(
            self.build_equipment(**overrides)
        )
