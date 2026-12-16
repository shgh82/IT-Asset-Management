"""Tests for MaintenanceRepository: persistence, joins, filters, errors."""

import unittest
from dataclasses import replace

from app.core.exceptions import (
    DatabaseError,
    DuplicateActiveMaintenanceError,
    NotFoundError,
)
from app.models.maintenance import (
    MaintenanceEvent,
    MaintenanceRequest,
    MaintenanceStatus,
)
from app.repositories.maintenance_repository import MaintenanceRepository
from tests.support import DatabaseTestCase


class MaintenanceRepositoryTestCase(DatabaseTestCase):
    """Shared setup: master data, multiple equipment and repository."""

    def setUp(self):
        super().setUp()
        department = self.make_department()
        self.requester = self.make_employee(
            department_id=department.id,
            employee_code="EMP-0001",
            full_name="Requester One",
        )
        self.technician = self.make_employee(
            department_id=department.id,
            employee_code="EMP-0002",
            full_name="Technician One",
        )
        self.other = self.make_employee(
            department_id=department.id,
            employee_code="EMP-0003",
            full_name="Other Employee",
        )
        self.equipment = self.make_equipment(asset_code="LT-0001")
        self.equipment2 = self.make_equipment(asset_code="LT-0002")
        self.equipment3 = self.make_equipment(asset_code="LT-0003")
        self.repository = MaintenanceRepository(self.database)

    def build_request(self, **overrides) -> MaintenanceRequest:
        values = {
            "equipment_id": self.equipment.id,
            "description": "Broken screen",
            "category": "CORRECTIVE",
            "priority": "MEDIUM",
            "status": MaintenanceStatus.OPEN.value,
            "reported_at": "2025-01-10 09:00:00",
            "requested_by_employee_id": self.requester.id,
            "notes": "Initial note",
        }
        values.update(overrides)
        return MaintenanceRequest(**values)

    def add_request(self, **overrides) -> MaintenanceRequest:
        return self.repository.add(self.build_request(**overrides))


class AddAndGetTests(MaintenanceRepositoryTestCase):
    """Insert/read round trips and integrity error classification."""

    def test_add_and_get_round_trip(self):
        saved = self.add_request(
            priority="HIGH",
            notes="  Note  ",
        )
        self.assertIsNotNone(saved.id)
        self.assertEqual(saved.reference, f"MR-{saved.id:06d}")
        self.assertEqual(saved.equipment_id, self.equipment.id)
        self.assertEqual(saved.status, "OPEN")
        self.assertEqual(saved.priority, "HIGH")
        self.assertEqual(saved.reported_at, "2025-01-10 09:00:00")
        self.assertEqual(saved.requested_by_employee_id, self.requester.id)
        self.assertIsNone(saved.assigned_technician_id)
        self.assertIsNone(saved.started_at)

        fetched = self.repository.get(saved.id)
        self.assertEqual(fetched, saved)
        self.assertIsNone(self.repository.get(999))

    def test_active_request_uniqueness_is_specific_error(self):
        self.add_request()
        with self.assertRaises(DuplicateActiveMaintenanceError):
            self.add_request(description="Second request")

        in_progress = self.build_request(
            status="IN_PROGRESS",
            assigned_technician_id=self.technician.id,
            technician_assigned_at="2025-01-10 09:30:00",
            started_at="2025-01-10 10:00:00",
        )
        with self.assertRaises(DuplicateActiveMaintenanceError):
            self.repository.add(in_progress)

    def test_historical_rows_do_not_block_new_active_request(self):
        completed = self.add_request(
            status="COMPLETED",
            assigned_technician_id=self.technician.id,
            technician_assigned_at="2025-01-10 09:30:00",
            started_at="2025-01-10 10:00:00",
            completed_at="2025-01-10 12:00:00",
            repair_date="2025-01-10",
            repair_result="Fixed",
            repair_cost=25.0,
        )
        cancelled = self.add_request(
            status="CANCELLED",
            reported_at="2025-01-11 09:00:00",
            cancelled_at="2025-01-11 10:00:00",
        )
        active = self.add_request(reported_at="2025-01-12 09:00:00")
        self.assertEqual(completed.status, "COMPLETED")
        self.assertEqual(cancelled.status, "CANCELLED")
        self.assertEqual(active.status, "OPEN")
        self.assertEqual(len(self.repository.list_by_equipment(self.equipment.id)), 3)

    def test_unrelated_integrity_error_is_not_duplicate_error(self):
        with self.assertRaises(DatabaseError) as context:
            self.repository.add(self.build_request(equipment_id=999))
        self.assertNotIsInstance(
            context.exception, DuplicateActiveMaintenanceError
        )
        self.assertIn("Rule broken", str(context.exception))

        with self.assertRaises(DatabaseError) as context:
            self.repository.add(self.build_request(priority="URGENT"))
        self.assertNotIsInstance(
            context.exception, DuplicateActiveMaintenanceError
        )


