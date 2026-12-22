# SPDX-License-Identifier: AGPL-3.0-only
"""#112: Personal or Business is part of the booking itself: all legs or nothing."""
import unittest
from datetime import timedelta

from backend.app import Problem
from tests import test_journey_complete as _journey


class BusinessBooking(_journey.JourneyComplete):
    def trip(self, key, profile, purpose=None, back=True):
        body = {"request_id": key, "origin_id": "v1-katy-0", "destination_id": "v1-iah-0",
                "pickup_at": (self.now + timedelta(hours=3)).isoformat(),
                "return_at": (self.now + timedelta(hours=9)).isoformat() if back else None,
                "vehicle": "SEDAN", "seats": 1, "bags": 1, "trip_profile": {"profile": profile, "purpose": purpose}}
        return self.call("rider-a", "/itineraries", body)

    def test_business_round_trip_is_tagged_on_every_leg_at_booking(self):
        self.business()
        made = self.trip("biz-trip-0001", "BUSINESS", "Client visit")
        tags = [self.market._requests[r]["trip_profile"] for r in made["ride_ids"]]
        self.assertEqual(len(tags), 2)
        for t in tags:
            self.assertEqual((t["profile"], t["purpose"], t["company"], t["expense_code"]),
                             ("BUSINESS", "Client visit", "Example Widgets Test Co", "CC-1042"))
        self.assertEqual(self.ride(made["ride_ids"][0])["trip_profile"]["profile"], "BUSINESS")   # what the apps show

    def test_no_profile_means_nothing_is_booked(self):
        before = len(self.market._requests)
        with self.assertRaises(Problem) as err:
            self.trip("biz-trip-0002", "BUSINESS")
        self.assertEqual(err.exception.status, 409)
        self.assertEqual(len(self.market._requests), before)   # no Personal ride left behind
        for bad in ({"profile": "WORK", "purpose": None}, {"profile": "BUSINESS"}, "BUSINESS"):
            with self.assertRaises(Problem) as err:
                self.call("rider-a", "/itineraries", {"request_id": "biz-trip-bad1", "origin_id": "v1-katy-0", "destination_id": "v1-iah-0",
                          "pickup_at": (self.now + timedelta(hours=3)).isoformat(), "return_at": None, "vehicle": "SEDAN",
                          "seats": 1, "bags": 1, "trip_profile": bad})
            self.assertEqual(err.exception.status, 400)
        self.assertEqual(len(self.market._requests), before)

    def test_same_key_same_booking_different_profile_conflicts(self):
        self.business()
        first = self.trip("biz-trip-0003", "BUSINESS", "Offsite", back=False)
        self.assertEqual(self.trip("biz-trip-0003", "BUSINESS", "Offsite", back=False), first)
        with self.assertRaises(Problem) as err:
            self.trip("biz-trip-0003", "PERSONAL", back=False)
        self.assertEqual(err.exception.status, 409)

    def test_later_profile_changes_leave_booked_trips_alone(self):
        self.business()
        rid = self.trip("biz-trip-0004", "BUSINESS", back=False)["ride_ids"][0]
        self.business(company="Renamed Test Co")
        self.call("rider-a", "/travel-profiles/business/remove", {})
        self.assertEqual(self.market._requests[rid]["trip_profile"]["company"], "Example Widgets Test Co")
        personal = self.trip("biz-trip-0005", "PERSONAL", back=False)["ride_ids"][0]   # Personal never needs a profile
        self.assertEqual(self.market._requests[personal]["trip_profile"], {"profile": "PERSONAL", "purpose": None})

    def test_retagging_later_is_recorded_and_changes_no_money(self):
        self.business()
        rid = self.finish()
        price = dict(self.ride(rid)["locked_pricing"])
        self.call("rider-a", f"/requests/{rid}/trip-profile", {"profile": "BUSINESS", "purpose": None})
        self.assertEqual(self.ride(rid)["locked_pricing"], price)
        self.assertIn("TRIP_PROFILE_BUSINESS", [e["type"] for e in self.market._events if e.get("subject") == rid or e.get("ride_id") == rid or rid in str(e)])


for _name in [n for n in dir(_journey.JourneyComplete) if n.startswith("test_")]:
    setattr(BusinessBooking, _name, None)   # those run in test_journey_complete


if __name__ == "__main__":
    unittest.main()
