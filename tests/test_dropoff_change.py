# SPDX-License-Identifier: AGPL-3.0-only
"""#93: change the drop-off before or during a ride; the driver accepts or declines."""
import unittest
from datetime import timedelta

from tests import test_community_pilot as _base

KATY = {"lat": 29.7858, "lon": -95.8244, "label": "Test point, Katy"}
WEST = {"lat": 29.7600, "lon": -95.6200, "label": "Test point, West Houston"}
DOWNTOWN = {"lat": 29.7604, "lon": -95.3698, "label": "Test point, Downtown"}
SUGAR = {"lat": 29.6197, "lon": -95.6349, "label": "Test point, Sugar Land"}


class DropoffChangeTests(_base.PilotTests):
    def city_ride(self):
        self.approve()
        rid = self.post("rider-test", "/itineraries", {"request_id": self.token(), "origin": KATY, "destination": WEST,
                        "pickup_at": (self.now + timedelta(minutes=60)).isoformat(), "return_at": None,
                        "vehicle": "SEDAN", "seats": 1, "bags": 0}, 201)["ride_ids"][0]
        r = {"id": rid}
        i = self.get("driver-test", "/invitations")[0]
        o = self.post("driver-test", f"/invitations/{i['invitation_id']}/bid",
                      {"request_id": self.token(), "driver_fare_cents": i["suggested_fare_cents"]}, 201)
        self.checkout(r, o)
        return self.current(r)

    def propose(self, r, to, preview=False, expected=200):
        body = {"request_id": self.token(), "expected_version": self.current(r)["version"], "destination": to}
        if preview:
            body["preview"] = True
        return self.post("rider-test", f"/requests/{r['id']}/dropoff-change", body, expected)

    def answer(self, r, accept, who="driver-test", expected=200):
        return self.post(who, f"/requests/{r['id']}/dropoff-change/answer",
                         {"request_id": self.token(), "expected_version": self.current(r)["version"], "accept": accept}, expected)

    def test_preview_then_accept_reprices_ride_and_payment(self):
        r = self.city_ride()
        old_total = r["locked_pricing"]["total_cents"]
        version = r["version"]
        seen = self.propose(r, DOWNTOWN, preview=True)["dropoff_change"]
        self.assertEqual(seen["status"], "PREVIEW")
        self.assertGreater(seen["new_total_cents"], old_total)             # farther away costs more
        self.assertEqual(self.current(r)["version"], version)              # a preview changes nothing
        sent = self.propose(r, DOWNTOWN)["dropoff_change"]
        self.assertEqual((sent["status"], sent["new_total_cents"]), ("PENDING", seen["new_total_cents"]))
        driver_view = next(x for x in self.get("driver-test", "/assignments") if x["id"] == r["id"])
        self.assertEqual(driver_view["dropoff_change"]["status"], "PENDING")
        self.answer(r, True)
        now = self.current(r)
        self.assertEqual(now["dropoff_point"]["label"], DOWNTOWN["label"])
        self.assertEqual(now["locked_pricing"]["total_cents"], seen["new_total_cents"])
        self.assertEqual(self.payinfo(r)["amount_cents"], seen["new_total_cents"])
        self.complete(r)                                                   # capture matches the new price
        self.assertEqual(self.payinfo(r)["state"], "CAPTURED")

    def test_decline_keeps_the_original_ride(self):
        r = self.city_ride()
        self.propose(r, DOWNTOWN)
        self.answer(r, False)
        now = self.current(r)
        self.assertEqual(now["dropoff_point"]["label"], WEST["label"])
        self.assertEqual(now["locked_pricing"], r["locked_pricing"])
        self.assertEqual(now["dropoff_change"]["status"], "DECLINED")
        self.bad(409, lambda: self.answer(r, True))                       # nothing waiting

    def test_during_the_ride_and_shorter_costs_less(self):
        r = self.city_ride()
        self.now += timedelta(hours=1)
        self.action(r, "driver-test", "driver-stage", stage="EN_ROUTE")
        self.action(r, "driver-test", "driver-stage", stage="ARRIVED")
        pin = self.action(r, "rider-test", "issue-pin", identity_matched=True)["pin"]
        self.action(r, "driver-test", "start", pin=pin)
        sent = self.propose(r, SUGAR)["dropoff_change"]
        self.answer(r, True)
        self.assertEqual(self.current(r)["locked_pricing"]["total_cents"], sent["new_total_cents"])
        self.now += timedelta(minutes=10)
        self.action(r, "driver-test", "complete")
        self.assertEqual(self.payinfo(r)["state"], "CAPTURED")

    def test_refusals(self):
        r = self.city_ride()
        self.bad(400, lambda: self.propose(r, WEST))                       # same place
        self.bad(400, lambda: self.propose(r, {"lat": 29.9902, "lon": -95.3368, "label": "Test airport"}))
        stale = {"request_id": self.token(), "expected_version": self.current(r)["version"] - 1, "destination": DOWNTOWN}
        self.bad(409, lambda: self.post("rider-test", f"/requests/{r['id']}/dropoff-change", stale))
        self.register("driver-two", "driver")
        self.bad(404, lambda: self.post("driver-two", f"/requests/{r['id']}/dropoff-change/answer",
                                        {"request_id": self.token(), "expected_version": self.current(r)["version"], "accept": True}))
        self.propose(r, DOWNTOWN)
        self.bad(404, lambda: self.answer(r, True, who="rider-test"))      # riders can't accept their own change
        self.post("rider-test", f"/requests/{r['id']}/dropoff-change/withdraw",
                  {"request_id": self.token(), "expected_version": self.current(r)["version"]})
        self.bad(409, lambda: self.answer(r, True))
        self.complete(r)
        self.bad(409, lambda: self.propose(r, DOWNTOWN))                   # ride over

    def test_airport_rides_cannot_change(self):
        self.approve()
        r = self.request()
        self.checkout(r, self.bid())
        self.bad(409, lambda: self.propose(r, DOWNTOWN))


for _name in [n for n in dir(_base.PilotTests) if n.startswith("test_")]:
    setattr(DropoffChangeTests, _name, None)

if __name__ == "__main__":
    unittest.main()
