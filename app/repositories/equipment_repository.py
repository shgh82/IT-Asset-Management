"""
Database access for the ``equipment`` table.

The repository is the ONLY module that knows how equipment rows are stored.
It contains plain SQL executed with parameters (never with string
concatenation of user input) and converts rows into ``Equipment`` model
objects, so the rest of the application never touches raw tuples.

Each write method commits its own change immediately. There is no business
logic here — the equipment service adds that on top.
"""

import sqlite3
from typing import Optional

from app.core.exceptions import DatabaseError, NotFoundError
from app.models.equipment import Equipment

#: All equipment columns, in the order used by every SELECT in this module.
_EQUIPMENT_COLUMNS = (
    "id",
    "asset_code",
    "name",
    "category",
    "brand",
    "model",
    "serial_number",
    "purchase_date",
    "purchase_price",
    "warranty_expiry",
    "location",
    "status",
    "created_at",
    "updated_at",
)

_SELECT = f"SELECT {', '.join(_EQUIPMENT_COLUMNS)} FROM equipment"

_SQL_INSERT_EQUIPMENT = """
    INSERT INTO equipment (
        asset_code, name, category, brand, model, serial_number,
        purchase_date, purchase_price, warranty_expiry, location, status
    )
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""

_SQL_SELECT_BY_ID = _SELECT + " WHERE id = ?"

_SQL_SELECT_BY_ASSET_CODE = _SELECT + " WHERE asset_code = ?"

_SQL_SELECT_ALL = _SELECT + " ORDER BY asset_code"

_SQL_UPDATE_EQUIPMENT = """
    UPDATE equipment
    SET asset_code = ?,
        name = ?,
        category = ?,
        brand = ?,
        model = ?,
        serial_number = ?,
        purchase_date = ?,
        purchase_price = ?,
        warranty_expiry = ?,
        location = ?,
        status = ?,
        updated_at = datetime('now')
    WHERE id = ?
"""

# LIKE searches across the descriptive columns and the category; the
# search term itself is always bound as a parameter, and the % wildcards
# are added wrapper-free around the term inside the method below.
_SQL_SEARCH_EQUIPMENT = (
    _SELECT
    + """
    WHERE asset_code LIKE ?
       OR name LIKE ?
       OR category LIKE ?
       OR brand LIKE ?
       OR model LIKE ?
       OR serial_number LIKE ?
    ORDER BY asset_code
"""
)


def _row_to_equipment(row: sqlite3.Row) -> Equipment:
    """Turn one database row into an ``Equipment`` domain object."""
    return Equipment(
        id=row["id"],
        asset_code=row["asset_code"],
        name=row["name"],
        category=row["category"],
        brand=row["brand"],
        model=row["model"],
        serial_number=row["serial_number"],
        purchase_date=row["purchase_date"],
        purchase_price=row["purchase_price"],
        warranty_expiry=row["warranty_expiry"],
        location=row["location"],
        status=row["status"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


class EquipmentRepository:
    """Reads and writes equipment rows in SQLite."""

    def __init__(self, connection: sqlite3.Connection):
        """Store the open connection this repository should use."""
        self._connection = connection

    def add(self, equipment: Equipment) -> Equipment:
        """Insert one equipment row and return the stored record.

        ``id``, ``created_at`` and ``updated_at`` are produced by the
        database, so the returned object is re-read from the table and
        contains the real values.
        """
        try:
            cursor = self._connection.execute(
                _SQL_INSERT_EQUIPMENT,
                (
                    equipment.asset_code,
                    equipment.name,
                    equipment.category,
                    equipment.brand,
                    equipment.model,
                    equipment.serial_number,
                    equipment.purchase_date,
                    equipment.purchase_price,
                    equipment.warranty_expiry,
                    equipment.location,
                    equipment.status,
                ),
            )
        except sqlite3.IntegrityError as error:
            # A constraint stopped the insert (for example a duplicated
            # asset code). Undo the failed statement and report it clearly.
            self._connection.rollback()
            raise DatabaseError(
                f"Equipment could not be stored. Rule broken: {error}"
            ) from error

        new_id = cursor.lastrowid
        self._connection.commit()
        return self.get(new_id)

    def get(self, equipment_id: int) -> Optional[Equipment]:
        """Return the equipment with this ID, or ``None`` if it is missing."""
        row = self._connection.execute(
            _SQL_SELECT_BY_ID, (equipment_id,)
        ).fetchone()
        if row is None:
            return None
        return _row_to_equipment(row)

    def get_by_asset_code(self, asset_code: str) -> Optional[Equipment]:
        """Return the equipment with this asset code, or ``None``."""
        row = self._connection.execute(
            _SQL_SELECT_BY_ASSET_CODE, (asset_code,)
        ).fetchone()
        if row is None:
            return None
        return _row_to_equipment(row)

    def list_all(self) -> list[Equipment]:
        """Return every equipment item, sorted by asset code."""
        rows = self._connection.execute(_SQL_SELECT_ALL).fetchall()
        return [_row_to_equipment(row) for row in rows]

    def update(self, equipment: Equipment) -> Equipment:
        """Overwrite an existing row with the values of this object.

        The statement refreshes ``updated_at`` automatically. Raises
        ``NotFoundError`` when no row with this ID exists.
        """
        try:
            cursor = self._connection.execute(
                _SQL_UPDATE_EQUIPMENT,
                (
                    equipment.asset_code,
                    equipment.name,
                    equipment.category,
                    equipment.brand,
                    equipment.model,
                    equipment.serial_number,
                    equipment.purchase_date,
                    equipment.purchase_price,
                    equipment.warranty_expiry,
                    equipment.location,
                    equipment.status,
                    equipment.id,
                ),
            )
        except sqlite3.IntegrityError as error:
            # Most likely: the asset code was changed to one that
            # already belongs to another equipment item.
            self._connection.rollback()
            raise DatabaseError(
                f"Equipment could not be updated. Rule broken: {error}"
            ) from error

        if cursor.rowcount == 0:
            self._connection.rollback()
            raise NotFoundError(
                f"No equipment item with id {equipment.id} exists."
            )

        self._connection.commit()
        return self.get(equipment.id)

    def search_by_text(self, term: str) -> list[Equipment]:
        """Return equipment that matches ``term`` in a searchable column.

        The match is a partial, case-insensitive match on asset code,
        name, category, brand, model or serial number (SQLite's LIKE is
        already case-insensitive for plain text).
        """
        pattern = f"%{term}%"
        parameters = (pattern,) * 6
        rows = self._connection.execute(
            _SQL_SEARCH_EQUIPMENT, parameters
        ).fetchall()
        return [_row_to_equipment(row) for row in rows]

    def filter_by(
        self,
        category: Optional[str] = None,
        status: Optional[str] = None,
    ) -> list[Equipment]:
        """Return equipment filtered by category and/or status.

        Building the WHERE clause this way keeps the query fully
        parameterized: only fixed SQL fragments are combined, the values
        travel as ``?`` parameters. When both filters are ``None`` the
        method simply returns everything (the service layer decides
        whether that is allowed).
        """
        conditions = []
        parameters = []
        if category is not None:
            conditions.append("category = ?")
            parameters.append(category)
        if status is not None:
            conditions.append("status = ?")
            parameters.append(status)

        sql = _SELECT
        if conditions:
            sql = sql + " WHERE " + " AND ".join(conditions)
        sql = sql + " ORDER BY asset_code"

        rows = self._connection.execute(sql, parameters).fetchall()
        return [_row_to_equipment(row) for row in rows]
