"""
Business rules for managing equipment (the Asset Management module).

The service sits between the future user interface and the repositories:

- It receives plain dictionaries with field values (exactly what a form or
  a command would provide) and returns ``Equipment`` model objects.
- It delegates value checking to ``equipment_validator``.
- It checks the rules that need the database (unique asset codes) and
  turns "record not found" into ``NotFoundError``.
- It never builds SQL statements itself.

Error contract for the future UI:
``ValidationError`` → fix the input;  ``NotFoundError`` → wrong ID.
"""

from dataclasses import asdict, replace
from typing import Optional

from app.core.exceptions import NotFoundError, ValidationError
from app.models.equipment import Equipment, EquipmentStatus
from app.repositories.equipment_repository import EquipmentRepository
from app.validators.equipment_validator import (
    validate_equipment_data,
    validate_equipment_filters,
)


class EquipmentService:
    """All equipment workflows: create, read, search, filter, update, retire."""

    def __init__(self, repository: EquipmentRepository):
        """Store the repository this service works with."""
        self._repository = repository

    # ----------------------------------------------------------- create

    def create_equipment(self, data: dict) -> Equipment:
        """Register a new equipment item and return the stored record.

        Steps: validate the data → check that the asset code is unused →
        insert through the repository. Raises ``ValidationError`` when a
        rule is broken (including a duplicate asset code).
        """
        normalized = validate_equipment_data(dict(data))

        # ASSIGNED and IN_REPAIR are workflow-managed states: they may only
        # be created by the assignment/maintenance services together with
        # their matching history records. Allowing them here would produce
        # equipment with no workflow record.
        if normalized["status"] == EquipmentStatus.ASSIGNED.value:
            raise ValidationError(
                "New equipment cannot start as ASSIGNED. Use the assignment "
                "workflow to assign it to an employee."
            )
        if normalized["status"] == EquipmentStatus.IN_REPAIR.value:
            raise ValidationError(
                "New equipment cannot start as IN_REPAIR. Use the "
                "maintenance workflow to create a maintenance request."
            )

        existing = self._repository.get_by_asset_code(
            normalized["asset_code"]
        )
        if existing is not None:
            raise ValidationError(
                f"Asset code '{normalized['asset_code']}' already exists."
            )

        return self._repository.add(Equipment(**normalized))

    # ------------------------------------------------------------ read

    def get_equipment(self, equipment_id: int) -> Equipment:
        """Return one equipment item; raise ``NotFoundError`` if missing."""
        return self._get_existing_equipment(equipment_id)

    def list_equipment(self) -> list[Equipment]:
        """Return every equipment item, sorted by asset code."""
        return self._repository.list_all()

    # ----------------------------------------------------- search/filter

    def search_equipment(self, term: str) -> list[Equipment]:
        """Return equipment whose text fields contain ``term``.

        A fully blank term is treated as a user mistake, not as "list all"
        (that is the job of ``list_equipment``).
        """
        text = str(term).strip() if term is not None else ""
        if not text:
            raise ValidationError("The search term must not be empty.")
        return self._repository.search_by_text(text)

    def filter_equipment(
        self,
        category: Optional[str] = None,
        status: Optional[str] = None,
    ) -> list[Equipment]:
        """Return equipment filtered by category and/or status."""
        validated = validate_equipment_filters(category, status)
        return self._repository.filter_by(**validated)

    # ----------------------------------------------------------- update

    def update_equipment(self, equipment_id: int, changes: dict) -> Equipment:
        """Update selected fields of one equipment item.

        The unique-asset-code and negative-price rules apply again, so the
        easiest mental model is: "collect existing record + changes, then
        validate the *result*", which is exactly what the merge step below
        does. Raises ``NotFoundError`` for an unknown ID and
        ``ValidationError`` for invalid data.
        """
        existing = self._get_existing_equipment(equipment_id)

        requested_status = (changes or {}).get("status")
        if requested_status is not None:
            if (
                existing.status == EquipmentStatus.ASSIGNED.value
                and requested_status != EquipmentStatus.ASSIGNED.value
            ):
                raise ValidationError(
                    "The status of an assigned item is managed by the "
                    "assignment workflow. Return the equipment first."
                )
            if (
                existing.status == EquipmentStatus.IN_REPAIR.value
                and requested_status != EquipmentStatus.IN_REPAIR.value
            ):
                raise ValidationError(
                    "The status of an item under maintenance is managed by "
                    "the maintenance workflow. Complete or cancel the "
                    "maintenance request first."
                )
            if (
                requested_status == EquipmentStatus.ASSIGNED.value
                and existing.status != EquipmentStatus.ASSIGNED.value
            ):
                raise ValidationError(
                    "Use the assignment workflow to mark equipment as "
                    "ASSIGNED."
                )
            if (
                requested_status == EquipmentStatus.IN_REPAIR.value
                and existing.status != EquipmentStatus.IN_REPAIR.value
            ):
                raise ValidationError(
                    "Use the maintenance workflow to mark equipment as "
                    "IN_REPAIR."
                )

        current = asdict(existing)
        # Drop the database-managed columns: they are not part of the
        # data a user may change.
        for managed_column in ("id", "created_at", "updated_at"):
            del current[managed_column]

        for field_name, value in (changes or {}).items():
            current[field_name] = value

        normalized = validate_equipment_data(current)

        self._raise_if_asset_code_taken(
            normalized["asset_code"], keep_id=existing.id
        )

        updated_model = replace(existing, **normalized)
        return self._repository.update(updated_model)

    # ------------------------------------------------------- deactivate

    def deactivate_equipment(self, equipment_id: int) -> Equipment:
        """Soft-delete an item by moving it to the RETIRED state.

        The record and its history stay in the database; only the status
        changes. Future milestones will refuse to assign RETIRED items.
        """
        existing = self._get_existing_equipment(equipment_id)
        if existing.status == EquipmentStatus.RETIRED.value:
            raise ValidationError(
                f"Equipment '{existing.asset_code}' is already retired."
            )
        if existing.status == EquipmentStatus.ASSIGNED.value:
            raise ValidationError(
                f"Equipment '{existing.asset_code}' is currently assigned. "
                f"Return it through the assignment workflow before retiring it."
            )
        if existing.status == EquipmentStatus.IN_REPAIR.value:
            raise ValidationError(
                f"Equipment '{existing.asset_code}' is currently under "
                f"maintenance. Complete or cancel the maintenance request "
                f"before retiring it."
            )
        updated_model = replace(
            existing, status=EquipmentStatus.RETIRED.value
        )
        return self._repository.update(updated_model)

    # ------------------------------------------------- internal helpers

    def _get_existing_equipment(self, equipment_id: int) -> Equipment:
        """Load one record or fail with a clear ``NotFoundError``."""
        existing = self._repository.get(equipment_id)
        if existing is None:
            raise NotFoundError(
                f"No equipment item with id {equipment_id} exists."
            )
        return existing

    def _raise_if_asset_code_taken(self, asset_code: str, keep_id: int):
        """Raise ``ValidationError`` when another item owns ``asset_code``.

        keep_id is the item that the change belongs to; using the code on
        this very item is, of course, allowed (an unchanged update).
        """
        other = self._repository.get_by_asset_code(asset_code)
        if other is not None and other.id != keep_id:
            raise ValidationError(
                f"Asset code '{asset_code}' already exists."
            )
