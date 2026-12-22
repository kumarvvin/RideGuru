# SPDX-License-Identifier: AGPL-3.0-only
"""#108: a quote counts exactly the drivers dispatch would invite for the same trip."""
import unittest
from datetime import timedelta

from tests import test_journey_complete as _journey
from tests.test_journey_complete import point


class QuoteParity(_journey.JourneyComplete):
    def sedan(self, **kw):
        return next(o for o in self.quote(**kw)["options"] if o["vehicle"] == "SEDAN")

    def offline(self, driver):
        v = self.call(driver, "/availability")["version"]
        self.call(driver, "/availability", {"available": False, "until": None, "expected_version": v})

    def test_every_driver_offline_means_none_available(self):
        for d in sorted(self.market._profiles):
            self.offline(d)
        for o in self.quote()["options"]:
            self.assertEqual(o["drivers_available"], 0, o["vehicle"])
            self.assertNotIn("book_now_total_cents", o)
            self.assertIsNone(o["pickup_eta_min"])

    def test_expired_availability_or_unverified_driver_is_not_counted(self):
        before = self.sedan()["drivers_available"]
        self.market._availability["driver-a"]["until"] = (self.now + timedelta(minutes=5)).isoformat()
        self.assertEqual(self.sedan()["drivers_available"], before - 1)
        self.market._verifications["driver-b"] = {"status": "SUSPENDED"}
        self.assertEqual(self.sedan()["drivers_available"], before - 2)

    def test_count_matches_who_dispatch_invites(self):
        for kw in ({}, {"dropoff": point("Downtown", "Synthetic office, Downtown")}):
            quoted = self.sedan(**kw)["drivers_available"]
            q = self.quote(**kw)
            body = {"pickup": q["pickup"], "dropoff": q["dropoff"], "pickup_at": None, "vehicle": "SEDAN"}
            invited = [d for d in sorted(self.market._profiles) if self.market._available(d, {
                "id": "x", "status": "REQUESTED", "vehicle": "SEDAN", "seats": 1, "bags": 1,
                "pickup_at": (self.now + timedelta(minutes=10)).isoformat(), "duration_min": q["duration_min"],
                "distance_miles10": q["distance_miles10"], "airport": q["airport"], "direction": q["direction"],
                "zone": q["from_area"], **({"destination_zone": q["to_area"]} if q["direction"] == "CITY" else {})})]
            self.assertEqual(quoted, len(invited), body)
            self.assertGreater(quoted, 0, q["direction"])


for _name in [n for n in dir(_journey.JourneyComplete) if n.startswith("test_")]:
    setattr(QuoteParity, _name, None)   # those run in test_journey_complete


if __name__ == "__main__":
    unittest.main()
