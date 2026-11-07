"""Equipment domain model plus its fixed status and category values.

This module belongs to the models layer: it only describes what an
equipment item *is*. It performs no database work and no validation —
that is the job of the repositories and validators.
"""

from dataclasses import dataclass
from enum import Enum
from typing import Optional


class EquipmentStatus(Enum):
    """The four fixed lifecycle states an equipment item can have.

    ``IN_STOCK``  the item exists but is not assigned to anyone.
    ``ASSIGNED``  the item is currently used by an employee.
    ``IN_REPAIR`` the item is currently at the service desk.
    ``RETIRED``   the item was permanently taken out of the inventory
                  ("soft delete": the record and its history stay).
    """

    IN_STOCK = "IN_STOCK"
    ASSIGNED = "ASSIGNED"
    IN_REPAIR = "IN_REPAIR"
    RETIRED = "RETIRED"


class EquipmentCategory(Enum):
    """The fixed equipment categories used across the whole application.

    Both the database CHECK constraint and the validator read these
    values, so a category can never exist in one place and miss in
    another. Add new categories here — nowhere else.
    """

    LAPTOP = "LAPTOP"
    DESKTOP = "DESKTOP"
    MONITOR = "MONITOR"
    PRINTER = "PRINTER"
    NETWORK_DEVICE = "NETWORK_DEVICE"
    PERIPHERAL = "PERIPHERAL"
    OTHER = "OTHER"


#: Status applied to a new equipment item when none was given.
DEFAULT_EQUIPMENT_STATUS = EquipmentStatus.IN_STOCK.value


@dataclass
class Equipment:
    """One registered IT asset.

    The fields without a default are the required ones: creating an
    ``Equipment`` without them fails immediately, which is a nice first
    safety net before the validators run.

    ``id``, ``created_at`` and ``updated_at`` are filled in by the
    database, so they default to ``None`` until the record is loaded.
    """

    asset_code: str
    name: str
    category: str
    purchase_date: str
    status: str

    brand: Optional[str] = None
    model: Optional[str] = None
    serial_number: Optional[str] = None
    purchase_price: Optional[float] = None
    warranty_expiry: Optional[str] = None
    location: Optional[str] = None

    id: Optional[int] = None
    created_at: Optional[str] = None
    updated_at: Optional[str] = None
