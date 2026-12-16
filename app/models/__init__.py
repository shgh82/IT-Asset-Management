"""Models layer: plain data classes that describe the domain objects."""
from app.models.assignment import (
    DEFAULT_DELIVERY_CONDITION,
    Assignment,
    AssignmentDetails,
    AssignmentStatus,
    EquipmentCondition,
)
from app.models.department import (
    DEFAULT_DEPARTMENT_STATUS,
    Department,
    DepartmentStatus,
)
from app.models.employee import (
    DEFAULT_EMPLOYEE_STATUS,
    Employee,
    EmployeeDetails,
    EmployeeStatus,
)
from app.models.equipment import (
    DEFAULT_EQUIPMENT_STATUS,
    Equipment,
    EquipmentCategory,
    EquipmentStatus,
)
from app.models.maintenance import (
    ALLOWED_MAINTENANCE_TRANSITIONS,
    DEFAULT_MAINTENANCE_CATEGORY,
    DEFAULT_MAINTENANCE_PRIORITY,
    DEFAULT_MAINTENANCE_STATUS,
    TERMINAL_MAINTENANCE_STATUSES,
    MaintenanceCategory,
    MaintenanceDetails,
    MaintenanceEvent,
    MaintenanceEventType,
    MaintenancePriority,
    MaintenanceRequest,
    MaintenanceStatus,
)

__all__ = [
    "ALLOWED_MAINTENANCE_TRANSITIONS",
    "DEFAULT_DELIVERY_CONDITION",
    "DEFAULT_DEPARTMENT_STATUS",
    "DEFAULT_EMPLOYEE_STATUS",
    "DEFAULT_EQUIPMENT_STATUS",
    "DEFAULT_MAINTENANCE_CATEGORY",
    "DEFAULT_MAINTENANCE_PRIORITY",
    "DEFAULT_MAINTENANCE_STATUS",
    "TERMINAL_MAINTENANCE_STATUSES",
    "Assignment",
    "AssignmentDetails",
    "AssignmentStatus",
    "Department",
    "DepartmentStatus",
    "Employee",
    "EmployeeDetails",
    "EmployeeStatus",
    "Equipment",
    "EquipmentCategory",
    "EquipmentCondition",
    "EquipmentStatus",
    "MaintenanceCategory",
    "MaintenanceDetails",
    "MaintenanceEvent",
    "MaintenanceEventType",
    "MaintenancePriority",
    "MaintenanceRequest",
    "MaintenanceStatus",
]
