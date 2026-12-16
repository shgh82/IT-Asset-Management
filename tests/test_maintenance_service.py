"""Tests for MaintenanceService: request, lifecycle, technician and work."""

import unittest
from dataclasses import replace
from datetime import datetime, timezone
from unittest.mock import patch

from sqlalchemy import func, select

from app.core.database import maintenance_events
from app.core.exceptions import (
    DatabaseError,
    DuplicateActiveMaintenanceError,
    NotFoundError,
    ValidationError,
)
from app.models.maintenance import MaintenanceStatus
from app.repositories.assignment_repository import AssignmentRepository
from app.repositories.employee_repository import EmployeeRepository
from app.repositories.equipment_repository import EquipmentRepository
from app.repositories.maintenance_repository import MaintenanceRepository
from app.services.maintenance_service import MaintenanceService
from tests.support import DatabaseTestCase


class MaintenanceServiceTestCase(DatabaseTestCase):
    """Shared setup: employees, equipment and a real MaintenanceService."""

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
        self.other_technician = self.make_employee(
            department_id=department.id,
            employee_code="EMP-0003",
            full_name="Technician Two",
        )
        self.equipment = self.make_equipment(asset_code="LT-0001")
        self.equipment2 = self.make_equipment(asset_code="LT-0002")
        self.maintenance_repository = MaintenanceRepository(self.database)
        self.equipment_repository = EquipmentRepository(self.database)
        self.employee_repository = EmployeeRepository(self.database)
        self.assignment_repository = AssignmentRepository(self.database)
        self.service = MaintenanceService(
            self.database,
            self.maintenance_repository,
            self.equipment_repository,
            self.employee_repository,
            self.assignment_repository,
        )

    def request_data(self, **overrides) -> dict:
        data = {
            "equipment_id": self.equipment.id,
            "description": "Laptop screen flickers",
            "category": "CORRECTIVE",
            "priority": "HIGH",
            "requested_by_employee_id": self.requester.id,
            "reported_at": "2025-01-10 09:00:00",
            "notes": "Initial report",
        }
        data.update(overrides)
        return data

    def create_request(self, **overrides):
        return self.service.create_maintenance_request(
            self.request_data(**overrides)
        )

    def assign_technician(
        self,
        request_id,
        technician_id=None,
        assigned_at="2025-01-10 10:00:00",
        **overrides,
    ):
        data = {
            "technician_id": (
                self.technician.id
                if technician_id is None
                else technician_id
            ),
            "assigned_at": assigned_at,
        }
        data.update(overrides)
        return self.service.assign_technician(request_id, data)

    def start_request(
        self,
        request_id,
        started_at="2025-01-10 11:00:00",
        **overrides,
    ):
        data = {"started_at": started_at}
        data.update(overrides)
        return self.service.start_maintenance(request_id, data)

    def make_in_progress(self, **request_overrides):
        request = self.create_request(**request_overrides)
        self.assign_technician(
            request.id,
            assigned_at=(
                "2025-01-10 10:00:00"
                if request_overrides.get("reported_at") is None
                else request_overrides.get("reported_at")
            ),
        )
        return self.start_request(
            request.id,
            started_at=(
                "2025-01-10 11:00:00"
                if request_overrides.get("reported_at") is None
                else request_overrides.get("reported_at")
            ),
        )

    def completion_data(self, **overrides) -> dict:
        data = {
            "diagnosis": "Cracked LCD panel",
            "work_performed": "Replaced LCD panel",
            "repair_cost": 120.0,
            "repair_result": "Working normally",
            "completed_at": "2025-01-11 12:00:00",
            "notes": "Verified after repair",
        }
        data.update(overrides)
        return data

    def event_count(self) -> int:
        with self.database.connect() as connection:
            return connection.execute(
                select(func.count()).select_from(maintenance_events)
            ).scalar_one()

    def event_types(self, request_id):
        return [event.event_type for event in self.service.get_maintenance_events(request_id)]


