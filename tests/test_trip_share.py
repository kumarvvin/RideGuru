# SPDX-License-Identifier: AGPL-3.0-only
"""Trip link for family: rider-only, read-only, no rider details or price, ends at drop-off."""
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from backend.app import Problem
from backend.community_market import DEMO_ACTORS, CommunityMarket
from backend.community_store import SQLiteMarket


class TripShare(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 18, 12, tzinfo=timezone.utc)
        self.market = CommunityMarket(lambda: self.now)
        self.n = 0

    def key(self):
        self.n += 1
        return f"share-test-{self.n:04d}"

    def call(self, actor, path, body=None):
        return self.market.dispatch("POST" if body is not None else "GET", path, DEMO_ACTORS.get(actor), body or {})

    def booked(self, minutes=60):
        rid = self.call("rider-a", "/itineraries", {"request_id": self.key(), "origin_id": "v1-katy-0", "destination_id": "v1-iah-0",
                        "pickup_at": (self.now + timedelta(minutes=minutes)).isoformat(), "return_at": None,
                        "vehicle": "SEDAN", "seats": 1, "bags": 1})[1]["ride_ids"][0]
        inv = self.call("driver-a", "/invitations")[1][0]
        self.call("driver-a", f"/invitations/{inv['invitation_id']}/bid", {"request_id": self.key(), "driver_fare_cents": inv["suggested_fare_cents"]})
        offer = self.call("rider-a", f"/requests/{rid}/offers")[1][0]
        self.call("rider-a", f"/requests/{rid}/accept", {"offer_id": offer["offer_id"]})
        return rid

    def follow(self, token):
        return self.market.dispatch("GET", "/public/trip/" + token, None, {})

    def test_family_sees_progress_not_the_rider(self):
        rid = self.booked()
        status, link = self.call("rider-a", f"/requests/{rid}/share", {"request_id": self.key()})
        self.assertEqual(status, 201)
        self.assertEqual(link["path"], "/t/" + link["token"])
        status, view = self.follow(link["token"])
        self.assertEqual((status, view["status"], view["from_area"], view["to_area"]), (200, "ASSIGNED", "Katy", "IAH"))
        self.assertEqual(view["driver"]["label"], "driver-a")
        self.assertIsNone(view["car"])
        text = str(view)
        for private in ("rider-a", "passenger", "pricing", "cents", "pin", rid):
            self.assertNotIn(private, text)
        self.assertTrue(self.call("rider-a", f"/requests/{rid}/share")[1]["active"])

    def test_only_the_rider_shares(self):
        rid = self.booked()
        for actor in ("rider-b", "driver-a"):
            with self.assertRaises(Problem) as err:
                self.call(actor, f"/requests/{rid}/share", {"request_id": self.key()})
            self.assertEqual(err.exception.status, 404)

    def test_link_ends_at_drop_off(self):
        rid = self.booked(minutes=1)
        token = self.call("rider-a", f"/requests/{rid}/share", {"request_id": self.key()})[1]["token"]
        r = self.market._requests[rid]
        r.update(status="COMPLETED", completed_at=self.now.isoformat())  # drop-off
        self.assertEqual(self.follow(token)[1], {"status": "ENDED", "policy_version": "rideguru-trip-link-v1"})
        r["status"] = "IN_PROGRESS"
        self.assertEqual(self.follow(token)[0], 404, "once ended, the link never comes back")

    def test_stop_and_replace(self):
        rid = self.booked()
        first = self.call("rider-a", f"/requests/{rid}/share", {"request_id": self.key()})[1]["token"]
        second = self.call("rider-a", f"/requests/{rid}/share", {"request_id": self.key()})[1]["token"]
        self.assertEqual(self.follow(first)[0], 404)
        self.assertEqual(self.follow(second)[0], 200)
        self.call("rider-a", f"/requests/{rid}/share-stop", {"request_id": self.key()})
        self.assertEqual(self.follow(second)[0], 404)
        self.assertFalse(self.call("rider-a", f"/requests/{rid}/share")[1]["active"])

    def test_expires_after_twelve_hours(self):
        rid = self.booked()
        token = self.call("rider-a", f"/requests/{rid}/share", {"request_id": self.key()})[1]["token"]
        self.now += timedelta(hours=12)
        self.assertEqual(self.follow(token)[1]["status"], "ENDED")

    def test_bad_tokens(self):
        with self.assertRaises(Problem):
            self.follow("../ledger")
        self.assertEqual(self.follow("A" * 22)[0], 404)

    def test_only_a_digest_is_stored_and_pilot_shows_the_shared_car(self):
        from tests.test_community_pilot import PilotTests
        case = PilotTests("setUp")
        case.setUp()
        try:
            r = case.assigned()
            link = case.post("rider-test", f"/requests/{r['id']}/share", {"request_id": case.token()}, 201)
            _, view = case.market.pilot_dispatch("GET", "/public/trip/" + link["token"], None, {})
            self.assertIsNone(view["car"])
            case.post("driver-test", f"/requests/{r['id']}/location-consent", {"share": True})
            case.post("driver-test", f"/requests/{r['id']}/location", {"lat": 29.78, "lon": -95.82, "accuracy_m": 15,
                      "observed_at": case.market.clock().isoformat(), "source": "SIMULATOR"})
            _, view = case.market.pilot_dispatch("GET", "/public/trip/" + link["token"], None, {})
            self.assertEqual((view["car"]["lat"], view["car"]["lon"]), (29.78, -95.82))
            rows = "\n".join(str(x) for x in sqlite3.connect(case.market.path).execute("SELECT * FROM entities"))
            self.assertNotIn(link["token"], rows)
        finally:
            case.doCleanups()


if __name__ == "__main__":
    unittest.main()


class TripPage(unittest.TestCase):
    def test_page_is_self_contained_and_served_for_links_only(self):
        root = Path(__file__).resolve().parents[1]
        page = (root / "web" / "trip.html").read_text()
        self.assertIn('fetch("/public/trip/"', page)
        self.assertIn('<meta name="referrer" content="no-referrer">', page)
        self.assertNotIn("innerHTML", page)
        self.assertNotRegex(page, r'(?:src|href)="https?://')
        for server in ("community_local.py", "pilot_local.py"):
            self.assertIn('re.fullmatch(r"/t/[A-Za-z0-9_-]{22,64}", self.path)', (root / server).read_text())
