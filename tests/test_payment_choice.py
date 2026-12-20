# SPDX-License-Identifier: AGPL-3.0-only
"""Paying in the app (5% fee) or straight to the driver (cash, Zelle...)."""
import unittest
from datetime import datetime, timedelta, timezone

from backend.app import Problem
from backend.community_market import DEMO_ACTORS, CommunityMarket, breakdown
from backend.payment_choice import resolve


class PaymentChoice(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 19, 12, tzinfo=timezone.utc)
        self.market = CommunityMarket(lambda: self.now)
        self.n = 0

    def call(self, actor, path, body=None):
        self.n += 1
        if body is not None and "request_id" not in body and not path.endswith("/accept"):
            body["request_id"] = f"pay-choice-{self.n:04d}"
        return self.market.dispatch("POST" if body is not None else "GET", path, DEMO_ACTORS[actor], body if body is not None else {})[1]

    def settle(self, driver, collect, methods=("CASH",)):
        version = self.call(driver, "/payment-settings")["version"]
        return self.call(driver, "/payment-settings", {"collect": collect, "direct_methods": list(methods), "expected_version": version})

    def book(self, pay_with=None, rider="rider-a", hours=2):
        body = {"origin_id": "v1-katy-0", "destination_id": "v1-iah-0", "pickup_at": (self.now + timedelta(hours=hours)).isoformat(),
                "return_at": None, "vehicle": "SEDAN", "seats": 1, "bags": 1}
        if pay_with:
            body["pay_with"] = pay_with
        return self.call(rider, "/itineraries", body)["ride_ids"][0]

    def invite(self, driver):
        return next((i for i in self.call(driver, "/invitations") if i["zone"] == "Katy"), None)

    def ride(self, rid, rider="rider-a"):
        return next(r for r in self.call(rider, "/requests") if r["id"] == rid)

    def assign(self, rid, driver="driver-a", rider="rider-a"):
        i = self.invite(driver)
        offer = self.call(driver, f"/invitations/{i['invitation_id']}/bid", {"driver_fare_cents": i["suggested_fare_cents"]})
        offer = next(o for o in self.call(rider, f"/requests/{rid}/offers") if o["offer_id"] == offer["offer_id"])
        self.call(rider, f"/requests/{rid}/accept", {"offer_id": offer["offer_id"]})
        return offer

    def start(self, rid, driver="driver-a", rider="rider-a"):
        self.now = datetime.fromisoformat(self.ride(rid, rider)["pickup_at"])
        for stage in ("EN_ROUTE", "ARRIVED"):
            self.call(driver, f"/requests/{rid}/driver-stage", {"expected_version": self.ride(rid, rider)["version"], "stage": stage})
        pin = self.call(rider, f"/requests/{rid}/issue-pin", {"expected_version": self.ride(rid, rider)["version"], "identity_matched": True})["pin"]
        self.call(driver, f"/requests/{rid}/start", {"expected_version": self.ride(rid, rider)["version"], "pin": pin})

    def complete(self, rid, driver="driver-a", rider="rider-a"):
        self.now += timedelta(hours=1)
        self.call(driver, f"/requests/{rid}/complete", {"expected_version": self.ride(rid, rider)["version"]})

    def test_who_pays_how(self):
        self.assertEqual(resolve("EITHER", "EITHER"), "IN_APP")
        self.assertEqual(resolve("EITHER", "DIRECT"), "DIRECT")
        self.assertEqual(resolve("DIRECT", "EITHER"), "DIRECT")
        self.assertIsNone(resolve("IN_APP", "DIRECT"))
        self.assertIsNone(resolve("DIRECT", "IN_APP"))

    def test_same_price_for_the_rider_either_way(self):
        app, direct = breakdown(8000, "IAH", collection="IN_APP"), breakdown(8000, "IAH", collection="DIRECT")
        self.assertEqual(app["total_cents"], direct["total_cents"])
        self.assertEqual(app["total_cents"], 8000 + app["insurance_cents"] + app["external_fee_cents"])
        self.assertEqual(app["app_fee_cents"], -(-app["total_cents"] * 5 // 100))
        self.assertEqual(app["driver_payout_cents"], 8000 - app["app_fee_cents"])
        self.assertEqual((direct["driver_payout_cents"], direct["app_fee_cents"]), (8000, 0))
        self.assertEqual(direct["owed_to_coop_cents"], direct["insurance_cents"] + direct["external_fee_cents"])

    def test_in_app_payment_requested_and_paid(self):
        rid = self.book()
        offer = self.assign(rid)
        self.assertEqual(offer["pricing"]["collection"], "IN_APP")
        with self.assertRaises(Problem):
            self.call("driver-a", f"/requests/{rid}/request-payment", {})  # not before the rider is in the car
        self.start(rid)
        with self.assertRaises(Problem):
            self.call("driver-a", f"/requests/{rid}/collected", {"method": "CASH", "moment": "PICKUP"})
        self.assertEqual(self.call("driver-a", f"/requests/{rid}/request-payment", {})["collection_status"], "REQUESTED")
        self.complete(rid)
        self.assertEqual(self.call("rider-a", f"/requests/{rid}/pay", {})["collection_status"], "PAID")
        money = self.call("driver-a", "/collections")
        self.assertEqual((money["in_app_rides"], money["unpaid_in_app_rides"]), (1, 0))
        self.assertEqual(money["app_fees_cents"], offer["pricing"]["app_fee_cents"])
        self.assertEqual(money["in_app_payout_cents"], offer["pricing"]["driver_payout_cents"])

    def test_direct_only_driver_gets_only_rides_they_can_take(self):
        self.settle("driver-a", "DIRECT", ["CASH", "ZELLE"])
        self.book("IN_APP")
        self.assertIsNone(self.invite("driver-a"), "an in-app rider isn't offered to a cash-only driver")
        self.assertIsNotNone(self.invite("driver-b"))
        rid = self.book("EITHER", rider="rider-b", hours=3)
        offer = self.assign(rid, rider="rider-b")
        self.assertEqual((offer["pricing"]["collection"], offer["direct_methods"]), ("DIRECT", ["CASH", "ZELLE"]))
        self.assertEqual(offer["pricing"]["driver_payout_cents"], offer["pricing"]["driver_fare_cents"])
        self.start(rid, rider="rider-b")
        done = self.call("driver-a", f"/requests/{rid}/collected", {"method": "ZELLE", "moment": "PICKUP"})
        self.assertEqual((done["collection_status"], done["collected_method"], done["collected_moment"]), ("COLLECTED", "ZELLE", "PICKUP"))
        with self.assertRaises(Problem):
            self.call("rider-b", f"/requests/{rid}/pay", {})
        self.complete(rid, rider="rider-b")
        money = self.call("driver-a", "/collections")
        self.assertEqual(money["direct_rides"], 1)
        self.assertEqual(money["owed_to_coop_cents"], offer["pricing"]["owed_to_coop_cents"])
        self.assertEqual(money["collected_directly_cents"], offer["pricing"]["total_cents"])

    def test_rider_paying_cash_skips_in_app_only_drivers(self):
        self.settle("driver-a", "IN_APP", [])
        self.book("DIRECT")
        self.assertIsNone(self.invite("driver-a"))
        self.assertIsNotNone(self.invite("driver-b"))

    def test_settings_are_checked(self):
        for collect, methods in (("CARD", ["CASH"]), ("DIRECT", []), ("DIRECT", ["BITCOIN"]), ("EITHER", ["CASH", "CASH"])):
            with self.assertRaises(Problem):
                self.settle("driver-a", collect, methods)
        with self.assertRaises(Problem):
            self.call("driver-a", "/payment-settings", {"collect": "DIRECT", "direct_methods": ["CASH"], "expected_version": 7})
        with self.assertRaises(Problem):
            self.call("rider-a", "/payment-settings")
        with self.assertRaises(Problem):
            self.book("CARD")


class SignedInMode(unittest.TestCase):
    def test_signed_in_mode_keeps_its_checkout(self):
        from backend.pilot_market import PilotMarket
        self.assertFalse(PilotMarket.PAYMENT_CHOICE)
        self.assertGreater(breakdown(8000, "IAH")["estimated_processing_cents"], 0, "the original model is unchanged")


if __name__ == "__main__":
    unittest.main()
