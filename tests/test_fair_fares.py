# SPDX-License-Identifier: AGPL-3.0-only
"""Fair fares (Requirements v5 PRICE-01, PRICE-04): rate-card suggestion, capped raise, itemized pass-through costs."""
from datetime import datetime, timedelta, timezone
import unittest

from backend import fair_fares
from backend.app import Problem
from backend.community_market import CommunityMarket, DEMO_ACTORS, breakdown
from backend.pilot_finance import locked_total


class FairFares(unittest.TestCase):
    def setUp(self):
        # A Saturday midday pickup: no time-band uplift.
        self.now = datetime(2026, 12, 19, 17, tzinfo=timezone.utc)
        self.market = CommunityMarket(lambda: self.now)
        self.n = 0

    def key(self):
        self.n += 1
        return f"fair-{self.n:06d}"

    def call(self, who, method, path, body=None):
        return self.market.dispatch(method, path, DEMO_ACTORS[who], body if body is not None else {})[1]

    def book(self, hours=2):
        return self.call("rider-a", "POST", "/requests", dict(
            request_id=self.key(), airport="IAH", zone="Katy", direction="TO_AIRPORT",
            pickup_at=(self.now + timedelta(hours=hours)).isoformat(), vehicle="SEDAN", seats=1, bags=1))

    def test_suggested_fare_is_the_rate_card(self):
        self.book()
        inv = self.call("driver-a", "GET", "/invitations")[0]
        # Sedan: $5 base + 45.0 mi x $1.15 + 60 min x $0.35 = $77.75
        self.assertEqual(inv["suggested_fare_cents"], 500 + 5175 + 2100)
        self.assertEqual(inv["max_fare_cents"], 7775 + 2333)
        self.assertEqual(inv["fare_steps_cents"], [7775, 8553, 9330, 10108])

    def test_time_band_uplift_is_capped_and_transparent(self):
        ride = {"vehicle": "SEDAN", "distance_miles10": 450, "duration_min": 60,
                "pickup_at": "2026-12-21T13:00:00+00:00"}  # Monday 7 AM in Houston: commute band +8%
        self.assertEqual(fair_fares.suggested_fare(ride), 7775 + 622)
        ride["stops"] = [{"kind": "FOOD", "minutes": 15}]
        self.assertEqual(fair_fares.suggested_fare(ride), 7775 + 622 + 200)

    def test_driver_may_raise_up_to_the_cap_only(self):
        self.book()
        inv = self.call("driver-a", "GET", "/invitations")[0]
        with self.assertRaises(Problem) as err:
            self.call("driver-a", "POST", f"/invitations/{inv['invitation_id']}/bid",
                      {"request_id": self.key(), "driver_fare_cents": inv["max_fare_cents"] + 1})
        self.assertEqual(err.exception.status, 400)
        self.assertIn("30% above the suggested", err.exception.message)
        offer = self.call("driver-a", "POST", f"/invitations/{inv['invitation_id']}/bid",
                          {"request_id": self.key(), "driver_fare_cents": inv["fare_steps_cents"][2]})
        p = offer["pricing"]
        self.assertEqual((p["suggested_fare_cents"], p["driver_raise_cents"]), (7775, 9330 - 7775))
        self.assertEqual(p["driver_payout_cents"], 9330)

    def test_driver_may_charge_less_than_suggested(self):
        self.book()
        inv = self.call("driver-b", "GET", "/invitations")[0]
        offer = self.call("driver-b", "POST", f"/invitations/{inv['invitation_id']}/bid",
                          {"request_id": self.key(), "driver_fare_cents": 6000})
        self.assertEqual(offer["pricing"]["driver_raise_cents"], 6000 - 7775)

    def test_rider_pays_itemized_pass_through_costs_and_no_platform_cut(self):
        p = breakdown(6000, "IAH", 7775)
        self.assertEqual((p["commission_cents"], p["operating_fee_cents"]), (0, 0))
        self.assertEqual(p["driver_payout_cents"], 6000)
        self.assertEqual(p["insurance_cents"], fair_fares.TRIP_INSURANCE_CENTS)
        self.assertEqual(p["total_cents"], 6000 + p["insurance_cents"] + p["external_fee_cents"] + p["estimated_processing_cents"])
        self.assertEqual(p["estimated_processing_cents"], (p["total_cents"] * 290 + 9999) // 10000 + 30)
        self.assertEqual(locked_total(p), p["total_cents"])

    def test_quotes_locked_before_fair_fares_still_balance(self):
        old = {"driver_fare_cents": 5500, "driver_payout_cents": 5500, "commission_cents": 0, "operating_fee_cents": 350,
               "external_fee_cents": 300, "estimated_processing_cents": 215, "tax_cents": 0, "total_cents": 6365}
        self.assertEqual(locked_total(old), 6365)

    def test_replacement_rides_keep_the_locked_fare(self):
        self.book()
        inv = self.call("driver-a", "GET", "/invitations")[0]
        offer = self.call("driver-a", "POST", f"/invitations/{inv['invitation_id']}/bid",
                          {"request_id": self.key(), "driver_fare_cents": 8000})
        ride = self.call("rider-a", "GET", "/requests")[0]
        self.call("rider-a", "POST", f"/requests/{ride['id']}/accept", {"offer_id": offer["offer_id"]})
        ride = self.call("rider-a", "GET", "/requests")[0]
        self.call("driver-a", "POST", f"/requests/{ride['id']}/release",
                  {"request_id": self.key(), "expected_version": ride["version"], "reason": "VEHICLE_ISSUE"})
        replacement = self.call("driver-b", "GET", "/invitations")[0]
        self.assertEqual(replacement["replacement_driver_fare_cents"], 8000)
        self.assertNotIn("suggested_fare_cents", replacement)


if __name__ == "__main__":
    unittest.main()
