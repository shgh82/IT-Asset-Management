"""
Database access for the ``equipment`` table.

The repository is the ONLY module that knows how equipment rows are
stored. It uses SQLAlchemy Core expressions (never string-concatenated
SQL) and converts rows into ``Equipment`` model objects, so the rest of
the application never touches raw database rows.

Business rules stay in ``EquipmentService``. This module only stores and
retrieves data.
"""

from typing import Mapping, Optional

from sqlalchemy import func, insert, or_, select, update
from sqlalchemy.exc import IntegrityError

from app.core.database import equipment
from app.core.exceptions import DatabaseError, NotFoundError
from app.models.equipment import Equipment
from app.repositories.base import BaseRepository, format_datetime


def _row_to_equipment(row: Mapping) -> Equipment:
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
        created_at=format_datetime(row["created_at"]),
        updated_at=format_datetime(row["updated_at"]),
    )


def _equipment_values(equipment_item: Equipment) -> dict:
    """Return the writable columns of an ``Equipment`` object."""
    return {
        "asset_code": equipment_item.asset_code,
        "name": equipment_item.name,
        "category": equipment_item.category,
        "brand": equipment_item.brand,
        "model": equipment_item.model,
        "serial_number": equipment_item.serial_number,
        "purchase_date": equipment_item.purchase_date,
        "purchase_price": equipment_item.purchase_price,
        "warranty_expiry": equipment_item.warranty_expiry,
        "location": equipment_item.location,
        "status": equipment_item.status,
    }


class EquipmentRepository(BaseRepository):
    """Reads and writes equipment rows in SQLite or PostgreSQL."""

    def add(self, equipment_item: Equipment, connection=None) -> Equipment:
        """Insert one equipment row and return the stored record.

        ``id``, ``created_at`` and ``updated_at`` are produced by the
        database, so the returned object is re-read from the table and
        contains the real values. Passing ``connection`` lets a caller
        group this insert with other writes in one transaction.
        """
        with self._write_connection(connection) as connection:
            try:
                result = connection.execute(
                    insert(equipment).values(**_equipment_values(equipment_item))
                )
            except IntegrityError as error:
                # A constraint stopped the insert (for example a duplicated
                # asset code). The surrounding transaction rolls back.
                raise DatabaseError(
                    f"Equipment could not be stored. Rule broken: {error}"
                ) from error

            new_id = result.inserted_primary_key[0]
            return self.get(new_id, connection=connection)

    def get(
        self,
        equipment_id: int,
        connection=None,
        for_update: bool = False,
    ) -> Optional[Equipment]:
        """Return the equipment with this ID, or ``None`` if it is missing.

        ``for_update=True`` asks PostgreSQL to lock the row until the
        transaction ends. SQLite ignores this clause, but its write
        transactions are serialized anyway.
        """
        with self._read_connection(connection) as active_connection:
            statement = select(equipment).where(equipment.c.id == equipment_id)
            if for_update:
                statement = statement.with_for_update()
            row = active_connection.execute(statement).mappings().first()

        if row is None:
            return None
        return _row_to_equipment(row)

    def get_by_asset_code(
        self, asset_code: str, connection=None
    ) -> Optional[Equipment]:
        """Return the equipment with this asset code, or ``None``."""
        with self._read_connection(connection) as active_connection:
            row = active_connection.execute(
                select(equipment).where(equipment.c.asset_code == asset_code)
            ).mappings().first()

        if row is None:
            return None
        return _row_to_equipment(row)

    def list_all(self, connection=None) -> list[Equipment]:
        """Return every equipment item, sorted by asset code."""
        with self._read_connection(connection) as active_connection:
            rows = active_connection.execute(
                select(equipment).order_by(equipment.c.asset_code)
            ).mappings().all()
        return [_row_to_equipment(row) for row in rows]

    def update(self, equipment_item: Equipment, connection=None) -> Equipment:
        """Overwrite an existing row with the values of this object.

        The statement refreshes ``updated_at`` automatically. Raises
        ``NotFoundError`` when no row with this ID exists.
        """
        with self._write_connection(connection) as active_connection:
            try:
                result = active_connection.execute(
                    update(equipment)
                    .where(equipment.c.id == equipment_item.id)
                    .values(
                        **_equipment_values(equipment_item),
                        updated_at=func.now(),
                    )
                )
            except IntegrityError as error:
                raise DatabaseError(
                    f"Equipment could not be updated. Rule broken: {error}"
                ) from error

            if result.rowcount == 0:
                raise NotFoundError(
                    f"No equipment item with id {equipment_item.id} exists."
                )

            return self.get(equipment_item.id, connection=active_connection)

    def search_by_text(self, term: str, connection=None) -> list[Equipment]:
        """Return equipment that matches ``term`` in a searchable column.

        The match is a partial, case-insensitive match on asset code,
        name, category, brand, model or serial number. SQLAlchemy's
        ``ilike`` produces the correct case-insensitive SQL for both
        SQLite and PostgreSQL.
        """
        pattern = f"%{term}%"
        searchable_columns = (
            equipment.c.asset_code,
            equipment.c.name,
            equipment.c.category,
            equipment.c.brand,
            equipment.c.model,
            equipment.c.serial_number,
        )
        statement = (
            select(equipment)
            .where(
                or_(*[column.ilike(pattern) for column in searchable_columns])
            )
            .order_by(equipment.c.asset_code)
        )
        with self._read_connection(connection) as active_connection:
            rows = active_connection.execute(statement).mappings().all()
        return [_row_to_equipment(row) for row in rows]

    def filter_by(
        self,
        category: Optional[str] = None,
        status: Optional[str] = None,
        connection=None,
    ) -> list[Equipment]:
        """Return equipment filtered by category and/or status."""
        conditions = []
        if category is not None:
            conditions.append(equipment.c.category == category)
        if status is not None:
            conditions.append(equipment.c.status == status)

        statement = select(equipment)
        if conditions:
            statement = statement.where(*conditions)
        statement = statement.order_by(equipment.c.asset_code)

        with self._read_connection(connection) as active_connection:
            rows = active_connection.execute(statement).mappings().all()
        return [_row_to_equipment(row) for row in rows]
