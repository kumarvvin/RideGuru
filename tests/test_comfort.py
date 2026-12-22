# SPDX-License-Identifier: AGPL-3.0-only
"""Comfort preferences: validated, kept on the ride, shown to invited drivers, and never priced."""
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from backend import comfort
from backend.app import Problem
from backend.community_market import DEMO_ACTORS
from backend.community_store import SQLiteMarket


class ParseTests(unittest.TestCase):
    def test_nothing_asked_keeps_the_plain_ride(self):
        self.assertIsNone(comfort.parse(None))
        self.assertIsNone(comfort.parse({}))
        self.assertIsNone(comfort.parse({"quiet": False, "cabin": "ANY"}))

    def test_only_what_was_asked_is_kept(self):
        self.assertEqual(comfort.parse({"quiet": True, "cabin": "COOL", "pet": False}), {"quiet": True, "cabin": "COOL"})

    def test_rejects_unknown_keys_and_bad_values(self):
        for bad in ([], "quiet", {"smoking": True}, {"quiet": "yes"}, {"quiet": 1}, {"cabin": "HOT"}, {"cabin": None}):
            with self.assertRaises(Problem, msg=repr(bad)) as e:
                comfort.parse(bad)
            self.assertEqual(e.exception.status, 400)


class RideTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.now = datetime(2026, 12, 17, 18, tzinfo=timezone.utc)
        self.store = SQLiteMarket(Path(tmp.name) / "rides.db", lambda: self.now)

    def book(self, key, **extra):
        command = dict(request_id=key, origin_id="v1-katy-1", destination_id="v1-iah-0",
                       pickup_at=(self.now + timedelta(hours=3)).isoformat(), return_at=None,
                       vehicle="SEDAN", seats=1, bags=1, **extra)
        code, out = self.store.dispatch("POST", "/itineraries", DEMO_ACTORS["rider-a"], command)
        self.assertEqual(code, 201)
        return out["ride_ids"][0]

    def ride(self, rid):
        return next(r for r in self.store.dispatch("GET", "/requests", DEMO_ACTORS["rider-a"], {})[1] if r["id"] == rid)

    def test_preferences_reach_the_ride_and_the_invitation_without_changing_price(self):
        plain = self.ride(self.book("comfort-plain-01"))
        asked = self.ride(self.book("comfort-asked-01", comfort={"quiet": True, "cabin": "WARM", "luggage_help": True}))
        self.assertNotIn("comfort", plain)
        self.assertEqual(asked["comfort"], {"quiet": True, "cabin": "WARM", "luggage_help": True})
        invites = self.store.dispatch("GET", "/invitations", DEMO_ACTORS["driver-a"], {})[1]
        mine = [i for i in invites if i.get("comfort")]
        self.assertEqual(len(mine), 1)
        self.assertEqual(mine[0]["comfort"]["cabin"], "WARM")
        self.assertEqual(mine[0]["suggested_fare_cents"], next(i for i in invites if not i.get("comfort"))["suggested_fare_cents"])

    def test_bad_preferences_book_nothing(self):
        with self.assertRaises(Problem) as e:
            self.book("comfort-bad-0001", comfort={"cabin": "HOT"})
        self.assertEqual(e.exception.status, 400)
        self.assertEqual(self.store.dispatch("GET", "/requests", DEMO_ACTORS["rider-a"], {})[1], [])




from tests.test_community_pilot import PilotTests  # noqa: E402


class ComfortRepeat(PilotTests):
    def test_ride_again_keeps_comfort(self):
        self.approve()
        pickup = (self.now + timedelta(minutes=300)).isoformat()
        booked = self.post("rider-test", "/itineraries", dict(
            request_id=self.token(), origin_id="v1-katy-0", destination_id="v1-iah-0", pickup_at=pickup, return_at=None,
            vehicle="SEDAN", seats=1, bags=1, comfort={"quiet": True, "cabin": "WARM"}), 201)
        r = {"id": booked["ride_ids"][0]}
        self.checkout(r, self.bid())
        self.now += timedelta(hours=4)
        for who in ("rider-test", "driver-test"):
            self.login(who)
        self.complete(r)
        again = self.post("rider-test", f"/requests/{r['id']}/repeat", dict(
            request_id=self.token(), pickup_at=(self.now + timedelta(hours=6)).isoformat()), 201)
        self.assertEqual(again["comfort"], {"quiet": True, "cabin": "WARM"})


for _name in [n for n in vars(PilotTests) if n.startswith("test_")]:
    setattr(ComfortRepeat, _name, None)
del PilotTests

if __name__ == "__main__":
    unittest.main()
