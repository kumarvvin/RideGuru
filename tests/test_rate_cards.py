# SPDX-License-Identifier: AGPL-3.0-only
"""Versioned rate cards: public, dated, and a booked ride keeps its card."""
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from backend import fair_fares, rate_cards
from backend.community_market import DEMO_ACTORS, CommunityMarket


class RateCards(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 18, 18, tzinfo=timezone.utc)
        self.market = CommunityMarket(lambda: self.now)

    def book(self):
        return self.market.dispatch("POST", "/itineraries", DEMO_ACTORS["rider-a"], {
            "request_id": "card-test-" + str(len(self.market._requests)).zfill(4), "origin_id": "v1-katy-0", "destination_id": "v1-iah-0",
            "pickup_at": (self.now + timedelta(hours=30)).isoformat(), "return_at": None, "vehicle": "SEDAN", "seats": 1, "bags": 1})[1]["ride_ids"][0]

    def test_public_card_is_open_to_anyone(self):
        status, body = self.market.dispatch("GET", "/public/rates", None, {})
        self.assertEqual(status, 200)
        self.assertEqual(body["current"]["version"], "houston-sandbox-2026-12-v2")
        self.assertEqual(body["current"]["vehicles"]["SEDAN"]["per_mile_cents"], 115)
        self.assertEqual(body["current"]["driver_raise_cap_percent"], fair_fares.RAISE_CAP_BPS // 100)

    def test_a_booked_ride_keeps_its_card(self):
        first = self.book()
        before = fair_fares.suggested_fare(self.market._requests[first])
        dearer = dict(rate_cards.CARDS[0], version="houston-test-2027-01", effective_from=(self.now + timedelta(days=1)).isoformat(),
                      vehicles={k: dict(v, per_mile_cents=v["per_mile_cents"] * 2) for k, v in rate_cards.CARDS[0]["vehicles"].items()})
        with mock.patch.object(rate_cards, "CARDS", rate_cards.CARDS + (dearer,)):
            self.assertEqual(rate_cards.public(self.now)["upcoming"][0]["version"], "houston-test-2027-01", "announced before it applies")
            self.now += timedelta(days=2)
            second = self.book()
            self.assertEqual(self.market._requests[second]["rate_card_version"], "houston-test-2027-01")
            self.assertEqual(fair_fares.suggested_fare(self.market._requests[first]), before, "earlier booking unchanged")
            self.assertGreater(fair_fares.suggested_fare(self.market._requests[second]), before)

    def test_offer_records_the_card(self):
        self.book()
        inv = self.market.dispatch("GET", "/invitations", DEMO_ACTORS["driver-a"], {})[1][0]
        offer = self.market.dispatch("POST", f"/invitations/{inv['invitation_id']}/bid", DEMO_ACTORS["driver-a"],
                                     {"request_id": "card-test-bid1", "driver_fare_cents": inv["suggested_fare_cents"]})[1]
        self.assertEqual(offer["pricing"]["rate_card_version"], "houston-sandbox-2026-12-v2")


if __name__ == "__main__":
    unittest.main()


class RatesPage(unittest.TestCase):
    def test_page_is_served_and_self_contained(self):
        import re
        from pathlib import Path
        root = Path(__file__).resolve().parents[1]
        page = (root / "web" / "rates.html").read_text()
        self.assertIn('fetch("/public/rates")', page)
        self.assertNotIn("innerHTML", page)
        self.assertEqual(re.findall(r'(?:src|href)="(https?://[^"]+)"', page), [])
        for server in ("community_local.py", "pilot_local.py"):
            self.assertIn('"/rates": ("rates.html"', (root / server).read_text())
