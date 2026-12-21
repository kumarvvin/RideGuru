# SPDX-License-Identifier: AGPL-3.0-only
"""Prices before booking, for any two points (the "Where to?" screen).

For each car type the rider sees:
- Book now: the public rate-card fare, fixed; the first driver to accept gets
  the ride (quick demo only until per-rider payment holds exist).
- Get offers: drivers send their own prices, never above the published cap.

Totals include the itemized pass-through costs (airport fee, insurance, card
processing) exactly as a booked ride would. Nothing is stored.
"""
from .app import dt
from .community_market import fields, breakdown
from . import fair_fares, places_geo, rate_cards
from .community_experience import CAPACITY

POLICY = "rideguru-quotes-v1"


class Quotes:
    QUOTE_VEHICLES = ("SEDAN",)  # quick demo drivers drive sedans
    BOOK_NOW_ALLOWED = True

    def quote(self, rider, body):
        fields(body, ("pickup", "dropoff", "pickup_at"))
        a, b = places_geo.point(body["pickup"], "pickup"), places_geo.point(body["dropoff"], "drop-off")
        trip = places_geo.corridor(a, b)
        miles10, minutes, source = places_geo.route_estimate(a, b)
        when = dt(body["pickup_at"]) if body["pickup_at"] is not None else self.clock()
        card = rate_cards.current(self.clock())
        options = []
        for vehicle in self.QUOTE_VEHICLES:
            probe = {"vehicle": vehicle, "distance_miles10": miles10, "duration_min": minutes,
                     "pickup_at": when.isoformat(), "stops": [], "rate_card_version": card["version"]}
            fare = fair_fares.suggested_fare(probe)
            seats, bags = len(CAPACITY[vehicle]), max(CAPACITY[vehicle])
            option = {"vehicle": vehicle, "seats": seats, "bags": bags,
                      "suggested_fare_cents": fare,
                      "suggested_total_cents": breakdown(fare, trip["airport"], collection=self._display_collection())["total_cents"],
                      "max_total_cents": breakdown(fair_fares.max_fare(fare), trip["airport"], collection=self._display_collection())["total_cents"]}
            if self.BOOK_NOW_ALLOWED:
                option["book_now_total_cents"] = option["suggested_total_cents"]
            options.append(option)
        if trip["direction"] == "CITY":
            ends = (trip["zone"], trip["destination_zone"])
        elif trip["direction"] == "TO_AIRPORT":
            ends = (trip["zone"], trip["airport"])
        else:
            ends = (trip["airport"], trip["zone"])
        return {"pickup": a, "dropoff": b, "from_area": ends[0], "to_area": ends[1],
                "direction": trip["direction"], "airport": trip["airport"],
                "distance_miles10": miles10, "duration_min": minutes,
                "book_now_available": self.BOOK_NOW_ALLOWED, "options": options,
                "rate_card_version": card["version"], "policy_version": POLICY,
                "distance_source": source,
                "notice": ("Price from the road route; it's fixed once you book." if source == "ROAD"
                           else "Estimate from straight-line distance; the price is fixed once you book.")}
