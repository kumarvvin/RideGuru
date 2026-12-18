# SPDX-License-Identifier: AGPL-3.0-only
"""Public cost ledger: open to anyone, totals only, dues computed with the subscription policy."""
import re
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from backend.community_market import CommunityMarket
from backend.community_store import SQLiteMarket
from backend.ledger import BUDGET

ROOT = Path(__file__).resolve().parents[1]


class Ledger(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 18, 18, tzinfo=timezone.utc)
        self.market = CommunityMarket(lambda: self.now)

    def done(self, driver, days_ago, n=1):
        for i in range(n):
            rid = f"{driver}-{days_ago}-{i}"
            self.market._requests[rid] = {"id": rid, "status": "COMPLETED", "driver": driver, "passenger": "rider-a",
                                          "completed_at": (self.now - timedelta(days=days_ago, minutes=i)).isoformat()}

    def ledger(self):
        status, body = self.market.dispatch("GET", "/public/ledger", None, {})
        self.assertEqual(status, 200)
        return body

    def test_open_to_anyone_in_both_modes(self):
        self.assertEqual(self.ledger()["monthly_costs_cents"], sum(b["cents"] for b in BUDGET))
        with tempfile.TemporaryDirectory() as folder:
            pilot = SQLiteMarket(Path(folder) / "p.sqlite3", lambda: self.now, mode="pilot")
            status, body = pilot.pilot_dispatch("GET", "/public/ledger", None, {})
            self.assertEqual((status, body["status"]), (200, "UNDERFUNDED"))

    def test_dues_follow_the_subscription_policy(self):
        self.done("driver-a", 40)          # first trip: starts the free month
        self.done("driver-a", 2, n=3)      # 3 trips on one day: $4.50
        self.done("driver-a", 1, n=9)      # 9 trips: capped at $10.00
        self.done("driver-b", 5, n=4)      # driver-b's first month: free
        body = self.ledger()
        self.assertEqual(body["last_30_days"], {"income_cents": 450 + 1000, "trips": 16, "free_trips": 4, "drivers": 2})
        self.assertEqual(body["coverage_percent"], round(1450 * 100 / body["monthly_costs_cents"]))

    def test_totals_only(self):
        self.done("driver-a", 3)
        text = str(self.ledger())
        for private in ("driver-a", "rider-a", "passenger", "completed_at"):
            self.assertNotIn(private, text)

    def test_status_thresholds(self):
        import backend.ledger as ledger
        self.done("driver-a", 60)
        self.done("driver-a", 1, n=7)  # one capped day: $10.00
        cases = ((1000, "FUNDED"), (1999, "AT_RISK"), (2100, "UNDERFUNDED"))
        original = ledger.BUDGET
        try:
            for costs, status in cases:
                ledger.BUDGET = ({"area": "Test", "item": "Test", "cents": costs, "kind": "SERVICE"},)
                self.assertEqual(self.ledger()["status"], status, costs)
        finally:
            ledger.BUDGET = original

    def test_page_is_served_and_self_contained(self):
        page = (ROOT / "web" / "costs.html").read_text()
        self.assertTrue(page.startswith("<!DOCTYPE html>"))
        self.assertIn('fetch("/public/ledger")', page)
        self.assertEqual(re.findall(r'(?:src|href)="(https?://[^"]+)"', page), [])
        self.assertNotIn("innerHTML", page)
        for server in ("community_local.py", "pilot_local.py"):
            self.assertIn('"/costs": ("costs.html"', (ROOT / server).read_text())


if __name__ == "__main__":
    unittest.main()
