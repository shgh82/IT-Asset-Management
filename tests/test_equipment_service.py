"""
Tests for the EquipmentService.

Every test works on a fresh temporary database through a real repository,
so the complete create → read → update → deactivate path is exercised
together with the validation rules.
"""

import unittest

from app.core.exceptions import NotFoundError, ValidationError
from app.models.equipment import EquipmentCategory, EquipmentStatus
from app.repositories.equipment_repository import EquipmentRepository
from app.services.equipment_service import EquipmentService
from tests.support import DatabaseTestCase


def equipment_data(**overrides) -> dict:
    """Field values for a valid new equipment item that tests can tweak."""
    data = {
        "asset_code": "LT-0001",
        "name": "Demo Laptop",
        "category": "LAPTOP",
        "brand": "Dell",
        "purchase_date": "2024-01-15",
        "purchase_price": 1200.0,
    }
    data.update(overrides)
    return data


class ServiceTestCase(DatabaseTestCase):
    """Shared setup: service on a fresh temporary database."""

    def setUp(self):
        super().setUp()
        self.repository = EquipmentRepository(self.database)
        self.service = EquipmentService(self.repository)


class CreateEquipmentTests(ServiceTestCase):
    """Tests for create_equipment()."""

    def test_create_stores_equipment_and_applies_default_status(self):
        saved = self.service.create_equipment(equipment_data())
        self.assertEqual(saved.status, EquipmentStatus.IN_STOCK.value)
        self.assertEqual(saved.asset_code, "LT-0001")
        self.assertIsNotNone(saved.id)
        self.assertEqual(saved, self.repository.get(saved.id))

    def test_create_normalizes_input_values(self):
        saved = self.service.create_equipment(
            equipment_data(
                asset_code="  LT-0001 ",
                name=" Demo Laptop ",
                purchase_price="940.50",
            )
        )
        self.assertEqual(saved.asset_code, "LT-0001")
        self.assertEqual(saved.name, "Demo Laptop")
        self.assertEqual(saved.purchase_price, 940.50)

    def test_create_rejects_duplicate_asset_code(self):
        self.service.create_equipment(equipment_data())
        with self.assertRaises(ValidationError):
            self.service.create_equipment(
                equipment_data(name="Twin Laptop")
            )
        # The rejected record must not have been stored:
        self.assertEqual(len(self.service.list_equipment()), 1)

    def test_create_rejects_negative_price_without_storing(self):
        with self.assertRaises(ValidationError):
            self.service.create_equipment(
                equipment_data(purchase_price=-5.0)
            )
        self.assertEqual(len(self.service.list_equipment()), 0)

    def test_create_rejects_unknown_category(self):
        with self.assertRaises(ValidationError):
            self.service.create_equipment(
                equipment_data(category="SPACESHIP")
            )

    def test_create_rejects_wrong_date_format(self):
        with self.assertRaises(ValidationError):
            self.service.create_equipment(
                equipment_data(purchase_date="15/01/2024")
            )


class ReadEquipmentTests(ServiceTestCase):
    """Tests for get_equipment() and list_equipment()."""

    def test_get_returns_created_equipment(self):
        saved = self.service.create_equipment(equipment_data())
        loaded = self.service.get_equipment(saved.id)
        self.assertEqual(loaded, saved)

    def test_get_raises_for_unknown_id(self):
        with self.assertRaises(NotFoundError):
            self.service.get_equipment(999)

    def test_list_returns_every_created_record(self):
        self.service.create_equipment(equipment_data(asset_code="LT-0001"))
        self.service.create_equipment(equipment_data(asset_code="LT-0002"))
        all_items = self.service.list_equipment()
        self.assertEqual(
            [item.asset_code for item in all_items], ["LT-0001", "LT-0002"]
        )


