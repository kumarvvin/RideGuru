# SPDX-License-Identifier: AGPL-3.0-only
"""Privacy and transaction boundaries of the local trip location service."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from backend.app import Problem
from backend.community_store import SQLiteMarket
from backend.pilot_market import PilotMarket
from backend.pilot_tracking import LocationBuffer


class TripTracking(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 18, tzinfo=timezone.utc)
        self.buffer = LocationBuffer()
        self.market = PilotMarket(lambda: self.now)
        self.market.location_buffer = self.buffer
        self.ride = dict(id="ride", passenger="p", driver="d", status="ASSIGNED", version=5)
        self.market._requests["ride"] = self.ride
        self.point = dict(lat=29.761, lon=-95.369, accuracy_m=15,
                          observed_at=self.now.isoformat(), source="SIMULATOR")

    def send(self, **changes):
        body = dict(self.point, share=True, expected_version=5)
        body.update(changes)
        return self.market.location("d", "driver", "ride", "location-snapshot", "POST", body)

    def see(self):
        return self.market.location("p", "passenger", "ride", "location", "GET", {})[1]

    def test_age_and_exact_expiry(self):
        self.send()
        self.now += timedelta(seconds=29, milliseconds=500)
        self.assertEqual(self.see()["fresh_for_ms"], 500)
        self.assertEqual(self.see()["peer_age_seconds"], 29)
        self.now += timedelta(milliseconds=500)
        self.assertEqual(self.see()["peer_status"], "NOT_SHARED")
        self.assertIsNone(self.see()["peer_location"])

    def test_old_observation_cannot_extend_lifetime(self):
        self.now += timedelta(seconds=25)
        self.send()
        self.assertEqual(self.see()["fresh_for_ms"], 5000)

    def test_single_point_does_not_authorize_continuous_gps(self):
        self.send()
        self.now += timedelta(seconds=2)
        with self.assertRaises(Problem):
            self.buffer.publish("ride", "d", self.now, dict(self.point, observed_at=self.now.isoformat()))

    def test_invalid_payloads_do_not_grant_consent(self):
        for change in (dict(share=1), dict(expected_version=4), dict(lat=True),
                       dict(observed_at="0001-01-01T00:00:00+12:00"), dict(source="DEVICE_TEST")):
            with self.assertRaises(Problem):
                self.send(**change)
            self.assertEqual(self.see()["peer_status"], "NOT_SHARED")

    def test_racing_duplicate(self):
        def attempt(_):
            try:
                return self.buffer.publish("ride", "d", self.now, self.point, snapshot=True)["accepted"]
            except Problem as error:
                return error.status
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(pool.map(attempt, range(2)), [True, 409])

    def test_serious_report_clears_both_even_after_resolution(self):
        self.send()
        self.buffer.consent("ride", "p", self.now, True)
        case = self.market.safety_report("p", "passenger", "ride",
            {"request_id":"report-001", "category":"HARASSMENT"})
        with self.assertRaises(Problem):
            self.see()
        self.market._cases[case["id"]]["status"] = "RESOLVED"
        self.assertEqual(self.see()["peer_status"], "NOT_SHARED")
        self.assertFalse(self.see()["sharing"])

    def test_hold_and_withdrawal(self):
        self.send()
        self.market._cases["other"] = dict(ride_id="other", assignment_driver="d", hold_status="ACTIVE")
        with self.assertRaises(Problem):
            self.see()
        self.assertFalse(self.market.location("d", "driver", "ride", "location-consent",
                                              "POST", {"share":False})[1]["sharing"])

    def test_failed_database_write_never_grants_or_restores(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = SQLiteMarket(Path(tmp)/"pilot.db", lambda: self.now, mode="pilot")
            buffer = store.location_buffer
            def operation(m):
                m.location_buffer.publish("ride", "d", self.now, self.point, snapshot=True)
                m._event("LOCATION_SNAPSHOT_SHARED", "ride", "d")
                return 200, {}
            def fail(*args):
                raise sqlite3.OperationalError("simulated full disk")
            with patch.object(store, "_save_changes", fail):
                with self.assertRaises(sqlite3.OperationalError):
                    store._execute("/requests/ride/location-snapshot", operation)
                self.assertFalse(buffer.view("ride", "d", "p", self.now)["sharing"])
                buffer.consent("ride", "d", self.now, True)
                with self.assertRaises(sqlite3.OperationalError):
                    store._execute("/requests/ride/location-consent",
                        lambda m: (200, m.location_buffer.consent("ride", "d", self.now, False)))
                self.assertFalse(buffer.view("ride", "d", "p", self.now)["sharing"])