class UpdateAndEventTests(MaintenanceRepositoryTestCase):
    """Mutable update rules and append-only event history."""

    def test_update_changes_mutable_columns(self):
        saved = self.add_request()
        updated = replace(
            saved,
            description="Updated description",
            priority="LOW",
            status="IN_PROGRESS",
            assigned_technician_id=self.technician.id,
            technician_assigned_at="2025-01-10 10:00:00",
            started_at="2025-01-10 10:05:00",
        )
        stored = self.repository.update(updated)
        self.assertEqual(stored.description, "Updated description")
        self.assertEqual(stored.priority, "LOW")
        self.assertEqual(stored.status, "IN_PROGRESS")
        self.assertEqual(stored.started_at, "2025-01-10 10:05:00")
        self.assertEqual(stored.reported_at, saved.reported_at)
        self.assertEqual(stored.equipment_id, saved.equipment_id)

    def test_update_missing_or_unsaved_request_raises_not_found(self):
        with self.assertRaises(NotFoundError):
            self.repository.update(self.build_request())
        saved = self.add_request()
        with self.assertRaises(NotFoundError):
            self.repository.update(replace(saved, id=999))

    def test_events_are_appended_and_listed_chronologically(self):
        request = self.add_request()
        first = self.repository.add_event(
            MaintenanceEvent(
                maintenance_request_id=request.id,
                event_type="CREATED",
                to_status="OPEN",
                occurred_at="2025-01-10 09:00:00",
                notes="Created",
            )
        )
        second = self.repository.add_event(
            MaintenanceEvent(
                maintenance_request_id=request.id,
                event_type="TECHNICIAN_ASSIGNED",
                technician_id=self.technician.id,
                occurred_at="2025-01-10 09:30:00",
                notes="Assigned",
            )
        )
        third = self.repository.add_event(
            MaintenanceEvent(
                maintenance_request_id=request.id,
                event_type="UPDATED",
                occurred_at="2025-01-10 09:30:00",
                notes="Same timestamp later id",
            )
        )
        self.assertIsNotNone(first.id)
        self.assertEqual(first.to_status, "OPEN")
        self.assertEqual(second.technician_id, self.technician.id)
        events = self.repository.list_events(request.id)
        self.assertEqual(
            [event.id for event in events],
            [first.id, second.id, third.id],
        )
        self.assertEqual(events[0].occurred_at, "2025-01-10 09:00:00")
        self.assertEqual(events[0].notes, "Created")

    def test_event_foreign_key_failure_is_database_error(self):
        with self.assertRaises(DatabaseError):
            self.repository.add_event(
                MaintenanceEvent(
                    maintenance_request_id=999,
                    event_type="CREATED",
                    occurred_at="2025-01-10 09:00:00",
                )
            )


