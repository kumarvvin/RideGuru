# SPDX-License-Identifier: AGPL-3.0-only
"""#110: money counts as earned or spent only once it is recorded as paid, and the rider's
trip-complete lines add up to what the rider pays."""
import re
import unittest
from datetime import date
from pathlib import Path

from backend.driver_statement import build, payment_status
from tests.test_driver_statement import ride
from tests import test_journey_complete as _journey

ROOT = Path(__file__).resolve().parent.parent
TODAY = date(2026, 12, 19)


class Statement(unittest.TestCase):
    def test_unpaid_rides_are_receivable_not_income(self):
        rides = [ride("a" * 8, "2026-12-15", 7775, fee=419), ride("b" * 8, "2026-12-16", 7775, fee=419, paid=False),
                 ride("c" * 8, "2026-12-17", 5000, collection="DIRECT", paid=False)]
        s = build(rides, "week", TODAY)
        self.assertEqual((s["trips"], s["paid_trips"], s["pending_trips"]), (3, 1, 2))
        self.assertEqual(s["fares_cents"], 7775)
        self.assertEqual(s["card_fees_cents"], 419)
        self.assertEqual(s["net_before_car_costs_cents"], 7775 - 419 - s["dues_cents"])
        self.assertEqual(s["receivable_cents"], (7775 - 419) + 5000)
        self.assertEqual({r["payment_status"] for r in s["rows"]}, {"PAID", "PENDING"})
        self.assertEqual(s["miles10"], 600)   # every trip's miles still count as driving

    def test_the_synthetic_83_75_trip_from_the_report(self):
        r = ride("d" * 8, "2026-12-18", 7775, fee=419, total=8375)
        r["locked_pricing"].update(insurance_cents=300, external_fee_cents=300)
        s = build([r], "week", TODAY)
        self.assertEqual(s["gross_cents"], 7775)
        self.assertEqual(s["net_before_car_costs_cents"] + s["dues_cents"], 7356)

    def test_payment_states(self):
        r = ride("e" * 8, "2026-12-18", 1000, paid=False)
        self.assertEqual(payment_status(r), "PENDING")
        r["collection_status"] = "REQUESTED"
        self.assertEqual(payment_status(r), "PENDING")
        r["collection_status"] = "COLLECTED"   # a direct-pay word on an in-app ride doesn't count
        self.assertEqual(payment_status(r), "PENDING")
        self.assertEqual(payment_status(r, "AUTHORIZED"), "PENDING")
        self.assertEqual(payment_status(r, "CAPTURED"), "PAID")
        self.assertEqual(payment_status(r, "REFUNDED"), "REFUNDED")
        refunded = build([ride("f" * 8, "2026-12-18", 1000)], "week", TODAY, lambda _: "REFUNDED")
        self.assertEqual((refunded["fares_cents"], refunded["receivable_cents"]), (0, 0))


class BusinessStatement(_journey.JourneyComplete):
    def test_outstanding_until_the_rider_pays(self):
        self.business()
        rid = self.finish()
        self.call("rider-a", f"/requests/{rid}/trip-profile", {"profile": "BUSINESS", "purpose": "Client visit"})
        st = self.call("rider-a", "/travel-profiles/statement/month")
        self.assertEqual(st["rides"][0]["payment_status"], "PENDING")
        self.assertEqual((st["paid_cents"], st["outstanding_cents"]), (0, st["total_cents"]))
        self.call("rider-a", f"/requests/{rid}/pay", {})
        st = self.call("rider-a", "/travel-profiles/statement/month")
        self.assertEqual((st["rides"][0]["payment_status"], st["paid_cents"], st["outstanding_cents"]), ("PAID", st["total_cents"], 0))
        earned = self.call("driver-a", "/driver/statement/week")
        self.assertEqual(earned["pending_trips"], 0)
        self.assertEqual(earned["fares_cents"], self.ride(rid)["locked_pricing"]["driver_fare_cents"])


for _name in [n for n in dir(_journey.JourneyComplete) if n.startswith("test_")]:
    setattr(BusinessStatement, _name, None)   # those run in test_journey_complete


class RiderLines(unittest.TestCase):
    def test_trip_complete_card_never_adds_the_driver_side_fee(self):
        web = (ROOT / "web/app.html").read_text()
        phone = (ROOT / "mobile/src/screens/LiveTrip.tsx").read_text()
        done = web[web.index("function doneCard("):web.index("function doneCard(") + 2500]
        self.assertNotRegex(done, r"const fees = [^;]*app_fee_cents")
        self.assertNotRegex(phone, r'line\("Card processing"[^\n]*app_fee_cents')


if __name__ == "__main__":
    unittest.main()