class SearchAndFilterTests(ServiceTestCase):
    """Tests for search_equipment() and filter_equipment()."""

    def setUp(self):
        super().setUp()
        self.service.create_equipment(equipment_data(asset_code="LT-0001"))
        self.service.create_equipment(
            equipment_data(
                asset_code="PR-0001",
                name="Office Printer",
                category="PRINTER",
            )
        )

    def test_search_finds_partial_case_insensitive_matches(self):
        found = self.service.search_equipment("printer")
        self.assertEqual([item.asset_code for item in found], ["PR-0001"])

    def test_search_rejects_blank_term(self):
        with self.assertRaises(ValidationError):
            self.service.search_equipment("   ")

    def test_filter_by_category_and_status(self):
        found = self.service.filter_equipment(category="PRINTER")
        self.assertEqual([item.asset_code for item in found], ["PR-0001"])
        in_stock = self.service.filter_equipment(status="IN_STOCK")
        self.assertEqual(len(in_stock), 2)

    def test_filter_rejects_unknown_values(self):
        with self.assertRaises(ValidationError):
            self.service.filter_equipment(status="BROKEN")
        with self.assertRaises(ValidationError):
            self.service.filter_equipment(category="SPACESHIP")

    def test_filter_requires_at_least_one_value(self):
        with self.assertRaises(ValidationError):
            self.service.filter_equipment()


class UpdateEquipmentTests(ServiceTestCase):
    """Tests for update_equipment()."""

    def test_update_changes_selected_field(self):
        saved = self.service.create_equipment(equipment_data())
        updated = self.service.update_equipment(
            saved.id, {"location": "Room 101"}
        )
        self.assertEqual(updated.location, "Room 101")
        self.assertEqual(updated.asset_code, "LT-0001")
        self.assertEqual(updated.purchase_price, 1200.0)

    def test_update_validates_the_merged_record(self):
        """A change combined with old values may break a rule as a team."""
        saved = self.service.create_equipment(equipment_data())
        # The new price alone is fine, but together with an impossible
        # date the merged record must be rejected.
        with self.assertRaises(ValidationError):
            self.service.update_equipment(
                saved.id, {"purchase_price": 100.0, "purchase_date": "nope"}
            )
        # Nothing was changed:
        self.assertEqual(
            self.service.get_equipment(saved.id).purchase_price, 1200.0
        )

    def test_update_raises_for_unknown_id(self):
        with self.assertRaises(NotFoundError):
            self.service.update_equipment(999, {"name": "Ghost Laptop"})

    def test_update_rejects_duplicate_asset_code(self):
        first = self.service.create_equipment(
            equipment_data(asset_code="LT-0001")
        )
        second = self.service.create_equipment(
            equipment_data(asset_code="LT-0002")
        )
        # Trying to rename the second item to the first item's code
        # must be rejected by the uniqueness rule.
        with self.assertRaises(ValidationError):
            self.service.update_equipment(
                second.id, {"asset_code": first.asset_code}
            )
        # The first item still owns its code:
        self.assertEqual(
            self.service.get_equipment(first.id).asset_code, "LT-0001"
        )

    def test_update_rejects_unknown_field_names(self):
        saved = self.service.create_equipment(equipment_data())
        with self.assertRaises(ValidationError):
            self.service.update_equipment(saved.id, {"colour": "blue"})


