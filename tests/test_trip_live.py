# SPDX-License-Identifier: AGPL-3.0-only
"""The rider's live trip: driver and car card, arrival estimates, demo-mode ratings."""
import unittest
from unittest import mock
from datetime import datetime, timedelta, timezone

from backend.app import Problem
from backend.trip_live import dropoff_eta, pickup_eta
from tests.test_payment_choice import PaymentChoice

T0 = datetime(2026, 12, 19, 12, tzinfo=timezone.utc)


class Estimates(unittest.TestCase):
    def ride(self, **kw):
        return {"status": "ASSIGNED", "pickup_at": (T0 + timedelta(minutes=10)).isoformat(), **kw}

    def test_pickup_eta_counts_down_from_the_en_route_tap(self):
        view = {"driver_stage": "EN_ROUTE", "driver_stage_at": T0.isoformat()}
        self.assertEqual(pickup_eta(self.ride(), view, T0), 10)
        self.assertEqual(pickup_eta(self.ride(), view, T0 + timedelta(minutes=4)), 6)
        self.assertEqual(pickup_eta(self.ride(), view, T0 + timedelta(minutes=12)), 1)  # never "0" or negative
        # #109: long overdue with no live point, there is no estimate ("running late"), not "1 min" for ever
        self.assertIsNone(pickup_eta(self.ride(), view, T0 + timedelta(minutes=30)))

    def test_no_pickup_eta_before_en_route_or_after_arrival(self):
        self.assertIsNone(pickup_eta(self.ride(), {"driver_stage": "ASSIGNED"}, T0))
        self.assertIsNone(pickup_eta(self.ride(), {"driver_stage": "ARRIVED"}, T0))

    def test_late_driver_gets_a_default_leg(self):
        late = self.ride(pickup_at=(T0 - timedelta(minutes=5)).isoformat())
        self.assertEqual(pickup_eta(late, {"driver_stage": "EN_ROUTE", "driver_stage_at": T0.isoformat()}, T0), 8)

    def test_dropoff_eta(self):
        r = {"status": "IN_PROGRESS", "started_at": T0.isoformat(), "duration_min": 40}
        self.assertEqual(dropoff_eta(r, T0 + timedelta(minutes=15)), 25)
        self.assertIsNone(dropoff_eta({**r, "status": "ASSIGNED"}, T0))


class LiveTrip(PaymentChoice):
    def finish(self, rider="rider-a", hours=2):
        rid = self.book(rider=rider, hours=hours)
        self.assign(rid, rider=rider)
        self.start(rid, rider=rider)
        self.complete(rid, rider=rider)
        return rid

    def test_demo_keeps_underway_map_and_simulated_car(self):
        rid=self.book(); self.assign(rid); self.start(rid)
        line=[[29.78,-95.82],[29.99,-95.34]]
        with mock.patch("backend.road_routing.shape",return_value=line) as shape:
            r=self.ride(rid)
            self.assertEqual(r["route_shape"],line)
            self.assertEqual(r["car_point"]["source"],"SIMULATED")
            self.assertGreater(shape.call_count,0)

    def test_rider_sees_driver_and_car(self):
        rid = self.book()
        self.assign(rid)
        card = self.ride(rid)["driver_card"]
        car = card["vehicle"]
        self.assertTrue(car["make"] and car["model"] and car["plate"].startswith("TEST"))
        self.assertNotEqual(car["make"], "SAMPLE")
        self.assertIsNone(card["rating"])  # no rider ratings yet
        self.call("driver-a", f"/requests/{rid}/driver-stage", {"expected_version": self.ride(rid)["version"], "stage": "EN_ROUTE"})
        self.assertGreaterEqual(self.ride(rid)["pickup_eta_min"], 1)

    def test_live_point_wins_over_the_booked_time(self):
        rid = self.book(hours=6)   # pickup far off: the booked-time estimate would say 25 min
        self.assign(rid)
        self.now = datetime.fromisoformat(self.ride(rid)["pickup_at"]) - timedelta(hours=2)
        self.call("driver-a", f"/requests/{rid}/driver-stage", {"expected_version": self.ride(rid)["version"], "stage": "EN_ROUTE"})
        self.assertEqual((self.ride(rid)["pickup_eta_min"], self.ride(rid)["eta_source"]), (25, "SCHEDULE"))
        from backend.local_routing import POINTS
        katy = POINTS["Katy"]
        near = {"lat": katy[0] + 0.02, "lon": katy[1], "age_seconds": 3}   # about 1.4 miles north of the pickup
        with mock.patch.object(type(self.market), "_shared_point", lambda market, r: near, create=True):
            r = self.ride(rid)
        self.assertEqual(r["eta_source"], "LIVE")
        self.assertEqual(r["pickup_eta_min"], 4)

    def test_demo_rating_is_private_and_once(self):
        rid = self.finish()
        with self.assertRaises(Problem) as err:
            self.call("rider-a", f"/requests/{rid}/feedback", {"rating": 6, "tags": []})
        self.assertEqual(err.exception.status, 400)
        out = self.call("rider-a", f"/requests/{rid}/feedback", {"rating": 5, "tags": ["CLEAN_VEHICLE", "COURTEOUS"]})
        self.assertEqual((out["rating"], out["ride_id"]), (5, rid))
        self.assertNotIn("author", out)
        with self.assertRaises(Problem) as err:
            self.call("rider-a", f"/requests/{rid}/feedback", {"rating": 4, "tags": []})
        self.assertEqual(err.exception.status, 409)
        with self.assertRaises(Problem) as err:
            self.call("rider-b", f"/requests/{rid}/feedback", {"rating": 1, "tags": []})
        self.assertEqual(err.exception.status, 404)
        self.assertEqual([f["ride_id"] for f in self.call("rider-a", "/feedback")], [rid])
        self.assertEqual(self.call("rider-b", "/feedback"), [])

    def test_average_shows_after_three_ratings(self):
        for n, stars in enumerate((5, 4, 5)):
            rid = self.finish(hours=2 + n * 4)
            self.call("rider-a", f"/requests/{rid}/feedback", {"rating": stars, "tags": []})
        self.assertEqual(self.market.driver_card("driver-a")["rating"], 4.7)
        self.assertEqual(self.market.driver_card("driver-a")["ratings_count"], 3)


if __name__ == "__main__":
    unittest.main()
