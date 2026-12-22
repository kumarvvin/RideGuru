# SPDX-License-Identifier: AGPL-3.0-only
"""#116: driver businesses in the signed-in synthetic pilot, behind their own switch."""
import time
import tracemalloc
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from backend.community_market import DEMO_ACTORS, CommunityMarket
from backend.driver_business import code_for
from backend.pilot_market import PilotMarket
from tests import test_community_pilot as _base


class PilotBusiness(_base.PilotTests):
    def setUp(self):
        switch = patch.object(PilotMarket, "BUSINESS", True)
        switch.start()
        self.addCleanup(switch.stop)
        super().setUp()
        self.register("driver-two", "driver")
        self.register("rider-two", "passenger")

    def open_business(self, driver, name):
        self.approve(driver)
        self.post(driver, "/preference-consent", {"request_id": self.token(), "enabled": True})
        b = self.get(driver, "/business")
        return self.post(driver, "/business", {"request_id": self.token(), "name": name, "booking_days": 7, "notice_minutes": 60,
                         "buffer_minutes": 15, "max_rides_per_day": 13, "marketplace": "FILL_GAPS", "workdays": [0, 1, 2, 3, 4, 5, 6],
                         "start": "00:00", "end": "23:59", "expected_version": b["version"]})

    def join(self, rider, code, consent=True, expected=200):
        body = {"request_id": self.token(), "code": code}
        if consent is not None:
            body["consent"] = consent
        return self.post(rider, "/my-drivers", body, expected)

    def search(self, driver, query="", after=None, limit=50):
        return self.post(driver, "/business/customers/search", {"query": query, "after": after, "limit": limit})

    def propose(self, driver="driver-test", rider="rider-test", hours=3):
        return self.post(driver, "/business/rides", {"request_id": self.token(), "rider_id": self.actors[rider], "origin_id": "v1-katy-0",
                         "destination_id": "v1-iah-0", "pickup_at": (self.now + timedelta(hours=hours)).isoformat(),
                         "vehicle": "SEDAN", "seats": 1, "bags": 1, "fare_cents": None}, 201)

    def proposal(self, who, pid, path="/ride-proposals"):
        return next(p for p in self.get(who, path) if p["id"] == pid)

    def test_two_businesses_stay_apart_and_joining_needs_consent(self):
        a = self.open_business("driver-test", "Example Cars A")
        b = self.open_business("driver-two", "Example Cars B")
        self.assertNotEqual(a["invite_code"], b["invite_code"])
        self.assertNotEqual(a["invite_code"], code_for(self.actors["driver-test"]))   # can't be worked out from the ID
        self.bad(400, lambda: self.join("rider-test", a["invite_code"], consent=None))
        self.bad(400, lambda: self.join("rider-test", a["invite_code"], consent=False))
        joined = self.join("rider-test", a["invite_code"])
        self.assertEqual([d["business_name"] for d in joined], ["Example Cars A"])
        mine = self.search("driver-test")
        self.assertEqual((mine["total"], mine["customers"][0]["rider_id"]), (1, self.actors["rider-test"]))
        self.post("driver-test", f"/business/customers/{self.actors['rider-test']}/note",
                  {"request_id": self.token(), "note": "Prefers front seat", "tags": ["weekly"], "expected_version": 1})
        # The other business sees nothing of A's customer and can't act on them.
        self.assertEqual(self.search("driver-two")["total"], 0)
        self.assertEqual(self.get("driver-two", "/business/customers"), [])
        self.bad(404, lambda: self.post("driver-two", f"/business/customers/{self.actors['rider-test']}/note",
                                        {"request_id": self.token(), "note": "x", "tags": [], "expected_version": 1}))
        self.bad(409, lambda: self.propose(driver="driver-two"))
        # The rider sees the business, never the owner's note.
        self.assertNotIn("note", str(self.get("rider-test", "/my-drivers")))
        self.bad(404, lambda: self.get("rider-test", "/business/customers"))

    def test_codes_can_be_replaced_and_guessing_is_limited(self):
        a = self.open_business("driver-test", "Example Cars A")
        self.join("rider-test", a["invite_code"])
        new = self.post("driver-test", "/business/invite-code/rotate", {"request_id": self.token()})["invite_code"]
        self.assertNotEqual(new, a["invite_code"])
        self.assertEqual(self.result("rider-two", "POST", "/my-drivers", {"request_id": self.token(), "code": a["invite_code"], "consent": True})[0], 404)   # old code stops working
        self.assertEqual(self.search("driver-test")["total"], 1)           # who already joined stays
        for _ in range(9):
            self.assertEqual(self.result("rider-two", "POST", "/my-drivers", {"request_id": self.token(), "code": "RG-NOTACODE", "consent": True})[0], 404)
        self.bad(429, lambda: self.join("rider-two", new))                  # even the right code, for an hour
        self.now += timedelta(hours=1, minutes=1)
        self.join("rider-two", new)

    def test_proposed_ride_is_booked_only_after_the_rider_pays(self):
        a = self.open_business("driver-test", "Example Cars A")
        self.join("rider-test", a["invite_code"])
        p = self.propose()
        answer = self.post("rider-test", f"/ride-proposals/{p['id']}/confirm", {"request_id": self.token()})
        self.assertEqual(answer["status"], "AWAITING_PAYMENT")
        ride = self.current({"id": answer["ride_ids"][0]})
        self.assertEqual(ride["status"], "REQUESTED")                      # not shown as booked
        days = self.get("driver-test", "/business/calendar")["days"]
        kinds = [x["kind"] for d in days for x in d["items"]]
        self.assertIn("REQUEST", kinds)
        self.assertNotIn("RIDE", kinds)
        offers = self.get("rider-test", f"/requests/{ride['id']}/offers")
        self.assertEqual(len(offers), 1)                                  # only the owner's own offer
        self.checkout(ride, offers[0])
        self.assertEqual(self.proposal("rider-test", p["id"])["status"], "CONFIRMED")
        self.assertEqual(self.proposal("driver-test", p["id"], "/business/rides")["status"], "CONFIRMED")
        self.assertEqual(self.payinfo(ride)["state"], "AUTHORIZED")

    def test_unpaid_proposal_lapses_and_nothing_stays_booked(self):
        a = self.open_business("driver-test", "Example Cars A")
        self.join("rider-test", a["invite_code"])
        p = self.propose(hours=30)
        rid = self.post("rider-test", f"/ride-proposals/{p['id']}/confirm", {"request_id": self.token()})["ride_ids"][0]
        self.now += timedelta(hours=26)   # the owner's offer has lapsed, still before pickup
        self.login("rider-test")          # sessions don't last a day
        self.assertEqual(self.proposal("rider-test", p["id"])["status"], "UNAVAILABLE")
        self.assertEqual(self.current({"id": rid})["status"], "CANCELLED")

    def test_leaving_withdraws_unanswered_rides_and_survives_restart(self):
        a = self.open_business("driver-test", "Example Cars A")
        self.join("rider-test", a["invite_code"])
        p = self.propose()
        self.market = self.reopen()
        self.assertEqual(self.search("driver-test")["total"], 1)
        self.assertEqual(self.get("driver-test", "/business")["invite_code"], a["invite_code"])
        self.post("rider-test", f"/my-drivers/{self.actors['driver-test']}/leave", {"request_id": self.token()})
        self.assertEqual(self.proposal("driver-test", p["id"], "/business/rides")["status"], "WITHDRAWN")
        self.assertEqual(self.search("driver-test")["total"], 0)


