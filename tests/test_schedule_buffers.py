# SPDX-License-Identifier: AGPL-3.0-only
"""#114: the owner's buffer, working hours and overnight blocks mean the same to dispatch and the calendar."""
import unittest
from datetime import timedelta

from tests import test_driver_business as _base


class ScheduleBuffers(_base.DriverBusinessTests):
    def assigned(self, ride):
        inv = next(i for i in self.m._invites.values() if i["request"] == ride["id"] and i["driver"] == "driver-a" and i["active"])
        offer = self.m.bid("driver-a", inv["id"], {"request_id": "bid-" + ride["id"][:20], "driver_fare_cents": 7000})
        self.call(ride["passenger"], "POST", f"/requests/{ride['id']}/accept",
                  {"offer_id": offer["offer_id"]})
        return ride

    def test_second_ride_inside_the_owners_buffer_is_not_offered(self):
        self.open_business(buffer_minutes=60)
        self.join()
        first = self.assigned(self.book(hours=5, key="itin-buf-0001"))   # Katy -> IAH, 60 minutes
        end = self.m._requests[first["id"]]
        # Back from IAH to Katy, 30 minutes after drop-off: drive + 60-minute buffer don't fit.
        pickup_b = (self.now + timedelta(hours=6, minutes=30)).isoformat()
        second = self.call("rider-a", "POST", "/itineraries", {"request_id": "itin-buf-0002", "origin_id": "v1-iah-0",
                           "destination_id": "v1-katy-0", "pickup_at": pickup_b, "return_at": None, "vehicle": "SEDAN",
                           "seats": 1, "bags": 1, "driver_id": "driver-a", "driver_policy": "ONLY"})
        self.assertEqual(self.invited(self.m._requests[second["ride_ids"][0]]), [])
        self.assertEqual(end["driver"], "driver-a")

    def test_same_gap_fits_when_the_buffer_does(self):
        self.open_business(buffer_minutes=0)
        self.join()
        self.assigned(self.book(hours=5, key="itin-fit-0001"))
        later = self.call("rider-a", "POST", "/itineraries", {"request_id": "itin-fit-0002", "origin_id": "v1-iah-0",
                          "destination_id": "v1-katy-0", "pickup_at": (self.now + timedelta(hours=6, minutes=30)).isoformat(),
                          "return_at": None, "vehicle": "SEDAN", "seats": 1, "bags": 1, "driver_id": "driver-a", "driver_policy": "ONLY"})
        self.assertEqual(self.invited(self.m._requests[later["ride_ids"][0]]), ["driver-a"])

    def test_fill_gaps_respects_working_hours(self):
        self.open_business(marketplace="FILL_GAPS", start="06:00", end="12:00")
        self.online("driver-a")
        inside = self.book(rider="rider-b", hours=3, policy=None, key="itin-gap-0001")    # 11:00 Houston
        outside = self.book(rider="rider-b", hours=8, policy=None, key="itin-gap-0002")   # 16:00 Houston
        self.assertIn("driver-a", self.invited(inside))
        self.assertNotIn("driver-a", self.invited(outside))

    def test_overnight_block_shows_today_while_it_is_active(self):
        self.open_business()
        self.now -= timedelta(hours=12)   # Sunday 8 p.m. Houston: block until Monday 10 a.m.
        block = self.call("driver-a", "POST", "/business/blocks", {"request_id": "block-night1", "note": "sleep",
                          "start": (self.now + timedelta(minutes=30)).isoformat(), "end": (self.now + timedelta(hours=14)).isoformat()})
        self.now += timedelta(hours=12)   # Monday 8 a.m., block still active
        today = self.call("driver-a", "GET", "/business/calendar")["days"][0]
        shown = [x for x in today["items"] if x["kind"] == "BLOCK"]
        self.assertEqual([x["id"] for x in shown], [block["id"]])
        self.assertTrue(shown[0]["clipped"])
        self.assertTrue(shown[0]["start"].startswith("2026-12-21T00:00:00"))
        self.assertEqual(shown[0]["end"], block["end"])


for _name in [n for n in dir(_base.DriverBusinessTests) if n.startswith("test_")]:
    setattr(ScheduleBuffers, _name, None)   # those run in test_driver_business


if __name__ == "__main__":
    unittest.main()
