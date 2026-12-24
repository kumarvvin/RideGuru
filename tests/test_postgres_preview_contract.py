# SPDX-License-Identifier: AGPL-3.0-only
"""Pure contract tests; no service/network claim."""
from datetime import timezone
import unittest
from uuid import uuid4

from backend.postgres_protected_preview import parse_preview_command
from backend.postgres_reservations import ReservationError


class PreviewCommandContractTests(unittest.TestCase):
    def err(self, code, action, fields):
        with self.assertRaises(ReservationError) as ex:
            parse_preview_command(action, fields)
        self.assertEqual(ex.exception.code, code)

    def test_only_exact_actions_and_fields(self):
        ride = str(uuid4())
        self.assertEqual(parse_preview_command("discover", {"ride_id": ride, "version": 1, "limit": 1}),
                         (ride, 1, 1))
        for action in ("migrate", "provision_test_account", "record_capture", "__dict__", None, []):
            self.err("UNKNOWN_ACTION", action, {})
        for bad in ({"ride_id": ride, "version": 1, "limit": 1, "driver_id": str(uuid4())},
                    {"ride_id": ride, "version": 1, "limit": 1, "token": "caller"},
                    {"ride_id": ride, "version": 1, "limit": 1, "synthetic": False},
                    {"ride_id": ride, "version": 1}, []):
            self.err("INVALID_FIELDS", "discover", bad)

    def test_aware_time_and_bounded_numbers(self):
        req = {"key": str(uuid4()), "start": "2030-01-01T12:00:00-06:00",
               "end": "2030-01-01T13:00:00-06:00", "seats": 2}
        _, start, end, seats = parse_preview_command("request", req)
        self.assertEqual((start.hour, end.hour, seats, start.tzinfo), (18, 19, 2, timezone.utc))
        self.err("INVALID_TIME", "request", {**req, "start":"2030-01-01T12:00:00"})
        self.err("INVALID_TIME", "request", {**req, "end":"bad"})
        self.err("INVALID_NUMBER", "request", {**req, "seats":True})
        self.err("INVALID_NUMBER", "request", {**req, "seats":7})

    def test_only_server_catalog_and_no_gps_or_payment_evidence(self):
        self.assertEqual(parse_preview_command("publish_catalog", {"location":"IAH", "epoch":1}),
                         ("IAH", 1))
        self.err("INVALID_FIELDS", "publish_catalog", {"location":"IAH", "epoch":1, "lat":29.9})
        self.err("INVALID_FIELDS", "publish_catalog", {"location":"arbitrary address", "epoch":1})
        self.err("INVALID_FIELDS", "reserve", {"key":str(uuid4()), "ride_id":str(uuid4()),
                 "version":1, "offer_id":str(uuid4()), "authorized":True})
        self.err("INVALID_PIN", "start_ride", {"key":str(uuid4()), "ride_id":str(uuid4()),
                 "version":4, "pin":"１２３４５６"})

    def test_capture_is_not_a_client_command_or_field(self):
        complete = {"key":str(uuid4()), "ride_id":str(uuid4()), "version":5}
        self.assertEqual(parse_preview_command("complete_ride",complete),
                         (complete["key"],complete["ride_id"],5))
        for field,value in (("capture_reference",str(uuid4())),("amount_cents",7500),
                            ("currency","USD"),("payment_status","CAPTURED_TEST"),
                            ("captured_at","2030-01-01T18:00:00Z")):
            self.err("INVALID_FIELDS","complete_ride",{**complete,field:value})
        for action in ("authorize_test","capture_test","record_payment"):
            self.err("UNKNOWN_ACTION",action,{})