for _name in [n for n in dir(_base.PilotTests) if n.startswith("test_")]:
    setattr(PilotBusiness, _name, None)   # those run in test_community_pilot


class CustomerScale(unittest.TestCase):
    """2,000 synthetic customer relationships for one business (no accounts are created)."""

    def test_pages_are_bounded_and_fast(self):
        now = datetime(2026, 12, 17, 12, tzinfo=timezone.utc)
        m = CommunityMarket(lambda: now)
        owner = DEMO_ACTORS["driver-a"][0]
        m._businesses[owner] = {"name": "Example Cars", "version": 1}
        for n in range(2000):
            rider = f"synthetic-rider-{n:04d}"
            m._customers[owner + "|" + rider] = {"driver": owner, "rider": rider, "joined_at": now.isoformat(),
                                                 "note": "", "tags": ["airport"] if n % 10 == 0 else [], "version": 1}
        search = lambda **kw: m.dispatch("POST", "/business/customers/search", DEMO_ACTORS["driver-a"],
                                         {"query": "", "after": None, "limit": 50, **kw})[1]
        seen, after = [], None
        while True:
            page = search(after=after)
            self.assertLessEqual(len(page["customers"]), 50)
            seen += [c["rider_id"] for c in page["customers"]]
            after = page["next_after"]
            if not after:
                break
        self.assertEqual((len(seen), len(set(seen)), page["total"]), (2000, 2000, 2000))
        self.assertEqual(search(query="airport")["matched"], 200)
        times = []
        tracemalloc.start()
        for _ in range(40):
            t = time.perf_counter()
            search(after="synthetic-rider-1000")
            times.append(time.perf_counter() - t)
        peak = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
        times.sort()
        self.assertLess(times[int(len(times) * 0.95)], 0.25)   # generous: shared CI machines
        self.assertLess(peak, 5_000_000)


if __name__ == "__main__":
    unittest.main()