class CreateMaintenanceRequestTests(MaintenanceServiceTestCase):
    """Tests for create_maintenance_request()."""

    def test_create_success_persists_request_event_and_equipment_state(self):
        saved = self.create_request()
        self.assertIsNotNone(saved.id)
        self.assertEqual(saved.equipment_id, self.equipment.id)
        self.assertEqual(saved.description, "Laptop screen flickers")
        self.assertEqual(saved.category, "CORRECTIVE")
        self.assertEqual(saved.priority, "HIGH")
        self.assertEqual(saved.status, MaintenanceStatus.OPEN.value)
        self.assertEqual(saved.reported_at, "2025-01-10 09:00:00")
        self.assertEqual(
            saved.requested_by_employee_id, self.requester.id
        )
        self.assertEqual(saved.notes, "Initial report")
        self.assertIsNone(saved.assigned_technician_id)
        self.assertIsNone(saved.started_at)
        self.assertEqual(saved.reference, f"MR-{saved.id:06d}")

        self.assertEqual(
            self.equipment_repository.get(self.equipment.id).status,
            "IN_REPAIR",
        )
        events = self.service.get_maintenance_events(saved.id)
        self.assertEqual(len(events), 1)
        event = events[0]
        self.assertEqual(event.event_type, "CREATED")
        self.assertIsNone(event.from_status)
        self.assertEqual(event.to_status, "OPEN")
        self.assertIsNone(event.technician_id)
        self.assertEqual(event.occurred_at, "2025-01-10 09:00:00")
        self.assertEqual(event.notes, "Maintenance request created.")

        details = self.service.get_maintenance_details(saved.id)
        self.assertEqual(details.asset_code, "LT-0001")
        self.assertEqual(details.equipment_name, "Demo Laptop")
        self.assertEqual(details.requester_code, "EMP-0001")
        self.assertEqual(details.requester_name, "Requester One")
        self.assertIsNone(details.technician_code)
        self.assertEqual(
            self.service.get_active_maintenance_request_for_equipment(
                self.equipment.id
            ).id,
            saved.id,
        )

    def test_create_defaults_and_string_ids(self):
        before = datetime.now(timezone.utc).replace(tzinfo=None)
        saved = self.service.create_maintenance_request(
            {
                "equipment_id": str(self.equipment.id),
                "description": "  Fan noise  ",
            }
        )
        after = datetime.now(timezone.utc).replace(tzinfo=None)
        self.assertEqual(saved.description, "Fan noise")
        self.assertEqual(saved.category, "CORRECTIVE")
        self.assertEqual(saved.priority, "MEDIUM")
        self.assertIsNone(saved.requested_by_employee_id)
        self.assertIsNone(saved.notes)
        reported = datetime.fromisoformat(saved.reported_at)
        self.assertTrue(before.replace(microsecond=0) <= reported <= after)
        self.assertEqual(
            self.equipment_repository.get(self.equipment.id).status,
            "IN_REPAIR",
        )

    def test_create_rejects_unknown_equipment_and_requester(self):
        with self.assertRaises(NotFoundError):
            self.create_request(equipment_id=999)
        with self.assertRaises(NotFoundError):
            self.create_request(requested_by_employee_id=999)
        self.assertEqual(self.maintenance_repository.list_details(), [])
        self.assertEqual(self.event_count(), 0)
        self.assertEqual(
            self.equipment_repository.get(self.equipment.id).status,
            "IN_STOCK",
        )

    def test_create_rejects_retired_assigned_and_in_repair_equipment(self):
        for status in ("RETIRED", "ASSIGNED", "IN_REPAIR"):
            stored = self.equipment_repository.get(self.equipment.id)
            self.equipment_repository.update(
                replace(stored, status=status)
            )
            with self.assertRaises(ValidationError):
                self.create_request()
            self.assertEqual(
                self.equipment_repository.get(self.equipment.id).status,
                status,
            )
            self.assertEqual(self.maintenance_repository.list_details(), [])

    def test_create_rejects_second_active_request(self):
        first = self.create_request()
        with self.assertRaises(ValidationError):
            self.create_request()
        self.assertEqual(
            len(self.maintenance_repository.list_details()), 1
        )
        self.assertEqual(self.event_count(), 1)
        self.assertEqual(
            self.service.get_maintenance_request(first.id).status, "OPEN"
        )

        # Even if equipment status was manually corrupted to IN_STOCK, the
        # service still refuses a second active request while the first
        # exists.
        stored = self.equipment_repository.get(self.equipment.id)
        self.equipment_repository.update(replace(stored, status="IN_STOCK"))
        with self.assertRaisesRegex(ValidationError, "active maintenance"):
            self.create_request()
        self.assertEqual(
            len(self.maintenance_repository.list_details()), 1
        )

    def test_create_translates_only_duplicate_index_error(self):
        with patch.object(
            self.maintenance_repository,
            "add",
            side_effect=DuplicateActiveMaintenanceError("simulated duplicate"),
        ):
            with self.assertRaisesRegex(
                ValidationError, "active maintenance request"
            ):
                self.create_request()
        self.assertEqual(self.event_count(), 0)
        self.assertEqual(
            self.equipment_repository.get(self.equipment.id).status,
            "IN_STOCK",
        )

        with patch.object(
            self.maintenance_repository,
            "add",
            side_effect=DatabaseError("simulated foreign-key failure"),
        ):
            with self.assertRaises(DatabaseError) as context:
                self.create_request()
        self.assertIn("foreign-key", str(context.exception))
        self.assertNotIn("already has an active", str(context.exception))
        self.assertEqual(
            self.equipment_repository.get(self.equipment.id).status,
            "IN_STOCK",
        )

    def test_create_rolls_back_when_equipment_update_fails(self):
        with patch.object(
            self.equipment_repository,
            "update",
            side_effect=RuntimeError("simulated equipment update failure"),
        ):
            with self.assertRaises(RuntimeError):
                self.create_request()
        self.assertEqual(self.maintenance_repository.list_details(), [])
        self.assertEqual(self.event_count(), 0)
        self.assertEqual(
            self.equipment_repository.get(self.equipment.id).status,
            "IN_STOCK",
        )

    def test_create_rejects_invalid_payloads_without_writing(self):
        for payload in (
            None,
            "not a dict",
            self.request_data(status="OPEN"),
            self.request_data(priority="URGENT"),
            self.request_data(equipment_id=0),
            self.request_data(description="  "),
            self.request_data(unknown="x"),
        ):
            with self.assertRaises(ValidationError):
                self.service.create_maintenance_request(payload)
        self.assertEqual(self.maintenance_repository.list_details(), [])
        self.assertEqual(self.event_count(), 0)
        self.assertEqual(
            self.equipment_repository.get(self.equipment.id).status,
            "IN_STOCK",
        )