class DetailsAndFilterTests(MaintenanceRepositoryTestCase):
    """Joined details and every history/search filter."""

    def setUp(self):
        super().setUp()
        self.r1 = self.add_request(
            equipment_id=self.equipment.id,
            status="COMPLETED",
            category="PREVENTIVE",
            priority="LOW",
            reported_at="2025-01-10 09:00:00",
            requested_by_employee_id=self.requester.id,
            assigned_technician_id=self.technician.id,
            technician_assigned_at="2025-01-10 09:15:00",
            started_at="2025-01-10 10:00:00",
            completed_at="2025-01-10 12:00:00",
            repair_date="2025-01-10",
            repair_result="Fixed",
            repair_cost=50.0,
        )
        self.r2 = self.add_request(
            equipment_id=self.equipment.id,
            status="OPEN",
            category="CORRECTIVE",
            priority="HIGH",
            reported_at="2025-01-20 10:00:00",
            requested_by_employee_id=self.other.id,
            assigned_technician_id=None,
        )
        self.r3 = self.add_request(
            equipment_id=self.equipment2.id,
            status="IN_PROGRESS",
            category="EMERGENCY",
            priority="MEDIUM",
            reported_at="2025-02-05 08:00:00",
            requested_by_employee_id=self.requester.id,
            assigned_technician_id=self.other.id,
            technician_assigned_at="2025-02-05 08:30:00",
            started_at="2025-02-05 09:00:00",
        )
        self.r4 = self.add_request(
            equipment_id=self.equipment3.id,
            status="CANCELLED",
            category="INSPECTION",
            priority="LOW",
            reported_at="2025-02-10 23:59:59",
            requested_by_employee_id=None,
            assigned_technician_id=self.technician.id,
            technician_assigned_at="2025-02-10 23:59:59",
            cancelled_at="2025-02-11 00:00:00",
        )

    def ids(self, details):
        return [item.request.id for item in details]

    def test_get_details_joins_names(self):
        details = self.repository.get_details(self.r1.id)
        self.assertEqual(details.request.id, self.r1.id)
        self.assertEqual(details.asset_code, "LT-0001")
        self.assertEqual(details.equipment_name, "Demo Laptop")
        self.assertEqual(details.requester_code, "EMP-0001")
        self.assertEqual(details.requester_name, "Requester One")
        self.assertEqual(details.technician_code, "EMP-0002")
        self.assertEqual(details.technician_name, "Technician One")
        self.assertEqual(details.reference, self.r1.reference)

        minimal = self.repository.get_details(self.r4.id)
        self.assertIsNone(minimal.requester_code)
        self.assertIsNone(minimal.requester_name)
        self.assertIsNone(self.repository.get_details(999))

    def test_list_all_is_newest_first(self):
        details = self.repository.list_details()
        self.assertEqual(
            self.ids(details),
            [self.r4.id, self.r3.id, self.r2.id, self.r1.id],
        )

    def test_filters(self):
        repo = self.repository
        self.assertEqual(
            self.ids(repo.list_details({"equipment_id": self.equipment.id})),
            [self.r2.id, self.r1.id],
        )
        self.assertEqual(
            self.ids(repo.list_by_equipment(self.equipment.id)),
            [self.r2.id, self.r1.id],
        )
        self.assertEqual(self.ids(repo.list_details({"status": "OPEN"})), [self.r2.id])
        self.assertEqual(
            self.ids(repo.list_details({"status": "IN_PROGRESS"})),
            [self.r3.id],
        )
        self.assertEqual(
            self.ids(repo.list_details({"status": "COMPLETED"})), [self.r1.id]
        )
        self.assertEqual(
            self.ids(repo.list_details({"status": "CANCELLED"})), [self.r4.id]
        )
        self.assertEqual(
            self.ids(repo.list_details({"priority": "LOW"})),
            [self.r4.id, self.r1.id],
        )
        self.assertEqual(
            self.ids(repo.list_details({"category": "EMERGENCY"})),
            [self.r3.id],
        )
        self.assertEqual(
            self.ids(repo.list_details({"technician_id": self.technician.id})),
            [self.r4.id, self.r1.id],
        )
        self.assertEqual(
            self.ids(repo.list_by_technician(self.other.id)),
            [self.r3.id],
        )
        self.assertEqual(
            self.ids(
                repo.list_details(
                    {"requested_by_employee_id": self.requester.id}
                )
            ),
            [self.r3.id, self.r1.id],
        )
        self.assertEqual(
            self.ids(
                repo.list_details(
                    {"date_from": "2025-02-05", "date_to": "2025-02-10"}
                )
            ),
            [self.r4.id, self.r3.id],
        )
        self.assertEqual(
            self.ids(
                repo.list_details(
                    {"date_from": "2025-01-20", "date_to": "2025-01-20"}
                )
            ),
            [self.r2.id],
        )
        self.assertEqual(
            self.ids(
                repo.list_details(
                    {
                        "equipment_id": self.equipment.id,
                        "status": "OPEN",
                        "priority": "HIGH",
                        "category": "CORRECTIVE",
                    }
                )
            ),
            [self.r2.id],
        )
        self.assertEqual(
            repo.list_details(
                {"equipment_id": self.equipment2.id, "status": "OPEN"}
            ),
            [],
        )


if __name__ == "__main__":
    unittest.main()