class WorkflowStatusGuardTests(ServiceTestCase):
    """Phase 02 guards: ASSIGNED is owned by the assignment workflow."""

    def test_creating_equipment_as_assigned_is_rejected(self):
        with self.assertRaises(ValidationError):
            self.service.create_equipment(
                equipment_data(status=EquipmentStatus.ASSIGNED.value)
            )
        self.assertEqual(self.service.list_equipment(), [])

    def test_update_cannot_mark_equipment_as_assigned(self):
        saved = self.service.create_equipment(equipment_data())
        with self.assertRaises(ValidationError):
            self.service.update_equipment(
                saved.id, {"status": EquipmentStatus.ASSIGNED.value}
            )
        self.assertEqual(
            self.service.get_equipment(saved.id).status,
            EquipmentStatus.IN_STOCK.value,
        )

    def test_assigned_equipment_cannot_be_retired(self):
        from dataclasses import replace

        saved = self.service.create_equipment(equipment_data())
        assigned = replace(
            saved, status=EquipmentStatus.ASSIGNED.value
        )
        self.repository.update(assigned)

        with self.assertRaises(ValidationError):
            self.service.deactivate_equipment(saved.id)
        self.assertEqual(
            self.service.get_equipment(saved.id).status,
            EquipmentStatus.ASSIGNED.value,
        )

    def test_assigned_equipment_status_cannot_be_changed_manually(self):
        from dataclasses import replace

        saved = self.service.create_equipment(equipment_data())
        assigned = replace(
            saved, status=EquipmentStatus.ASSIGNED.value
        )
        self.repository.update(assigned)

        with self.assertRaises(ValidationError):
            self.service.update_equipment(
                saved.id, {"status": EquipmentStatus.IN_STOCK.value}
            )

    def test_creating_equipment_as_in_repair_is_rejected(self):
        with self.assertRaises(ValidationError):
            self.service.create_equipment(
                equipment_data(status=EquipmentStatus.IN_REPAIR.value)
            )
        self.assertEqual(self.service.list_equipment(), [])

    def test_update_cannot_mark_equipment_as_in_repair(self):
        saved = self.service.create_equipment(equipment_data())
        with self.assertRaises(ValidationError):
            self.service.update_equipment(
                saved.id, {"status": EquipmentStatus.IN_REPAIR.value}
            )
        self.assertEqual(
            self.service.get_equipment(saved.id).status,
            EquipmentStatus.IN_STOCK.value,
        )

    def test_in_repair_status_is_owned_by_maintenance_workflow(self):
        from dataclasses import replace

        saved = self.service.create_equipment(equipment_data())
        self.repository.update(
            replace(saved, status=EquipmentStatus.IN_REPAIR.value)
        )

        with self.assertRaisesRegex(ValidationError, "under maintenance"):
            self.service.deactivate_equipment(saved.id)
        for target in (
            EquipmentStatus.IN_STOCK.value,
            EquipmentStatus.ASSIGNED.value,
            EquipmentStatus.RETIRED.value,
        ):
            with self.assertRaisesRegex(ValidationError, "maintenance workflow"):
                self.service.update_equipment(saved.id, {"status": target})
        self.assertEqual(
            self.service.get_equipment(saved.id).status,
            EquipmentStatus.IN_REPAIR.value,
        )

        # Metadata edits that do not try to change status still work.
        updated = self.service.update_equipment(
            saved.id, {"location": "Repair bench"}
        )
        self.assertEqual(updated.location, "Repair bench")
        self.assertEqual(updated.status, EquipmentStatus.IN_REPAIR.value)


class DeactivationTests(ServiceTestCase):
    """Tests for deactivate_equipment() (the soft delete)."""

    def test_deactivate_sets_status_to_retired(self):
        saved = self.service.create_equipment(equipment_data())
        retired = self.service.deactivate_equipment(saved.id)
        self.assertEqual(retired.status, EquipmentStatus.RETIRED.value)
        # Soft delete: the record is still there, still listed, ...
        self.assertEqual(len(self.service.list_equipment()), 1)
        # ...and still retrievable by ID.
        self.assertEqual(
            self.service.get_equipment(saved.id).status,
            EquipmentStatus.RETIRED.value,
        )

    def test_deactivate_raises_for_unknown_id(self):
        with self.assertRaises(NotFoundError):
            self.service.deactivate_equipment(999)

    def test_deactivating_twice_is_rejected(self):
        saved = self.service.create_equipment(equipment_data())
        self.service.deactivate_equipment(saved.id)
        with self.assertRaises(ValidationError):
            self.service.deactivate_equipment(saved.id)


if __name__ == "__main__":
    unittest.main()