class UpdateMaintenanceRequestTests(MaintenanceServiceTestCase):
    """Tests for update_maintenance_request()."""

    def test_update_open_request_and_record_event(self):
        request = self.create_request()
        updated = self.service.update_maintenance_request(
            request.id,
            {
                "description": "  Keyboard also broken  ",
                "category": "EMERGENCY",
                "priority": "LOW",
                "requested_by_employee_id": self.other_technician.id,
                "notes": "  updated note  ",
            },
        )
        self.assertEqual(updated.description, "Keyboard also broken")
        self.assertEqual(updated.category, "EMERGENCY")
        self.assertEqual(updated.priority, "LOW")
        self.assertEqual(
            updated.requested_by_employee_id, self.other_technician.id
        )
        self.assertEqual(updated.notes, "updated note")
        self.assertEqual(updated.equipment_id, request.equipment_id)
        self.assertEqual(updated.reported_at, request.reported_at)
        self.assertEqual(
            self.equipment_repository.get(self.equipment.id).status,
            "IN_REPAIR",
        )
        events = self.service.get_maintenance_events(request.id)
        self.assertEqual(
            [event.event_type for event in events], ["CREATED", "UPDATED"]
        )
        self.assertIn("priority", events[1].notes)
        self.assertIn("description", events[1].notes)

    def test_update_can_clear_optional_fields(self):
        request = self.create_request()
        updated = self.service.update_maintenance_request(
            request.id,
            {"requested_by_employee_id": None, "notes": None},
        )
        self.assertIsNone(updated.requested_by_employee_id)
        self.assertIsNone(updated.notes)

    def test_update_rejects_unknown_requester_without_changes(self):
        request = self.create_request()
        with self.assertRaises(NotFoundError):
            self.service.update_maintenance_request(
                request.id, {"requested_by_employee_id": 999}
            )
        stored = self.service.get_maintenance_request(request.id)
        self.assertEqual(
            stored.requested_by_employee_id, self.requester.id
        )
        self.assertEqual(self.event_count(), 1)

    def test_update_only_allowed_for_open_requests(self):
        in_progress = self.make_in_progress()
        with self.assertRaises(ValidationError):
            self.service.update_maintenance_request(
                in_progress.id, {"description": "Changed"}
            )

        completed = self.service.complete_maintenance(
            in_progress.id, self.completion_data()
        )
        with self.assertRaises(ValidationError):
            self.service.update_maintenance_request(
                completed.id, {"description": "Changed"}
            )

        other = self.make_in_progress(
            equipment_id=self.equipment2.id,
            reported_at="2025-01-20 09:00:00",
        )
        cancelled = self.service.cancel_maintenance(
            other.id, {"cancelled_at": "2025-01-20 12:00:00"}
        )
        with self.assertRaises(ValidationError):
            self.service.update_maintenance_request(
                cancelled.id, {"description": "Changed"}
            )

    def test_update_rejects_missing_request_and_invalid_data(self):
        with self.assertRaises(NotFoundError):
            self.service.update_maintenance_request(
                999, {"description": "Nope"}
            )
        request = self.create_request()
        for payload in ({}, {"status": "COMPLETED"}, {"bogus": 1}, None):
            with self.assertRaises(ValidationError):
                self.service.update_maintenance_request(request.id, payload)
        self.assertEqual(
            self.service.get_maintenance_request(request.id).description,
            "Laptop screen flickers",
        )


