# SPDX-License-Identifier: AGPL-3.0-only
"""#111: a trip keeps the car it was assigned with, whatever the driver does with their cars later."""
import unittest
from datetime import datetime, timedelta

from tests import test_journey_complete as _journey


class TripCar(_journey.JourneyComplete):
    def active(self, driver="driver-a"):
        return next(v for v in self.market._cars_of(driver) if v["active"])

    def repaint(self, driver="driver-a"):   # stands in for switching to another approved car
        v = self.active(driver)
        v["car"].update(exterior_color="BLUE", plate="TST9999", make="Honda", model="Accord")

    def test_completed_trip_keeps_its_car_after_a_switch(self):
        rid = self.finish()
        before = self.ride(rid)["driver_card"]["vehicle"]
        self.assertEqual((before["plate"], before["color"]), ("TEST001", "GRAY"))
        self.repaint()
        after = self.ride(rid)["driver_card"]["vehicle"]
        self.assertEqual(after, before)
        self.assertNotIn("trip_vehicle", self.ride(rid))   # the stored record itself isn't exposed

    def test_old_trip_without_a_record_says_so_instead_of_guessing(self):
        rid = self.finish()
        self.market._requests[rid].pop("trip_vehicle")
        card = self.ride(rid)["driver_card"]
        self.assertNotIn("vehicle", card)
        self.assertTrue(card["vehicle_unavailable"])

    def test_replacement_driver_brings_their_own_car(self):
        rid = self.book(hours=6)
        self.assign(rid)
        self.assertEqual(self.ride(rid)["driver_card"]["vehicle"]["plate"], "TEST001")
        self.call("driver-a", f"/requests/{rid}/release", {"expected_version": self.ride(rid)["version"], "reason": "VEHICLE_ISSUE"})
        self.assertNotIn("trip_vehicle", self.market._requests[rid])
        invite = next(i for i in self.call("driver-b", "/invitations") if "replacement_driver_fare_cents" in i)
        self.call("driver-b", f"/invitations/{invite['invitation_id']}/replacement",
                  {"driver_fare_cents": invite["replacement_driver_fare_cents"], "expected_version": invite["expected_version"]})
        pinned = self.market._requests[rid]["trip_vehicle"]
        self.assertEqual(pinned["driver"], "driver-b")
        self.assertEqual(self.ride(rid)["driver_card"]["vehicle"]["plate"], pinned["plate"])


for _name in [n for n in dir(_journey.JourneyComplete) if n.startswith("test_")]:
    setattr(TripCar, _name, None)   # those run in test_journey_complete


if __name__ == "__main__":
    unittest.main()
