# SPDX-License-Identifier: AGPL-3.0-only
"""Flash discounts on empty trips home: list after an airport drop-off, riders get a discounted offer."""
import unittest
from datetime import datetime, timedelta, timezone

from backend.app import Problem
from backend.community_market import DEMO_ACTORS, CommunityMarket, breakdown
from backend.community_store import SQLiteMarket
from backend.empty_legs import flash_fare


class EmptyLegs(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 18, 12, tzinfo=timezone.utc)
        self.market = CommunityMarket(lambda: self.now)
        self.n = 0

    def call(self, actor, path, body=None):
        self.n += 1
        if body is not None and not path.endswith("/accept"):
            body.setdefault("request_id", f"empty-leg-{self.n:04d}")
        return self.market.dispatch("POST" if body is not None else "GET", path, DEMO_ACTORS[actor], body or {})[1]

    def book(self, rider, minutes, origin, dest):
        return self.call(rider, "/itineraries", {"origin_id": origin, "destination_id": dest, "return_at": None, "vehicle": "SEDAN",
                         "seats": 1, "bags": 1, "pickup_at": (self.now + timedelta(minutes=minutes)).isoformat()})["ride_ids"][0]

    def view(self, rider, rid):
        return next(r for r in self.call(rider, "/requests") if r["id"] == rid)

    def offers(self, rider, rid):
        return self.call(rider, f"/requests/{rid}/offers")

    def drop_off_at_iah(self, driver="driver-a"):
        """driver takes a Katy → IAH ride and finishes it; the clock ends just after drop-off."""
        rid = self.book("rider-a", 60, "v1-katy-0", "v1-iah-0")
        inv = next(i for i in self.call(driver, "/invitations") if i["zone"] == "Katy" and i["direction"] == "TO_AIRPORT")
        offer = self.call(driver, f"/invitations/{inv['invitation_id']}/bid", {"driver_fare_cents": inv["suggested_fare_cents"]})
        self.call("rider-a", f"/requests/{rid}/accept", {"offer_id": offer["offer_id"]})
        self.now += timedelta(minutes=60)
        for stage in ("EN_ROUTE", "ARRIVED"):
            self.call(driver, f"/requests/{rid}/driver-stage", {"expected_version": self.view("rider-a", rid)["version"], "stage": stage})
        pin = self.call("rider-a", f"/requests/{rid}/issue-pin", {"expected_version": self.view("rider-a", rid)["version"], "identity_matched": True})["pin"]
        self.call(driver, f"/requests/{rid}/start", {"expected_version": self.view("rider-a", rid)["version"], "pin": pin})
        self.now += timedelta(minutes=60)
        self.call(driver, f"/requests/{rid}/complete", {"expected_version": self.view("rider-a", rid)["version"]})
        return rid

    def list_trip(self, anchor, driver="driver-a", percent=20, wait=45, zone="Katy", **extra):
        return self.call(driver, "/empty-legs", {"anchor_id": anchor, "zone": zone, "discount_percent": percent,
                                                 "wait_min": wait, "at_airport": True, **extra})

    def test_riders_see_the_listing_and_get_a_discounted_offer(self):
        listing = self.list_trip(self.drop_off_at_iah())
        self.assertEqual((listing["status"], listing["offers_sent"], listing["paused"]), ("OPEN", 0, False))
        shown = self.call("rider-b", "/empty-legs")
        self.assertEqual([(x["airport"], x["zone"], x["discount_percent"]) for x in shown], [("IAH", "Katy", 20)])
        self.assertLess(shown[0]["flash_total_cents"], shown[0]["regular_total_cents"])
        self.assertNotIn("driver", str(shown), "riders never see who listed it")
        rid = self.book("rider-b", 20, "v1-iah-0", "v1-katy-1")
        flash = [o for o in self.offers("rider-b", rid) if o["pricing"].get("flash_discount_percent")]
        self.assertEqual(len(flash), 1)
        pricing = flash[0]["pricing"]
        self.assertEqual(pricing["driver_fare_cents"], flash_fare(pricing["suggested_fare_cents"], 20))
        self.assertEqual(pricing["regular_total_cents"], breakdown(pricing["suggested_fare_cents"], "IAH", collection="IN_APP")["total_cents"])
        self.assertEqual(flash[0]["driver_label"], "driver-a")
        mine = next(i for i in self.call("driver-a", "/invitations") if i["zone"] == "Katy" and i["direction"] == "FROM_AIRPORT")
        self.assertEqual(mine["my_offer"]["flash_discount_percent"], 20, "the driver sees it as their flash offer")

    def test_waiting_requests_get_an_offer_when_the_listing_starts(self):
        anchor = self.drop_off_at_iah()
        waiting = self.book("rider-b", 30, "v1-iah-1", "v1-katy-0")
        self.assertFalse([o for o in self.offers("rider-b", waiting) if o["pricing"].get("flash_discount_percent")])
        self.list_trip(anchor, percent=30)
        flash = [o for o in self.offers("rider-b", waiting) if o["pricing"].get("flash_discount_percent")]
        self.assertEqual(flash[0]["pricing"]["flash_discount_percent"], 30)

    def test_only_matching_rides_get_an_offer(self):
        self.list_trip(self.drop_off_at_iah(), wait=30)
        other_area = self.book("rider-b", 20, "v1-iah-0", "v1-sugar-land-0")
        other_airport = self.book("rider-b", 20, "v1-hou-0", "v1-katy-0")
        to_airport = self.book("rider-b", 20, "v1-katy-0", "v1-iah-0")
        too_late = self.book("rider-b", 40, "v1-iah-0", "v1-katy-0")
        for rid in (other_area, other_airport, to_airport, too_late):
            self.assertFalse([o for o in self.offers("rider-b", rid) if o["pricing"].get("flash_discount_percent")], rid)

    def test_first_accept_ends_the_listing(self):
        listing = self.list_trip(self.drop_off_at_iah())
        one = self.book("rider-b", 20, "v1-iah-0", "v1-katy-0")
        two = self.book("rider-a", 25, "v1-iah-1", "v1-katy-1")
        o1 = next(o for o in self.offers("rider-b", one) if o["pricing"].get("flash_discount_percent"))
        self.assertTrue([o for o in self.offers("rider-a", two) if o["pricing"].get("flash_discount_percent")])
        ride = self.call("rider-b", f"/requests/{one}/accept", {"offer_id": o1["offer_id"]})
        self.assertEqual((ride["status"], ride["driver"]), ("ASSIGNED", "driver-a"))
        self.assertEqual(ride["locked_pricing"]["flash_discount_percent"], 20)
        self.assertFalse([o for o in self.offers("rider-a", two) if o["pricing"].get("flash_discount_percent")],
                         "the driver's other flash offers are withdrawn")
        self.assertEqual(self.call("rider-b", "/empty-legs"), [])
        mine = self.call("driver-a", "/empty-legs/mine")[0]
        self.assertEqual((mine["listing_id"], mine["status"], mine["taken_ride_id"]), (listing["listing_id"], "TAKEN", one))

    def test_driver_can_end_it_and_it_expires(self):
        anchor = self.drop_off_at_iah()
        listing = self.list_trip(anchor, wait=30)
        rid = self.book("rider-b", 20, "v1-iah-0", "v1-katy-0")
        ended = self.call("driver-a", f"/empty-legs/{listing['listing_id']}/end", {})
        self.assertEqual(ended["status"], "ENDED")
        self.assertFalse([o for o in self.offers("rider-b", rid) if o["pricing"].get("flash_discount_percent")])
        self.assertEqual(self.call("rider-a", "/empty-legs"), [])
        # A new listing, left to run out.
        self.now += timedelta(minutes=1)
        again = self.list_trip(anchor, wait=30)
        self.assertEqual(again["status"], "OPEN")
        self.now += timedelta(minutes=31)
        self.assertEqual(self.call("driver-a", "/empty-legs/mine")[0]["status"], "EXPIRED")

    def test_who_can_list(self):
        anchor = self.drop_off_at_iah()
        for bad, message in (({"at_airport": False}, "still at the airport"), ({"discount_percent": 50}, "10, 20 or 30"),
                             ({"wait_min": 90}, "30, 45 or 60"), ({"zone": "Atlantis"}, "zone")):
            with self.assertRaises(Problem) as e:
                self.call("driver-a", "/empty-legs", {"anchor_id": anchor, "zone": "Katy", "discount_percent": 20,
                                                      "wait_min": 45, "at_airport": True, **bad})
            self.assertIn(message, str(e.exception.args), bad)
        with self.assertRaises(Problem):
            self.list_trip(anchor, driver="driver-b")  # not their drop-off
        self.list_trip(anchor)
        with self.assertRaises(Problem):
            self.list_trip(anchor)  # one open listing at a time
        self.now += timedelta(minutes=31)
        self.call("driver-a", f"/empty-legs/{self.call('driver-a', '/empty-legs/mine')[0]['listing_id']}/end", {})
        with self.assertRaises(Problem):
            self.list_trip(anchor)  # more than 30 minutes after the drop-off

    def test_an_unavailable_driver_is_paused_and_hidden(self):
        listing = self.list_trip(self.drop_off_at_iah())
        state = self.call("driver-a", "/availability")
        self.call("driver-a", "/availability", {"available": False, "until": None, "expected_version": state["version"]})
        self.assertEqual(self.call("rider-b", "/empty-legs"), [])
        self.assertTrue(self.call("driver-a", "/empty-legs/mine")[0]["paused"])
        rid = self.book("rider-b", 20, "v1-iah-0", "v1-katy-0")
        self.assertFalse([o for o in self.offers("rider-b", rid) if o["pricing"].get("flash_discount_percent")])
        self.assertEqual(listing["status"], "OPEN")

    def test_flash_ride_completes_at_the_discounted_fare(self):
        self.list_trip(self.drop_off_at_iah(), percent=10)
        rid = self.book("rider-b", 20, "v1-iah-0", "v1-katy-0")
        o = next(o for o in self.offers("rider-b", rid) if o["pricing"].get("flash_discount_percent"))
        self.call("rider-b", f"/requests/{rid}/accept", {"offer_id": o["offer_id"]})
        self.now += timedelta(minutes=20)
        for stage in ("EN_ROUTE", "ARRIVED"):
            self.call("driver-a", f"/requests/{rid}/driver-stage", {"expected_version": self.view("rider-b", rid)["version"], "stage": stage})
        pin = self.call("rider-b", f"/requests/{rid}/issue-pin", {"expected_version": self.view("rider-b", rid)["version"], "identity_matched": True})["pin"]
        self.call("driver-a", f"/requests/{rid}/start", {"expected_version": self.view("rider-b", rid)["version"], "pin": pin})
        self.now += timedelta(minutes=60)
        self.call("driver-a", f"/requests/{rid}/complete", {"expected_version": self.view("rider-b", rid)["version"]})
        done = self.view("rider-b", rid)
        self.assertEqual(done["status"], "COMPLETED")
        self.assertEqual(done["locked_pricing"]["driver_fare_cents"], o["pricing"]["driver_fare_cents"])
        self.assertEqual(done["locked_pricing"]["driver_payout_cents"], o["pricing"]["driver_payout_cents"])


class SavedListings(EmptyLegs):
    """The same journeys on the saved (SQLite) demo database, reopened between steps."""
    def setUp(self):
        import tempfile
        from pathlib import Path
        super().setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "demo.sqlite3"
        self.market = SQLiteMarket(self.path, lambda: self.now)

    def test_a_listing_survives_a_restart(self):
        listing = self.list_trip(self.drop_off_at_iah())
        self.market = SQLiteMarket(self.path, lambda: self.now)
        self.assertEqual([x["listing_id"] for x in self.call("rider-b", "/empty-legs")], [listing["listing_id"]])
        rid = self.book("rider-b", 20, "v1-iah-0", "v1-katy-0")
        self.market = SQLiteMarket(self.path, lambda: self.now)
        self.assertEqual([o["pricing"].get("flash_discount_percent") for o in self.offers("rider-b", rid)], [20])


if __name__ == "__main__":
    unittest.main()
