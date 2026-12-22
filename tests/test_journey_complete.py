# SPDX-License-Identifier: AGPL-3.0-only
"""Choose a ride, ride, finish: every class with drivers and pickup time, the road line and
typical traffic, the demo car on the map, "I'm coming out", the journey summary and
invoice, and Personal and Business travel."""
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from backend import road_routing, traffic
from backend.app import Problem
from backend.local_routing import POINTS
from backend.trip_live import along, approach_start, miles_between
from tests.test_payment_choice import PaymentChoice

T0 = datetime(2026, 12, 19, 12, tzinfo=timezone.utc)   # a Saturday


def point(area, label):
    lat, lon = POINTS[area]
    return {"lat": lat, "lon": lon, "label": label}


class Traffic(unittest.TestCase):
    def test_weekday_rush_hours_in_houston_time(self):
        monday_8am = datetime(2026, 12, 21, 14, tzinfo=timezone.utc)   # 8:00 in Houston
        self.assertEqual(traffic.level(monday_8am), (1.35, "HEAVY"))
        self.assertEqual(traffic.with_traffic(40, monday_8am), (54, "HEAVY"))
        self.assertEqual(traffic.level(monday_8am.replace(hour=18)), (1.0, "FREE"))  # noon in Houston

    def test_weekends_are_free_flowing(self):
        self.assertEqual(traffic.level(T0.replace(hour=14)), (1.0, "FREE"))


class RoadShape(unittest.TestCase):
    def test_long_lines_are_thinned_but_keep_both_ends(self):
        coords = [[-95.0 - i / 1000, 29.0 + i / 1000] for i in range(500)]
        line = road_routing._thin(coords)
        self.assertEqual(len(line), road_routing.SHAPE_POINTS)
        self.assertEqual((line[0], line[-1]), ([29.0, -95.0], [29.499, -95.499]))  # OSRM [lon, lat] becomes [lat, lon]

    def test_no_route_planner_means_no_shape(self):
        with mock.patch.dict("os.environ", {"RIDEGURU_OSRM_URL": "", "AERO_PILOT_OSRM_PORT": ""}):
            self.assertIsNone(road_routing.shape({"lat": 29.7, "lon": -95.7}, {"lat": 29.9, "lon": -95.3}))

    def test_points_along_a_line(self):
        line = [[29.0, -95.0], [29.0, -95.1], [29.1, -95.1]]
        self.assertEqual(along(line, 0), [29.0, -95.0])
        self.assertEqual(along(line, 1), [29.1, -95.1])
        mid = along(line, 0.5)
        total = miles_between(line[0], line[1]) + miles_between(line[1], line[2])
        self.assertAlmostEqual(miles_between(line[0], line[1]) + miles_between(line[1], mid), total / 2, places=2)

    def test_simulated_driver_starts_the_right_distance_away(self):
        pickup, dropoff = POINTS["Katy"], POINTS["IAH"]
        start = approach_start(pickup, dropoff, 10)
        self.assertAlmostEqual(miles_between(start, pickup), 10 * 28 / 60 / 1.3, delta=0.2)


