# SPDX-License-Identifier: AGPL-3.0-only
"""Driver earnings statement (upgrade brief, Phase C)."""
import unittest
from datetime import date

from backend.app import Problem
from backend.driver_statement import build, period_range
from tests.test_payment_choice import PaymentChoice


def ride(rid, day, fare, collection="IN_APP", fee=0, tip=None, miles10=200, total=None, paid=True):
    pricing = {"driver_fare_cents": fare, "driver_payout_cents": fare - fee, "app_fee_cents": fee, "collection": collection,
               "total_cents": total or fare + 700, "owed_to_coop_cents": 700 if collection == "DIRECT" else 0}
    return {"id": rid, "status": "COMPLETED", "completed_at": f"{day}T18:00:00+00:00", "direction": "TO_AIRPORT",
            "zone": "Katy", "airport": "IAH", "locked_pricing": pricing, "distance_miles10": miles10, "duration_min": 40,
            "tip": tip, "pickup_point": {"lat": 1, "lon": 2, "label": "home"},
            "collection_status": ("COLLECTED" if collection == "DIRECT" else "PAID") if paid else None}


class Periods(unittest.TestCase):
    def test_ranges(self):
        today = date(2026, 12, 19)
        self.assertEqual(period_range("week", today), (date(2026, 12, 13), today))
        self.assertEqual(period_range("year", today), (date(2026, 1, 1), today))
        self.assertEqual(period_range("last-year", today), (date(2025, 1, 1), date(2025, 12, 31)))
        with self.assertRaises(Problem):
            period_range("decade", today)


class Totals(unittest.TestCase):
    def test_money_adds_up_and_free_days_cost_nothing(self):
        rides = [ride("a", "2026-10-01", 5000, fee=290),                       # first trip: 30 free days start
                 ride("b", "2026-12-14", 6000, fee=330, tip={"amount_cents": 500, "status": "PAID"}),
                 ride("c", "2026-12-14", 4000, collection="DIRECT", tip={"amount_cents": 300, "status": "DIRECT"}),
                 ride("d", "2026-12-15", 3000, tip={"amount_cents": 900, "status": "PLANNED"})]  # an unpaid tip isn't income
        s = build(rides, "week", date(2026, 12, 19))
        self.assertEqual((s["trips"], s["fares_cents"], s["tips_cents"]), (3, 13000, 800))
        self.assertEqual((s["gross_cents"], s["card_fees_cents"]), (13800, 330))
        self.assertEqual(s["dues_cents"], 300 + 150)                           # two trips on the 14th, one on the 15th
        self.assertEqual(s["net_before_car_costs_cents"], 13800 - 330 - 450)
        self.assertEqual((s["direct_rides"], s["direct_pay_saved_cents"], s["owed_to_coop_cents"]), (1, 235, 700))
        self.assertEqual(s["miles10"], 600)
        self.assertEqual([w["week_of"] for w in s["weeks"]], ["2026-12-14"])
        self.assertEqual(s["weeks"][0]["fees_cents"], 330 + 450)
        self.assertEqual([r["ride_id"] for r in s["rows"]], ["d", "c", "b"])   # newest first

    def test_free_days(self):
        s = build([ride("a", "2026-12-14", 5000), ride("b", "2026-12-15", 5000)], "week", date(2026, 12, 19))
        self.assertEqual(s["dues_cents"], 0)

    def test_rows_carry_areas_not_addresses(self):
        row = build([ride("a", "2026-12-14", 5000)], "week", date(2026, 12, 19))["rows"][0]
        self.assertEqual((row["from_area"], row["to_area"]), ("Katy", "IAH"))
        self.assertNotIn("home", str(row))


class Route(PaymentChoice):
    def test_driver_gets_their_own_statement(self):
        rid = self.book()
        self.assign(rid)
        self.start(rid)
        self.complete(rid)
        s = self.call("driver-a", "/driver/statement/week")
        self.assertEqual(s["trips"], 1)
        self.assertEqual(s["rows"][0]["ride_id"], rid)
        self.assertEqual(self.call("driver-b", "/driver/statement/week")["trips"], 0)
        for actor, path, status in (("rider-a", "/driver/statement/week", 404), ("driver-a", "/driver/statement/decade", 404)):
            with self.assertRaises(Problem) as err:
                self.call(actor, path)
            self.assertEqual(err.exception.status, status)


if __name__ == "__main__":
    unittest.main()
