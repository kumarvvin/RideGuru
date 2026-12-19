# SPDX-License-Identifier: AGPL-3.0-only
"""Driver subscription (Requirements v5, DRV-15)."""
from datetime import date
import unittest

from backend.app import Problem
from backend.community_market import CommunityMarket, DEMO_ACTORS
from backend.subscriptions import DAILY_CAP_CENTS, PER_TRIP_CENTS, statement


def at(day, hour="15:00"):
    return f"{day}T{hour}:00+00:00"


class Statement(unittest.TestCase):
    def test_new_driver_owes_nothing(self):
        s = statement([], date(2027, 2, 1))
        self.assertEqual((s["member_since"], s["today"]["dues_cents"], s["total_dues_cents"]), (None, 0, 0))

    def test_first_thirty_days_are_free(self):
        stamps = [at("2027-01-01")] * 5 + [at("2027-01-30")] * 3 + [at("2027-01-31")] * 2
        s = statement(stamps, date(2027, 1, 31))
        self.assertEqual((s["member_since"], s["free_until"]), ("2027-01-01", "2027-01-30"))
        self.assertEqual(s["today"], {"date": "2027-01-31", "trips": 2, "free": False, "dues_cents": 2 * PER_TRIP_CENTS})
        self.assertEqual(s["total_dues_cents"], 2 * PER_TRIP_CENTS)

    def test_per_trip_fee_never_exceeds_the_daily_pass(self):
        stamps = [at("2027-01-01")] + [at("2027-03-02")] * 20
        s = statement(stamps, date(2027, 3, 2))
        self.assertEqual(s["today"]["dues_cents"], DAILY_CAP_CENTS)

    def test_no_charge_on_days_without_trips(self):
        stamps = [at("2027-01-01"), at("2027-03-01"), at("2027-03-03")]
        s = statement(stamps, date(2027, 3, 3))
        self.assertEqual(s["last_30_days"], {"trips": 2, "days_driven": 2, "dues_cents": 2 * PER_TRIP_CENTS})

    def test_days_follow_houston_time(self):
        # 03:00 UTC on March 2 is still March 1 in Houston.
        stamps = [at("2027-01-01"), at("2027-03-02", "03:00"), at("2027-03-02", "15:00")]
        days = {d["date"]: d["trips"] for d in statement(stamps, date(2027, 3, 2))["recent_days"]}
        self.assertEqual(days, {"2027-03-02": 1, "2027-03-01": 1})


class Endpoint(unittest.TestCase):
    def test_drivers_only(self):
        m = CommunityMarket()
        self.assertEqual(m.dispatch("GET", "/subscription", DEMO_ACTORS["driver-a"], None)[0], 200)
        with self.assertRaises(Problem) as err:
            m.dispatch("GET", "/subscription", DEMO_ACTORS["rider-a"], None)
        self.assertEqual(err.exception.status, 404)


if __name__ == "__main__":
    unittest.main()