class TechnicianAssignmentTests(MaintenanceServiceTestCase):
    """Tests for assign_technician()/reassign_technician() and history."""

    def test_assign_technician_on_open_request(self):
        request = self.create_request()
        assigned = self.assign_technician(request.id, notes="  First tech  ")
        self.assertEqual(
            assigned.assigned_technician_id, self.technician.id
        )
        self.assertEqual(assigned.technician_assigned_at, "2025-01-10 10:00:00")
        self.assertEqual(assigned.status, "OPEN")
        events = self.service.get_maintenance_events(request.id)
        self.assertEqual(
            [event.event_type for event in events],
            ["CREATED", "TECHNICIAN_ASSIGNED"],
        )
        self.assertEqual(events[1].technician_id, self.technician.id)
        self.assertEqual(events[1].occurred_at, "2025-01-10 10:00:00")
        self.assertEqual(events[1].notes, "First tech")
        details = self.service.get_maintenance_details(request.id)
        self.assertEqual(details.technician_code, "EMP-0002")
        self.assertEqual(details.technician_name, "Technician One")

    def test_default_assignment_timestamp_and_message(self):
        request = self.create_request()
        assigned = self.service.assign_technician(
            request.id, {"technician_id": str(self.technician.id)}
        )
        self.assertTrue(assigned.technician_assigned_at)
        events = self.service.get_maintenance_events(request.id)
        self.assertEqual(
            events[1].notes, "Assigned technician EMP-0002."
        )

    def test_reassign_technician_keeps_both_in_event_history(self):
        request = self.create_request()
        self.assign_technician(request.id, notes="First assignment")
        reassigned = self.service.reassign_technician(
            request.id,
            {
                "technician_id": self.other_technician.id,
                "assigned_at": "2025-01-10 10:30:00",
                "notes": "Escalated",
            },
        )
        self.assertEqual(
            reassigned.assigned_technician_id, self.other_technician.id
        )
        self.assertEqual(
            reassigned.technician_assigned_at, "2025-01-10 10:30:00"
        )
        events = self.service.get_maintenance_events(request.id)
        self.assertEqual(
            [event.event_type for event in events],
            ["CREATED", "TECHNICIAN_ASSIGNED", "TECHNICIAN_REASSIGNED"],
        )
        self.assertEqual(events[1].technician_id, self.technician.id)
        self.assertEqual(events[2].technician_id, self.other_technician.id)
        self.assertEqual(events[2].notes, "Escalated")
        # Both technicians' history queries find the request.
        self.assertEqual(
            [
                item.request.id
                for item in self.service.get_technician_maintenance_history(
                    self.technician.id
                )
            ],
            [request.id],
        )
        self.assertEqual(
            [
                item.request.id
                for item in self.service.get_technician_maintenance_history(
                    self.other_technician.id
                )
            ],
            [request.id],
        )

    def test_same_technician_and_unknown_technician_rejected(self):
        request = self.create_request()
        self.assign_technician(request.id)
        with self.assertRaisesRegex(ValidationError, "already assigned"):
            self.assign_technician(request.id)
        with self.assertRaises(NotFoundError):
            self.assign_technician(request.id, technician_id=999)
        stored = self.service.get_maintenance_request(request.id)
        self.assertEqual(
            stored.assigned_technician_id, self.technician.id
        )
        self.assertEqual(self.event_count(), 2)

    def test_assign_technician_rejects_terminal_requests(self):
        in_progress = self.make_in_progress()
        completed = self.service.complete_maintenance(
            in_progress.id, self.completion_data()
        )
        with self.assertRaises(ValidationError):
            self.assign_technician(
                completed.id,
                technician_id=self.other_technician.id,
                assigned_at="2025-01-12 10:00:00",
            )

        other = self.make_in_progress(
            equipment_id=self.equipment2.id,
            reported_at="2025-01-20 09:00:00",
        )
        cancelled = self.service.cancel_maintenance(
            other.id, {"cancelled_at": "2025-01-20 12:00:00"}
        )
        with self.assertRaises(ValidationError):
            self.assign_technician(
                cancelled.id,
                technician_id=self.other_technician.id,
                assigned_at="2025-01-21 10:00:00",
            )
        self.assertEqual(
            len(self.service.get_maintenance_events(completed.id)), 4
        )
        self.assertEqual(
            len(self.service.get_maintenance_events(cancelled.id)), 4
        )

    def test_assign_and_reassign_while_in_progress(self):
        request = self.make_in_progress()
        reassigned = self.assign_technician(
            request.id,
            technician_id=self.other_technician.id,
            assigned_at="2025-01-10 11:30:00",
        )
        self.assertEqual(reassigned.status, "IN_PROGRESS")
        self.assertEqual(reassigned.started_at, "2025-01-10 11:00:00")
        self.assertEqual(
            reassigned.assigned_technician_id, self.other_technician.id
        )
        self.assertEqual(
            self.event_types(request.id),
            [
                "CREATED",
                "TECHNICIAN_ASSIGNED",
                "STARTED",
                "TECHNICIAN_REASSIGNED",
            ],
        )

    def test_assign_validation_and_missing_request(self):
        request = self.create_request()
        for payload in (
            None,
            {"technician_id": 0},
            {"technician_id": self.technician.id, "assigned_at": "bad"},
            {"technician_id": self.technician.id, "extra": 1},
            {
                "technician_id": self.technician.id,
                "assigned_at": "2025-01-10 08:00:00",
            },
        ):
            with self.assertRaises(ValidationError):
                self.service.assign_technician(request.id, payload)
        with self.assertRaises(NotFoundError):
            self.assign_technician(999)
        self.assertEqual(self.event_count(), 1)


