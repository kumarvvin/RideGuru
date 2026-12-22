# SPDX-License-Identifier: AGPL-3.0-only
"""#128: a driver's day at a glance, from what the server knows."""
import unittest
from datetime import timedelta

from backend.app import Problem
from tests import test_community_pilot as _pilot
from tests import test_journey_complete as _journey


class DriverToday(_journey.JourneyComplete):
    def today(self, driver="driver-a"):
        return self.call(driver, "/driver/today")

    def booked(self, hours):
        rid = self.book(hours=hours)
        self.assign(rid)
        return rid

    def test_only_paid_money_counts_and_it_matches_the_statement(self):
        rid = self.finish()
        t = self.today()
        self.assertEqual((t["rides"]["done"], t["earnings"]["net_cents"], t["earnings"]["pending_trips"]), (1, 0, 1))
        self.assertGreater(t["earnings"]["receivable_cents"], 0)
        self.call("rider-a", f"/requests/{rid}/pay", {})
        t, week = self.today(), self.call("driver-a", "/driver/statement/week")
        self.assertEqual(t["earnings"]["net_cents"], week["net_before_car_costs_cents"])   # only today's trip exists
        self.assertEqual((t["earnings"]["fares_cents"], t["earnings"]["pending_trips"]), (week["fares_cents"], 0))

    def test_next_pickup_and_leave_time_only_when_known(self):
        first = self.booked(2)
        second = self.booked(6)
        t = self.today()
        nxt = t["next_pickup"]
        self.assertEqual((nxt["ride_id"], nxt["leave_at"], nxt["leave_basis"]), (first, None, "UNKNOWN"))   # no ride before it
        self.assertEqual([x["ride_id"] for x in t["schedule"]], [first, second])
        self.assertEqual({x["state"] for x in t["schedule"]}, {"CONFIRMED"})
        self.assertEqual(t["rides"]["booked"], 2)
        self.start(first)
        self.complete(first)
        nxt = self.today()["next_pickup"]
        self.assertEqual((nxt["ride_id"], nxt["leave_basis"]), (second, "AFTER_PREVIOUS_RIDE"))
        self.assertLess(nxt["leave_at"], self.ride(second)["pickup_at"])

    def test_sent_offers_show_as_pending_with_expiry(self):
        rid = self.book(hours=3)
        i = self.invite("driver-a")
        self.call("driver-a", f"/invitations/{i['invitation_id']}/bid", {"driver_fare_cents": i["suggested_fare_cents"]})
        item = next(x for x in self.today()["schedule"] if x["ride_id"] == rid)
        self.assertEqual(item["state"], "OFFER_SENT")
        self.assertIn("offer_expires_at", item)
        self.assertIsNone(self.today()["next_pickup"])   # not booked until the rider accepts

    def test_offline_is_explained_and_riders_cant_look(self):
        a = self.call("driver-a", "/availability")
        self.call("driver-a", "/availability", {"available": False, "until": None, "expected_version": a["version"]})
        online = self.today()["online"]
        self.assertFalse(online["effective"])
        self.assertIn("You're offline", online["reasons"])
        with self.assertRaises(Problem) as err:
            self.call("rider-a", "/driver/today")
        self.assertEqual(err.exception.status, 404)


for _name in [n for n in dir(_journey.JourneyComplete) if n.startswith("test_")]:
    setattr(DriverToday, _name, None)   # those run in test_journey_complete


class PilotDriverToday(_pilot.PilotTests):
    def test_signed_in_driver_sees_the_paid_ride_and_the_booking(self):
        r = self.assigned()
        t = self.get("driver-test", "/driver/today")
        self.assertEqual(t["next_pickup"]["ride_id"], r["id"])
        self.assertTrue(t["online"]["effective"], t["online"])
        self.complete(r)
        t = self.get("driver-test", "/driver/today")
        self.assertEqual(t["rides"]["done"], 1)
        self.assertEqual(t["earnings"]["net_cents"], self.get("driver-test", "/driver/statement/week")["net_before_car_costs_cents"])


for _name in [n for n in dir(_pilot.PilotTests) if n.startswith("test_")]:
    setattr(PilotDriverToday, _name, None)   # those run in test_community_pilot


if __name__ == "__main__":
    unittest.main()