class JourneyComplete(PaymentChoice):
    def quote(self, **kw):
        body = {"pickup": point("Katy", "Synthetic pickup, Katy"), "dropoff": point("IAH", "Bush Intercontinental"), "pickup_at": None, **kw}
        from backend.community_market import DEMO_ACTORS
        return self.market.dispatch("POST", "/quotes", DEMO_ACTORS["rider-a"], body)[1]   # no request_id: nothing is stored

    def finish(self, rider="rider-a", hours=2):
        rid = self.book(rider=rider, hours=hours)
        self.assign(rid, rider=rider)
        self.start(rid, rider=rider)
        self.complete(rid, rider=rider)
        return rid

    # Vehicle selection
    def test_every_class_with_seats_bags_drivers_and_pickup_time(self):
        q = self.quote()
        by = {o["vehicle"]: o for o in q["options"]}
        self.assertEqual(list(by), ["SEDAN", "COMFORT", "XL", "SUV", "PREMIUM"])
        self.assertEqual((by["SUV"]["seats"], by["SUV"]["bags"]), (6, 8))
        self.assertEqual(by["SEDAN"]["drivers_available"], 2)          # Driver A and B
        self.assertEqual(by["SUV"]["drivers_available"], 1)            # Driver C
        self.assertEqual(by["PREMIUM"]["drivers_available"], 1)        # Driver D
        self.assertIsNone(by["SEDAN"]["pickup_eta_min"])   # #108: no live positions, so no promised ETA
        self.assertEqual(by["PREMIUM"]["name"], "Premium")
        self.assertLess(by["SEDAN"]["suggested_total_cents"], by["PREMIUM"]["suggested_total_cents"])

    def test_a_class_with_no_free_driver_offers_only(self):
        self.market._profiles["driver-d"]["safety_hold"] = True
        premium = next(o for o in self.quote()["options"] if o["vehicle"] == "PREMIUM")
        self.assertEqual(premium["drivers_available"], 0)
        self.assertIsNone(premium["pickup_eta_min"])
        self.assertNotIn("book_now_total_cents", premium)

    def test_a_driver_on_a_ride_then_is_not_counted(self):
        rid = self.book(hours=1)
        self.assign(rid)
        at = (self.now + timedelta(hours=1)).isoformat()
        sedan = next(o for o in self.quote(pickup_at=at)["options"] if o["vehicle"] == "SEDAN")
        self.assertEqual(sedan["drivers_available"], 1)
        self.assertIsNone(sedan["pickup_eta_min"])       # a booked time, not "now"

    # Maps
    def test_quote_carries_typical_traffic_but_price_ignores_it(self):
        rush = datetime(2026, 12, 21, 23, tzinfo=timezone.utc)   # Monday 5 pm in Houston
        calm = datetime(2026, 12, 21, 18, tzinfo=timezone.utc)   # Monday noon
        a, b = self.quote(pickup_at=rush.isoformat()), self.quote(pickup_at=calm.isoformat())
        self.assertEqual((a["traffic"], b["traffic"]), ("HEAVY", "FREE"))
        self.assertGreater(a["duration_traffic_min"], a["duration_min"])
        self.assertEqual(b["duration_traffic_min"], b["duration_min"])
        self.assertEqual(a["duration_min"], b["duration_min"])
        # The rate card's own time-of-day rates still apply; the traffic guess never does.
        fare = lambda q: [o["suggested_fare_cents"] for o in q["options"]]
        with mock.patch.object(traffic, "with_traffic", lambda minutes, when: (minutes * 3, "HEAVY")):
            self.assertEqual(fare(self.quote(pickup_at=rush.isoformat())), fare(a))
        self.assertIsNone(a["route_shape"])   # no route planner here: the map draws its own curve

    # Live journey
    def test_demo_car_moves_toward_the_pickup_then_along_the_trip(self):
        rid = self.book(hours=6)
        self.assign(rid)
        pickup_at = datetime.fromisoformat(self.ride(rid)["pickup_at"])
        self.now = pickup_at - timedelta(minutes=10)
        self.call("driver-a", f"/requests/{rid}/driver-stage", {"expected_version": self.ride(rid)["version"], "stage": "EN_ROUTE"})
        katy = POINTS["Katy"]
        gap = lambda r: miles_between([r["car_point"]["lat"], r["car_point"]["lon"]], katy)
        first = self.ride(rid)
        self.assertEqual(first["car_point"]["source"], "SIMULATED")
        self.now += timedelta(minutes=6)
        later = self.ride(rid)
        self.assertLess(gap(later), gap(first))
        self.assertEqual(later["pickup_eta_min"], 4)
        self.call("driver-a", f"/requests/{rid}/driver-stage", {"expected_version": later["version"], "stage": "ARRIVED"})
        here = self.ride(rid)["car_point"]
        self.assertAlmostEqual(miles_between([here["lat"], here["lon"]], katy), 0, places=3)

    def test_pilot_never_simulates_a_car(self):
        from backend.pilot_market import PilotMarket
        self.assertFalse(PilotMarket.SIMULATE_CAR)

    def test_rider_says_coming_out_only_after_the_driver_arrives(self):
        rid = self.book(hours=1)
        self.assign(rid)
        with self.assertRaises(Problem) as err:
            self.call("rider-a", f"/requests/{rid}/rider-ready", {"state": "COMING_OUT"})
        self.assertEqual(err.exception.status, 409)
        self.now = datetime.fromisoformat(self.ride(rid)["pickup_at"])
        for stage in ("EN_ROUTE", "ARRIVED"):
            self.call("driver-a", f"/requests/{rid}/driver-stage", {"expected_version": self.ride(rid)["version"], "stage": stage})
        with self.assertRaises(Problem) as err:
            self.call("rider-b", f"/requests/{rid}/rider-ready", {"state": "COMING_OUT"})
        self.assertEqual(err.exception.status, 404)
        with self.assertRaises(Problem) as err:
            self.call("rider-a", f"/requests/{rid}/rider-ready", {"state": "WAVING"})
        self.assertEqual(err.exception.status, 400)
        self.call("rider-a", f"/requests/{rid}/rider-ready", {"state": "AT_CAR"})
        seen = self.market._request_view(self.market._requests[rid])   # what the driver's app reads too
        self.assertEqual(seen["rider_ready"]["state"], "AT_CAR")

    # Trip completion
    def test_journey_summary_and_invoice_number(self):
        rid = self.finish()
        j = self.ride(rid)["journey"]
        self.assertEqual(j["ride_minutes"], 60)
        self.assertTrue(j["pickup_on_time"])
        self.assertRegex(j["invoice_number"], r"^RG-\d{8}-[0-9A-F-]{8}$")
        self.assertEqual(j["invoice_number"][3:11], datetime.fromisoformat(j["dropped_off_at"]).strftime("%Y%m%d"))
        self.assertIn("distance_miles10", j)

    # Personal and Business
    def business(self, rider="rider-a", **kw):
        body = {"company": "Example Widgets Test Co", "expense_code": "CC-1042", "pay_with": "COMPANY_BILLING", "default": "BUSINESS", **kw}
        return self.call(rider, "/travel-profiles/business", body)

    def test_business_profile_is_checked_and_saved(self):
        start = self.call("rider-a", "/travel-profiles")
        self.assertEqual(([p["kind"] for p in start["profiles"]], start["default"]), (["PERSONAL"], "PERSONAL"))
        for bad in ({"pay_with": "CRYPTO"}, {"company": ""}, {"company": "Line\nbreak"}, {"expense_code": "=SUM(A1)"}, {"default": "WORK"}):
            with self.assertRaises(Problem) as err:
                self.business(**bad)
            self.assertEqual(err.exception.status, 400, bad)
        saved = self.business()
        self.assertEqual(saved["default"], "BUSINESS")
        biz = saved["profiles"][1]
        self.assertEqual((biz["company"], biz["expense_code"], biz["pay_with"]), ("Example Widgets Test Co", "CC-1042", "COMPANY_BILLING"))
        self.assertEqual(self.call("rider-b", "/travel-profiles")["profiles"][0]["kind"], "PERSONAL")   # one rider's profile only
        gone = self.call("rider-a", "/travel-profiles/business/remove", {})
        self.assertEqual(len(gone["profiles"]), 1)

    def test_tagging_needs_a_profile_and_your_own_ride(self):
        rid = self.book()
        with self.assertRaises(Problem) as err:
            self.call("rider-a", f"/requests/{rid}/trip-profile", {"profile": "BUSINESS", "purpose": None})
        self.assertEqual(err.exception.status, 409)
        self.business()
        with self.assertRaises(Problem) as err:
            self.call("rider-b", f"/requests/{rid}/trip-profile", {"profile": "PERSONAL", "purpose": None})
        self.assertEqual(err.exception.status, 404)
        self.call("rider-a", f"/requests/{rid}/trip-profile", {"profile": "BUSINESS", "purpose": "Client visit"})
        tag = self.ride(rid)["trip_profile"]
        self.assertEqual((tag["profile"], tag["company"], tag["purpose"]), ("BUSINESS", "Example Widgets Test Co", "Client visit"))
        self.call("rider-a", f"/requests/{rid}/trip-profile", {"profile": "PERSONAL", "purpose": "ignored"})
        self.assertEqual(self.ride(rid)["trip_profile"], {"profile": "PERSONAL", "purpose": None})

    def test_tags_close_thirty_days_after_drop_off(self):
        self.business()
        rid = self.finish()
        self.now += timedelta(days=31)
        with self.assertRaises(Problem) as err:
            self.call("rider-a", f"/requests/{rid}/trip-profile", {"profile": "BUSINESS", "purpose": None})
        self.assertEqual(err.exception.status, 409)

    def test_business_statement_lists_only_completed_work_rides(self):
        self.business()
        work = self.finish()
        self.call("rider-a", f"/requests/{work}/trip-profile", {"profile": "BUSINESS", "purpose": "Conference"})
        self.finish(hours=4)                      # personal: left out
        open_ride = self.book(hours=6)
        self.call("rider-a", f"/requests/{open_ride}/trip-profile", {"profile": "BUSINESS", "purpose": None})  # not completed: left out
        st = self.call("rider-a", "/travel-profiles/statement/month")
        self.assertEqual([r["ride_id"] for r in st["rides"]], [work])
        row = st["rides"][0]
        total = self.ride(work)["locked_pricing"]["total_cents"]
        self.assertEqual((row["total_cents"], row["purpose"], row["expense_code"]), (total, "Conference", "CC-1042"))
        self.assertEqual(row["invoice_number"], self.ride(work)["journey"]["invoice_number"])
        self.assertEqual((row["from_area"], row["to_area"]), ("Katy", "IAH"))
        self.assertEqual(self.call("rider-b", "/travel-profiles/statement/month")["rides"], [])
        with self.assertRaises(Problem) as err:
            self.call("rider-a", "/travel-profiles/statement/decade")
        self.assertEqual(err.exception.status, 404)

    def test_reward_points_preview(self):
        rid = self.finish()
        total = self.ride(rid)["locked_pricing"]["total_cents"]
        rewards = self.call("rider-a", "/travel-profiles")["rewards"]
        self.assertEqual((rewards["points"], rewards["completed_rides"]), (total // 100, 1))
        self.assertIn("Nothing to redeem", rewards["note"])


if __name__ == "__main__":
    unittest.main()