class LifecycleWorkAndCompletionTests(MaintenanceServiceTestCase):
    """Tests for start, record_work, complete, cancel and rollback."""

    def test_full_lifecycle_and_duration(self):
        request = self.create_request()
        self.assign_technician(request.id)
        started = self.start_request(request.id, notes="  Started work  ")
        self.assertEqual(started.status, "IN_PROGRESS")
        self.assertEqual(started.started_at, "2025-01-10 11:00:00")
        self.assertEqual(
            self.equipment_repository.get(self.equipment.id).status,
            "IN_REPAIR",
        )

        worked = self.service.record_work(
            request.id,
            {
                "diagnosis": "Bad inverter",
                "work_performed": "Replaced inverter",
                "repair_cost": "45.50",
                "notes": "Parts ordered",
            },
        )
        self.assertEqual(worked.diagnosis, "Bad inverter")
        self.assertEqual(worked.work_performed, "Replaced inverter")
        self.assertEqual(worked.repair_cost, 45.5)
        self.assertEqual(worked.status, "IN_PROGRESS")

        completed = self.service.complete_maintenance(
            request.id,
            self.completion_data(
                diagnosis="Bad inverter and panel",
                repair_cost=145.5,
                notes="Final check passed",
            ),
        )
        self.assertEqual(completed.status, "COMPLETED")
        self.assertEqual(completed.diagnosis, "Bad inverter and panel")
        self.assertEqual(completed.work_performed, "Replaced LCD panel")
        self.assertEqual(completed.repair_result, "Working normally")
        self.assertEqual(completed.repair_cost, 145.5)
        self.assertEqual(completed.repair_date, "2025-01-11")
        self.assertEqual(completed.completed_at, "2025-01-11 12:00:00")
        self.assertEqual(completed.duration_minutes, 1500)
        self.assertEqual(completed.notes, "Initial report")
        self.assertEqual(
            self.equipment_repository.get(self.equipment.id).status,
            "IN_STOCK",
        )
        self.assertIsNone(
            self.service.get_active_maintenance_request_for_equipment(
                self.equipment.id
            )
        )

        events = self.service.get_maintenance_events(request.id)
        self.assertEqual(
            [event.event_type for event in events],
            [
                "CREATED",
                "TECHNICIAN_ASSIGNED",
                "STARTED",
                "WORK_RECORDED",
                "COMPLETED",
            ],
        )
        self.assertEqual(
            (events[2].from_status, events[2].to_status),
            ("OPEN", "IN_PROGRESS"),
        )
        self.assertEqual(events[2].technician_id, self.technician.id)
        self.assertEqual(events[2].notes, "Started work")
        self.assertEqual(events[3].technician_id, self.technician.id)
        self.assertEqual(events[3].notes, "Parts ordered")
        self.assertEqual(
            (events[4].from_status, events[4].to_status),
            ("IN_PROGRESS", "COMPLETED"),
        )
        self.assertEqual(events[4].occurred_at, "2025-01-11 12:00:00")
        self.assertEqual(events[4].notes, "Final check passed")

        # A new request is allowed once the previous one is terminal, and
        # the old request stays in history.
        second = self.create_request(reported_at="2025-02-01 09:00:00")
        history = self.service.get_equipment_maintenance_history(
            self.equipment.id
        )
        self.assertEqual(
            [item.request.id for item in history],
            [second.id, request.id],
        )

    def test_start_requires_technician_and_valid_transition(self):
        request = self.create_request()
        with self.assertRaisesRegex(ValidationError, "technician"):
            self.start_request(request.id)
        self.assertEqual(
            self.service.get_maintenance_request(request.id).status, "OPEN"
        )

        self.assign_technician(request.id)
        started = self.start_request(request.id)
        self.assertEqual(started.status, "IN_PROGRESS")
        with self.assertRaisesRegex(ValidationError, "Allowed next"):
            self.start_request(request.id)
        self.assertEqual(
            self.service.get_maintenance_request(request.id).status,
            "IN_PROGRESS",
        )

    def test_start_validation_and_unknown_request(self):
        request = self.create_request()
        self.assign_technician(request.id)
        for payload in (
            {"started_at": "2025-01-10 08:00:00"},
            {"started_at": "bad"},
            {"bogus": 1},
            "not a dict",
        ):
            with self.assertRaises(ValidationError):
                self.service.start_maintenance(request.id, payload)
        with self.assertRaises(NotFoundError):
            self.service.start_maintenance(999, {})
        self.assertEqual(
            self.service.get_maintenance_request(request.id).status, "OPEN"
        )

    def test_start_rejects_inconsistent_equipment_status(self):
        request = self.create_request()
        self.assign_technician(request.id)
        stored = self.equipment_repository.get(self.equipment.id)
        self.equipment_repository.update(replace(stored, status="IN_STOCK"))
        with self.assertRaisesRegex(ValidationError, "IN_REPAIR"):
            self.start_request(request.id)
        self.assertEqual(
            self.service.get_maintenance_request(request.id).status, "OPEN"
        )
        self.assertEqual(self.event_count(), 2)

    def test_complete_cannot_skip_start_and_requires_result(self):
        request = self.create_request()
        self.assign_technician(request.id)
        with self.assertRaisesRegex(ValidationError, "Allowed next"):
            self.service.complete_maintenance(
                request.id, self.completion_data()
            )
        self.assertEqual(
            self.service.get_maintenance_request(request.id).status, "OPEN"
        )

        self.start_request(request.id)
        with self.assertRaisesRegex(ValidationError, "repair_result"):
            self.service.complete_maintenance(
                request.id,
                {
                    "completed_at": "2025-01-11 12:00:00",
                    "work_performed": "Cleaned fan",
                },
            )
        stored = self.service.get_maintenance_request(request.id)
        self.assertEqual(stored.status, "IN_PROGRESS")
        # Completion validation failed before any write, so the work detail
        # sent with the rejected completion was not persisted.
        self.assertIsNone(stored.work_performed)
        self.assertIsNone(stored.completed_at)
        self.assertEqual(
            self.equipment_repository.get(self.equipment.id).status,
            "IN_REPAIR",
        )
        self.assertEqual(self.event_types(request.id)[-1], "STARTED")
        # Recording then completing in the proper step stores the work.
        self.service.record_work(
            request.id, {"work_performed": "Cleaned fan"}
        )
        result = self.service.complete_maintenance(
            request.id,
            {
                "completed_at": "2025-01-11 12:00:00",
                "repair_result": "Quiet again",
            },
        )
        self.assertEqual(result.work_performed, "Cleaned fan")
        self.assertEqual(result.repair_result, "Quiet again")

    def test_complete_uses_earlier_work_result_and_default_repair_date(self):
        request = self.make_in_progress()
        self.service.record_work(
            request.id,
            {
                "diagnosis": "Loose cable",
                "work_performed": "Reseated cable",
                "repair_cost": 10,
                "repair_result": "Resolved",
            },
        )
        completed = self.service.complete_maintenance(
            request.id,
            {
                "completed_at": "2025-01-12 08:30:00",
                "notes": "Done",
            },
        )
        self.assertEqual(completed.diagnosis, "Loose cable")
        self.assertEqual(completed.work_performed, "Reseated cable")
        self.assertEqual(completed.repair_cost, 10.0)
        self.assertEqual(completed.repair_result, "Resolved")
        self.assertEqual(completed.repair_date, "2025-01-12")
        self.assertEqual(completed.completed_at, "2025-01-12 08:30:00")
        # Started 2025-01-10 11:00, completed 2025-01-12 08:30 = 45 h 30 min.
        self.assertEqual(completed.duration_minutes, (45 * 60) + 30)

    def test_record_work_only_while_in_progress(self):
        request = self.create_request()
        with self.assertRaisesRegex(ValidationError, "IN_PROGRESS"):
            self.service.record_work(request.id, {"diagnosis": "x"})

        in_progress = self.make_in_progress(
            equipment_id=self.equipment2.id,
            reported_at="2025-01-20 09:00:00",
        )
        for payload in (
            {},
            {"notes": "no work details"},
            {"repair_cost": -1},
            {"repair_date": "20/01/2025"},
            {"bogus": 1},
            None,
        ):
            with self.assertRaises(ValidationError):
                self.service.record_work(in_progress.id, payload)
        first = self.service.record_work(
            in_progress.id, {"diagnosis": "First", "notes": "step 1"}
        )
        second = self.service.record_work(
            in_progress.id, {"work_performed": "Second"}
        )
        self.assertEqual(first.diagnosis, "First")
        self.assertEqual(second.work_performed, "Second")
        self.assertEqual(second.status, "IN_PROGRESS")
        self.assertEqual(
            self.event_types(in_progress.id)[-2:],
            ["WORK_RECORDED", "WORK_RECORDED"],
        )

        completed = self.service.complete_maintenance(
            in_progress.id,
            {
                "repair_result": "Done",
                "completed_at": "2025-01-21 12:00:00",
            },
        )
        with self.assertRaisesRegex(ValidationError, "IN_PROGRESS"):
            self.service.record_work(completed.id, {"diagnosis": "too late"})
        self.assertEqual(
            self.event_types(completed.id)[-1], "COMPLETED"
        )

    def test_complete_validation_errors_leave_state_unchanged(self):
        request = self.make_in_progress()
        for payload in (
            "not a dict",
            {"repair_result": " "},
            {"repair_result": "Fixed", "completed_at": "2025-01-10 10:59:59"},
            {"repair_result": "Fixed", "repair_cost": -2},
            {"repair_result": "Fixed", "extra": 1},
        ):
            with self.assertRaises(ValidationError):
                self.service.complete_maintenance(request.id, payload)
        stored = self.service.get_maintenance_request(request.id)
        self.assertEqual(stored.status, "IN_PROGRESS")
        self.assertIsNone(stored.completed_at)
        self.assertEqual(
            self.equipment_repository.get(self.equipment.id).status,
            "IN_REPAIR",
        )
        self.assertEqual(self.event_types(request.id)[-1], "STARTED")
        with self.assertRaises(NotFoundError):
            self.service.complete_maintenance(999, {"repair_result": "x"})

    def test_complete_rejects_inconsistent_equipment_and_rolls_back_failure(self):
        request = self.make_in_progress()
        equipment = self.equipment_repository.get(self.equipment.id)
        self.equipment_repository.update(replace(equipment, status="IN_STOCK"))
        with self.assertRaisesRegex(ValidationError, "IN_REPAIR"):
            self.service.complete_maintenance(
                request.id, self.completion_data()
            )
        stored = self.service.get_maintenance_request(request.id)
        self.assertEqual(stored.status, "IN_PROGRESS")
        self.assertEqual(self.event_types(request.id)[-1], "STARTED")

        # Restore consistent equipment then force the final equipment write
        # to fail: request update and COMPLETED event must roll back.
        self.equipment_repository.update(replace(equipment, status="IN_REPAIR"))
        with patch.object(
            self.equipment_repository,
            "update",
            side_effect=RuntimeError("simulated equipment update failure"),
        ):
            with self.assertRaises(RuntimeError):
                self.service.complete_maintenance(
                    request.id, self.completion_data()
                )
        stored = self.service.get_maintenance_request(request.id)
        self.assertEqual(stored.status, "IN_PROGRESS")
        self.assertIsNone(stored.completed_at)
        self.assertIsNone(stored.repair_result)
        self.assertEqual(self.event_types(request.id)[-1], "STARTED")
        self.assertEqual(
            self.equipment_repository.get(self.equipment.id).status,
            "IN_REPAIR",
        )

    def test_cancel_open_request_frees_equipment(self):
        request = self.create_request()
        cancelled = self.service.cancel_maintenance(
            request.id,
            {"cancelled_at": "2025-01-10 09:30:00", "notes": "Duplicate"},
        )
        self.assertEqual(cancelled.status, "CANCELLED")
        self.assertEqual(cancelled.cancelled_at, "2025-01-10 09:30:00")
        self.assertIsNone(cancelled.started_at)
        self.assertEqual(
            self.equipment_repository.get(self.equipment.id).status,
            "IN_STOCK",
        )
        events = self.service.get_maintenance_events(request.id)
        self.assertEqual(
            (events[-1].from_status, events[-1].to_status),
            ("OPEN", "CANCELLED"),
        )
        self.assertEqual(events[-1].notes, "Duplicate")

        # Terminal: no further workflow change is allowed.
        with self.assertRaisesRegex(ValidationError, "terminal"):
            self.start_request(request.id)
        with self.assertRaisesRegex(ValidationError, "terminal"):
            self.service.complete_maintenance(
                request.id, self.completion_data()
            )
        with self.assertRaisesRegex(ValidationError, "terminal"):
            self.service.cancel_maintenance(request.id, {})
        self.assertEqual(
            self.service.get_maintenance_request(request.id).status,
            "CANCELLED",
        )
        self.assertEqual(len(self.service.get_maintenance_events(request.id)), 2)

    def test_cancel_in_progress_keeps_history_and_frees_equipment(self):
        request = self.make_in_progress()
        cancelled = self.service.cancel_maintenance(
            request.id,
            {"cancelled_at": "2025-01-10 12:00:00", "notes": "Beyond repair"},
        )
        self.assertEqual(cancelled.status, "CANCELLED")
        self.assertEqual(cancelled.started_at, "2025-01-10 11:00:00")
        self.assertEqual(cancelled.cancelled_at, "2025-01-10 12:00:00")
        self.assertEqual(
            self.equipment_repository.get(self.equipment.id).status,
            "IN_STOCK",
        )
        events = self.service.get_maintenance_events(request.id)
        self.assertEqual(
            (events[-1].from_status, events[-1].to_status),
            ("IN_PROGRESS", "CANCELLED"),
        )
        with self.assertRaises(ValidationError):
            self.service.complete_maintenance(
                request.id, self.completion_data()
            )

    def test_cancel_validation_and_rollback(self):
        request = self.make_in_progress()
        for payload in (
            "not a dict",
            {"cancelled_at": "2025-01-10 08:00:00"},
            {"cancelled_at": "2025-01-10 10:59:59"},
            {"cancelled_at": "2025-01-10 12:00:00", "extra": 1},
        ):
            with self.assertRaises(ValidationError):
                self.service.cancel_maintenance(request.id, payload)
        self.assertEqual(
            self.service.get_maintenance_request(request.id).status,
            "IN_PROGRESS",
        )
        with self.assertRaises(NotFoundError):
            self.service.cancel_maintenance(999, {})

        with patch.object(
            self.equipment_repository,
            "update",
            side_effect=RuntimeError("simulated failure"),
        ):
            with self.assertRaises(RuntimeError):
                self.service.cancel_maintenance(
                    request.id, {"cancelled_at": "2025-01-10 12:00:00"}
                )
        stored = self.service.get_maintenance_request(request.id)
        self.assertEqual(stored.status, "IN_PROGRESS")
        self.assertIsNone(stored.cancelled_at)
        self.assertEqual(self.event_types(request.id)[-1], "STARTED")
        self.assertEqual(
            self.equipment_repository.get(self.equipment.id).status,
            "IN_REPAIR",
        )

    def test_cancel_rejects_inconsistent_equipment_status(self):
        request = self.create_request()
        equipment = self.equipment_repository.get(self.equipment.id)
        self.equipment_repository.update(replace(equipment, status="IN_STOCK"))
        with self.assertRaisesRegex(ValidationError, "IN_REPAIR"):
            self.service.cancel_maintenance(
                request.id, {"cancelled_at": "2025-01-10 10:00:00"}
            )
        self.assertEqual(
            self.service.get_maintenance_request(request.id).status, "OPEN"
        )
        self.assertEqual(self.event_count(), 1)

    def test_new_request_allowed_after_cancel_and_complete(self):
        first = self.create_request()
        self.service.cancel_maintenance(
            first.id, {"cancelled_at": "2025-01-10 10:00:00"}
        )
        second = self.make_in_progress(reported_at="2025-01-10 12:00:00")
        self.service.complete_maintenance(
            second.id,
            self.completion_data(completed_at="2025-01-11 12:00:00"),
        )
        third = self.create_request(reported_at="2025-01-12 09:00:00")
        history = self.service.get_equipment_maintenance_history(
            self.equipment.id
        )
        self.assertEqual(
            [item.request.id for item in history],
            [third.id, second.id, first.id],
        )
        self.assertEqual(
            [item.request.status for item in history],
            ["OPEN", "COMPLETED", "CANCELLED"],
        )


