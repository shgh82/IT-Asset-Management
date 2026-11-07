"""
Tests for the EquipmentRepository.

The tests run against a temporary database and check that the repository
stores, reads, updates, searches and filters equipment rows correctly.
"""

import tempfile
import unittest
from pathlib import Path

from app.core.database import create_connection, init_database
from app.core.exceptions import DatabaseError, NotFoundError
from app.models.equipment import Equipment, EquipmentCategory, EquipmentStatus
from app.repositories.equipment_repository import EquipmentRepository


class EquipmentRepositoryTestCase(unittest.TestCase):
    """Shared setup: a fresh database and repository for every test."""

    def setUp(self):
        self._temp_dir = tempfile.TemporaryDirectory()
        self.database_path = Path(self._temp_dir.name) / "test_repository.db"
        init_database(self.database_path)
        self.connection = create_connection(self.database_path)
        self.repository = EquipmentRepository(self.connection)

    def tearDown(self):
        self.connection.close()
        self._temp_dir.cleanup()

    def make_equipment(self, **overrides) -> Equipment:
        """A complete, valid Equipment object that tests can tweak."""
        values = {
            "asset_code": "LT-0001",
            "name": "Demo Laptop",
            "category": EquipmentCategory.LAPTOP.value,
            "purchase_date": "2024-01-15",
            "status": EquipmentStatus.IN_STOCK.value,
        }
        values.update(overrides)
        return Equipment(**values)


class AddAndReadTests(EquipmentRepositoryTestCase):
    """Tests for add(), get(), get_by_asset_code() and list_all()."""

    def test_add_stores_equipment_and_returns_record_with_id(self):
        saved = self.repository.add(self.make_equipment())
        self.assertIsNotNone(saved.id)
        self.assertEqual(saved.asset_code, "LT-0001")
        self.assertEqual(saved.name, "Demo Laptop")
        self.assertEqual(saved.purchase_price, None)

    def test_add_fills_database_timestamps(self):
        saved = self.repository.add(self.make_equipment())
        self.assertIsNotNone(saved.created_at)
        self.assertIsNotNone(saved.updated_at)

    def test_get_returns_stored_equipment(self):
        saved = self.repository.add(self.make_equipment())
        loaded = self.repository.get(saved.id)
        self.assertEqual(loaded, saved)

    def test_get_returns_none_for_unknown_id(self):
        self.assertIsNone(self.repository.get(999))

    def test_get_by_asset_code_returns_match(self):
        saved = self.repository.add(self.make_equipment())
        loaded = self.repository.get_by_asset_code("LT-0001")
        self.assertEqual(loaded, saved)

    def test_get_by_asset_code_returns_none_for_unknown_code(self):
        self.assertIsNone(self.repository.get_by_asset_code("XX-9999"))

    def test_list_all_orders_equipment_by_asset_code(self):
        self.repository.add(self.make_equipment(asset_code="LT-0002"))
        self.repository.add(self.make_equipment(asset_code="LT-0001"))
        asset_codes = [item.asset_code for item in self.repository.list_all()]
        self.assertEqual(asset_codes, ["LT-0001", "LT-0002"])


class UpdateTests(EquipmentRepositoryTestCase):
    """Tests for update(), including its error conditions."""

    def test_update_changes_stored_values(self):
        saved = self.repository.add(self.make_equipment())
        created_before = saved.created_at

        saved.name = "Renamed Laptop"
        saved.location = "Room 101"
        updated = self.repository.update(saved)

        self.assertEqual(updated.name, "Renamed Laptop")
        self.assertEqual(updated.location, "Room 101")
        self.assertEqual(updated.asset_code, "LT-0001")
        self.assertEqual(updated.created_at, created_before)

    def test_update_raises_not_found_for_unknown_id(self):
        ghost = self.make_equipment(id=999)
        with self.assertRaises(NotFoundError):
            self.repository.update(ghost)

    def test_update_duplicate_asset_code_raises_database_error(self):
        self.repository.add(self.make_equipment(asset_code="LT-0001"))
        second = self.repository.add(self.make_equipment(asset_code="LT-0002"))

        # Pretend the second item was renamed to the first item's code:
        # the UNIQUE constraint must stop that after the change.
        from dataclasses import replace

        renamed = replace(second, asset_code="LT-0001")
        with self.assertRaises(DatabaseError):
            self.repository.update(renamed)

        # ...and the row must still hold its original values.
        loaded = self.repository.get(second.id)
        self.assertEqual(loaded.asset_code, "LT-0002")


class SearchTests(EquipmentRepositoryTestCase):
    """Tests for search_by_text()."""

    def test_search_matches_partial_and_case_insensitive(self):
        self.repository.add(
            self.make_equipment(asset_code="LT-0001", name="ThinkPad T14")
        )
        found_by_name = self.repository.search_by_text("thinkpad")
        self.assertEqual(len(found_by_name), 1)
        found_by_code = self.repository.search_by_text("0001")
        self.assertEqual(len(found_by_code), 1)

    def test_search_also_matches_the_category(self):
        """A user word like 'printer' must find category PRINTER rows."""
        self.repository.add(
            self.make_equipment(
                asset_code="PR-0001",
                name="Office LaserJet",
                category=EquipmentCategory.PRINTER.value,
            )
        )
        found = self.repository.search_by_text("printer")
        self.assertEqual([item.asset_code for item in found], ["PR-0001"])

    def test_search_without_match_returns_empty_list(self):
        self.repository.add(self.make_equipment())
        self.assertEqual(self.repository.search_by_text("monitor"), [])


class FilterTests(EquipmentRepositoryTestCase):
    """Tests for filter_by()."""

    def setUp(self):
        super().setUp()
        self.repository.add(self.make_equipment())  # LT-0001, IN_STOCK
        self.repository.add(
            self.make_equipment(
                asset_code="MN-0001",
                category=EquipmentCategory.MONITOR.value,
            )
        )
        self.repository.add(
            self.make_equipment(
                asset_code="PR-0001",
                category=EquipmentCategory.PRINTER.value,
                status=EquipmentStatus.IN_REPAIR.value,
            )
        )

    def test_filter_by_category(self):
        laptops = self.repository.filter_by(category="LAPTOP")
        self.assertEqual(
            [item.asset_code for item in laptops], ["LT-0001"]
        )

    def test_filter_by_status(self):
        active = self.repository.filter_by(status="IN_STOCK")
        self.assertEqual(
            [item.asset_code for item in active], ["LT-0001", "MN-0001"]
        )

    def test_filter_by_category_and_status(self):
        broken_printers = self.repository.filter_by(
            category="PRINTER", status="IN_REPAIR"
        )
        self.assertEqual(
            [item.asset_code for item in broken_printers], ["PR-0001"]
        )

    def test_filter_without_values_returns_everything(self):
        everything = self.repository.filter_by()
        self.assertEqual(len(everything), 3)

    def test_filter_with_unknown_values_returns_empty_list(self):
        self.assertEqual(
            self.repository.filter_by(category="SPACESHIP"), []
        )
        self.assertEqual(self.repository.filter_by(status="RETIRED"), [])


if __name__ == "__main__":
    unittest.main()
