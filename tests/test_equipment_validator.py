"""
Tests for the equipment validator.

These tests run without a database: the validator is pure logic, which
makes testing it very direct.
"""

import unittest

from app.core.exceptions import ValidationError
from app.models.equipment import EquipmentCategory, EquipmentStatus
from app.validators.equipment_validator import (
    EQUIPMENT_FIELDS,
    validate_equipment_data,
    validate_equipment_filters,
)


def valid_equipment_data(**overrides) -> dict:
    """A complete, correct equipment record that tests can tweak."""
    data = {
        "asset_code": "LT-0001",
        "name": "Demo Laptop",
        "category": "LAPTOP",
        "brand": "Dell",
        "model": "Latitude 5440",
        "serial_number": "SN-12345",
        "purchase_date": "2024-01-15",
        "purchase_price": 1200.50,
        "warranty_expiry": "2027-01-15",
        "location": "Room 101",
        "status": "IN_STOCK",
    }
    data.update(overrides)
    return data


class ValidateEquipmentDataTests(unittest.TestCase):
    """Tests for validate_equipment_data()."""

    def test_valid_data_is_returned_normalized(self):
        result = validate_equipment_data(valid_equipment_data())
        # Every equipment field must be present in the cleaned record...
        self.assertEqual(set(result), set(EQUIPMENT_FIELDS))
        # ...with exactly the values we passed.
        self.assertEqual(result["asset_code"], "LT-0001")
        self.assertEqual(result["purchase_price"], 1200.50)

    def test_text_fields_are_trimmed(self):
        result = validate_equipment_data(
            valid_equipment_data(
                asset_code="  LT-0001 ", name="  Demo Laptop  "
            )
        )
        self.assertEqual(result["asset_code"], "LT-0001")
        self.assertEqual(result["name"], "Demo Laptop")

    def test_numeric_strings_become_prices(self):
        """The future form will send strings, so "940.00" must work."""
        result = validate_equipment_data(
            valid_equipment_data(purchase_price="940.00")
        )
        self.assertEqual(result["purchase_price"], 940.00)

    def test_missing_optional_fields_become_none(self):
        minimal = {
            "asset_code": "LT-0001",
            "name": "Demo Laptop",
            "category": "LAPTOP",
            "purchase_date": "2024-01-15",
        }
        result = validate_equipment_data(minimal)
        for optional_field in (
            "brand",
            "model",
            "serial_number",
            "warranty_expiry",
            "location",
            "purchase_price",
        ):
            self.assertIsNone(result[optional_field])

    def test_missing_status_becomes_default_in_stock(self):
        data = valid_equipment_data()
        del data["status"]
        result = validate_equipment_data(data)
        self.assertEqual(result["status"], EquipmentStatus.IN_STOCK.value)

    def test_missing_required_field_is_rejected(self):
        data = valid_equipment_data()
        del data["asset_code"]
        with self.assertRaises(ValidationError):
            validate_equipment_data(data)

    def test_blank_required_field_is_rejected(self):
        with self.assertRaises(ValidationError):
            validate_equipment_data(valid_equipment_data(name="   "))

    def test_unknown_field_is_rejected(self):
        """Typo protection: 'colour' is simply not an equipment field."""
        with self.assertRaises(ValidationError):
            validate_equipment_data(
                valid_equipment_data(colour="blue")
            )

    def test_invalid_status_value_is_rejected(self):
        with self.assertRaises(ValidationError):
            validate_equipment_data(valid_equipment_data(status="LOST"))

    def test_invalid_category_value_is_rejected(self):
        with self.assertRaises(ValidationError):
            validate_equipment_data(valid_equipment_data(category="SPACESHIP"))

    def test_bad_purchase_date_format_is_rejected(self):
        with self.assertRaises(ValidationError):
            validate_equipment_data(
                valid_equipment_data(purchase_date="15/01/2024")
            )

    def test_impossible_date_is_rejected(self):
        with self.assertRaises(ValidationError):
            validate_equipment_data(
                valid_equipment_data(purchase_date="2024-13-40")
            )

    def test_bad_warranty_format_is_rejected(self):
        with self.assertRaises(ValidationError):
            validate_equipment_data(
                valid_equipment_data(warranty_expiry="15/01/2027")
            )

    def test_warranty_before_purchase_is_rejected(self):
        """A cross-field rule: a warranty cannot end before it starts."""
        with self.assertRaises(ValidationError):
            validate_equipment_data(
                valid_equipment_data(
                    purchase_date="2024-06-01",
                    warranty_expiry="2023-01-01",
                )
            )

    def test_negative_price_is_rejected(self):
        with self.assertRaises(ValidationError):
            validate_equipment_data(
                valid_equipment_data(purchase_price=-10)
            )

    def test_non_numeric_price_is_rejected(self):
        with self.assertRaises(ValidationError):
            validate_equipment_data(
                valid_equipment_data(purchase_price="cheap")
            )


class ValidateEquipmentFiltersTests(unittest.TestCase):
    """Tests for validate_equipment_filters()."""

    def test_valid_filters_pass_through(self):
        result = validate_equipment_filters(
            EquipmentCategory.PRINTER.value, EquipmentStatus.IN_STOCK.value
        )
        self.assertEqual(
            result, {"category": "PRINTER", "status": "IN_STOCK"}
        )

    def test_category_only_filter_is_valid(self):
        result = validate_equipment_filters("LAPTOP", None)
        self.assertEqual(result, {"category": "LAPTOP", "status": None})

    def test_unknown_filter_value_is_rejected(self):
        with self.assertRaises(ValidationError):
            validate_equipment_filters("SPACESHIP", None)
        with self.assertRaises(ValidationError):
            validate_equipment_filters(None, "BROKEN")

    def test_filter_without_any_value_is_rejected(self):
        """An empty filter would silently mean 'list everything'."""
        with self.assertRaises(ValidationError):
            validate_equipment_filters(None, None)


if __name__ == "__main__":
    unittest.main()