class HistoryQueryTests(MaintenanceServiceTestCase):
    """Tests for maintenance history queries and service read methods."""

    def setUp(self):
        super().setUp()
        # r1: COMPLETED, tech1, requester, Jan 10, PREVENTIVE/LOW
        self.r1 = self.create_request(
            category="PREVENTIVE",
            priority="LOW",
            reported_at="2025-01-10 09:00:00",
        )
        self.assign_technician(
            self.r1.id, technician_id=self.technician.id,
            assigned_at="2025-01-10 09:30:00"
        )
        self.start_request(
            self.r1.id, started_at="2025-01-10 10:00:00"
        )
        self.service.complete_maintenance(
            self.r1.id,
            self.completion_data(completed_at="2025-01-10 12:00:00"),
        )

        # r2: CANCELLED, tech2, requester other_technician, Feb 1,
        # CORRECTIVE/HIGH
        self.r2 = self.create_request(
            category="CORRECTIVE",
            priority="HIGH",
            reported_at="2025-02-01 09:00:00",
            requested_by_employee_id=self.other_technician.id,
        )
        self.assign_technician(
            self.r2.id, technician_id=self.other_technician.id,
            assigned_at="2025-02-01 09:30:00"
        )
        self.start_request(self.r2.id, started_at="2025-02-01 10:00:00")
        self.service.cancel_maintenance(
            self.r2.id,
            {"cancelled_at": "2025-02-01 12:00:00", "notes": "Not needed"},
        )

        # r3: OPEN on equipment2, Feb 10, EMERGENCY/MEDIUM, no technician
        self.r3 = self.create_request(
            equipment_id=self.equipment2.id,
            category="EMERGENCY",
            priority="MEDIUM",
            reported_at="2025-02-10 09:00:00",
            requested_by_employee_id=self.requester.id,
        )

        # r4: OPEN on equipment, Feb 15, INSPECTION/LOW; assigned tech1 then
        # reassigned to tech2 (both must appear in technician history).
        self.r4 = self.create_request(
            category="INSPECTION",
            priority="LOW",
            reported_at="2025-02-15 09:00:00",
            requested_by_employee_id=self.requester.id,
        )
        self.assign_technician(
            self.r4.id, technician_id=self.technician.id,
            assigned_at="2025-02-15 09:30:00"
        )
        self.assign_technician(
            self.r4.id, technician_id=self.other_technician.id,
            assigned_at="2025-02-15 10:00:00"
        )

    def ids(self, details):
        return [item.request.id for item in details]

    def test_list_history_filters(self):
        service = self.service
        self.assertEqual(
            self.ids(service.list_maintenance_history()),
            [self.r4.id, self.r3.id, self.r2.id, self.r1.id],
        )
        self.assertEqual(
            self.ids(service.list_maintenance_history({"equipment_id": self.equipment.id})),
            [self.r4.id, self.r2.id, self.r1.id],
        )
        self.assertEqual(
            self.ids(service.list_maintenance_history(status="OPEN")),
            [self.r4.id, self.r3.id],
        )
        self.assertEqual(
            self.ids(service.list_maintenance_history({"status": "COMPLETED"})),
            [self.r1.id],
        )
        self.assertEqual(
            self.ids(service.list_maintenance_history({"status": "CANCELLED"})),
            [self.r2.id],
        )
        self.assertEqual(
            self.ids(service.list_maintenance_history(priority="LOW")),
            [self.r4.id, self.r1.id],
        )
        self.assertEqual(
            self.ids(service.list_maintenance_history(category="EMERGENCY")),
            [self.r3.id],
        )
        self.assertEqual(
            self.ids(service.list_maintenance_history({"priority": "HIGH", "category": "CORRECTIVE"})),
            [self.r2.id],
        )
        self.assertEqual(
            self.ids(service.list_maintenance_history(technician_id=self.technician.id)),
            [self.r4.id, self.r1.id],
        )
        self.assertEqual(
            self.ids(service.list_maintenance_history(technician_id=self.other_technician.id)),
            [self.r4.id, self.r2.id],
        )
        self.assertEqual(
            self.ids(service.list_maintenance_history(requested_by_employee_id=self.requester.id)),
            [self.r4.id, self.r3.id, self.r1.id],
        )
        self.assertEqual(
            self.ids(
                service.list_maintenance_history(
                    {"date_from": "2025-02-01", "date_to": "2025-02-10"}
                )
            ),
            [self.r3.id, self.r2.id],
        )
        self.assertEqual(
            self.ids(
                service.list_maintenance_history(
                    {
                        "equipment_id": self.equipment.id,
                        "status": "OPEN",
                        "priority": "LOW",
                        "category": "INSPECTION",
                        "technician_id": self.other_technician.id,
                    }
                )
            ),
            [self.r4.id],
        )
        self.assertEqual(
            service.list_maintenance_history(
                {"equipment_id": self.equipment2.id, "status": "COMPLETED"}
            ),
            [],
        )

    def test_convenience_history_methods_and_details(self):
        service = self.service
        self.assertEqual(
            self.ids(service.get_equipment_maintenance_history(self.equipment.id)),
            [self.r4.id, self.r2.id, self.r1.id],
        )
        self.assertEqual(
            self.ids(service.get_technician_maintenance_history(self.technician.id)),
            [self.r4.id, self.r1.id],
        )
        self.assertEqual(
            self.ids(service.get_technician_maintenance_history(self.other_technician.id)),
            [self.r4.id, self.r2.id],
        )
        self.assertEqual(
            service.get_active_maintenance_request_for_equipment(
                self.equipment.id
            ).id,
            self.r4.id,
        )
        details = service.get_maintenance_details(self.r1.id)
        self.assertEqual(details.request.id, self.r1.id)
        self.assertEqual(details.asset_code, "LT-0001")
        self.assertEqual(details.requester_name, "Requester One")
        self.assertEqual(details.technician_name, "Technician One")
        events = service.get_maintenance_events(self.r2.id)
        self.assertEqual(
            [event.event_type for event in events],
            [
                "CREATED",
                "TECHNICIAN_ASSIGNED",
                "STARTED",
                "CANCELLED",
            ],
        )
        self.assertEqual(
            (events[-1].from_status, events[-1].to_status),
            ("IN_PROGRESS", "CANCELLED"),
        )
        self.assertEqual(events[-1].notes, "Not needed")

    def test_history_validation_and_missing_records(self):
        service = self.service
        with self.assertRaises(NotFoundError):
            service.get_equipment_maintenance_history(999)
        with self.assertRaises(NotFoundError):
            service.get_technician_maintenance_history(999)
        with self.assertRaises(NotFoundError):
            service.get_maintenance_request(999)
        with self.assertRaises(NotFoundError):
            service.get_maintenance_details(999)
        with self.assertRaises(NotFoundError):
            service.get_maintenance_events(999)
        with self.assertRaises(NotFoundError):
            service.get_active_maintenance_request_for_equipment(999)

        for invalid in (0, -1, "abc", None, True):
            with self.assertRaises(ValidationError):
                service.get_maintenance_request(invalid)
        for invalid_filters in (
            "not a dict",
            {"status": "UNKNOWN"},
            {"priority": "URGENT"},
            {"category": "REPAIR"},
            {"unknown_filter": "x"},
            {"date_from": "2025-03-01", "date_to": "2025-02-01"},
            {"date_from": "bad"},
            {"equipment_id": 0},
        ):
            with self.assertRaises(ValidationError):
                service.list_maintenance_history(invalid_filters)


if __name__ == "__main__":
    unittest.main()
