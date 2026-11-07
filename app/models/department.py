"""Department domain model."""

from dataclasses import dataclass
from typing import Optional


@dataclass
class Department:
    """One organisational unit of the company.

    Uniqueness of ``name`` is enforced by the database, not here.

    Attributes:
        name: Department name (unique across the organisation).
        id: Database ID, ``None`` until the row has been saved.
    """

    name: str
    id: Optional[int] = None
