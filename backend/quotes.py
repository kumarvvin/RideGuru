# SPDX-License-Identifier: AGPL-3.0-only
"""Prices before booking, for any two points (the "Where to?" screen).

For each car type the rider sees:
- Book now: the public rate-card fare, fixed; the first driver to accept gets
  the ride (quick demo only until per-rider payment holds exist).
- Get offers: drivers send their own prices, never above the published cap.

Totals include the itemized pass-through costs (airport fee, insurance, card
processing) exactly as a booked ride would. Nothing is stored.
"""
from datetime import timedelta

from .app import dt
from .community_market import fields, breakdown
from . import fair_fares, places_geo, rate_cards, road_routing, traffic
from .community_experience import CAPACITY

POLICY = "rideguru-quotes-v2"
CLASS_NAMES = {"SEDAN": "Standard", "COMFORT": "Comfort", "XL": "XL", "SUV": "SUV", "PREMIUM": "Premium"}
NOW_PICKUP_MIN = 10   # a "ride now" pickup is booked about ten minutes out (web: pickupAt)


class Quotes:
    QUOTE_VEHICLES = ("SEDAN", "COMFORT", "XL", "SUV", "PREMIUM")
    BOOK_NOW_ALLOWED = True

    def _class_available(self, vehicle, trip, when, minutes, miles10):
        """Drivers who would be invited to this trip right now: the same check dispatch uses
        (_available: verified, online through the trip, payment and business rules, eligibility,
        holds and real schedule conflicts with travel buffers). Read only: nothing is reserved."""
        probe = {"id": "quote-probe", "status": "REQUESTED", "vehicle": vehicle, "seats": 1, "bags": 1,
                 "pickup_at": when.isoformat(), "duration_min": minutes, "distance_miles10": miles10,
                 "airport": trip["airport"], "direction": trip["direction"], "zone": trip["zone"]}
        if trip.get("destination_zone"):
            probe["destination_zone"] = trip["destination_zone"]
        return sum(1 for d in sorted(self._profiles) if self._available(d, probe))

    def quote(self, rider, body):
        fields(body, ("pickup", "dropoff", "pickup_at"))
        a, b = places_geo.point(body["pickup"], "pickup"), places_geo.point(body["dropoff"], "drop-off")
        trip = places_geo.corridor(a, b)
        miles10, minutes, source = places_geo.route_estimate(a, b)
        now_ride = body["pickup_at"] is None
        when = dt(body["pickup_at"]) if not now_ride else self.clock() + timedelta(minutes=NOW_PICKUP_MIN)
        card = rate_cards.current(self.clock())
        # #140: an area that isn't offered refuses the quote; a car type that isn't offered is listed, not priced.
        service_version = self.check_new_booking(trip, None, when)
        from .service_policy import blocked, CLASS_NAMES as SERVICE_NAMES
        rules = self.service_rules()["settings"]
        options, unavailable = [], []
        for vehicle in self.QUOTE_VEHICLES:
            why = blocked(rules, trip, vehicle)
            if why:
                unavailable.append({"vehicle": vehicle, "name": SERVICE_NAMES[vehicle], "reason": why})
                continue
            probe = {"vehicle": vehicle, "distance_miles10": miles10, "duration_min": minutes,
                     "pickup_at": when.isoformat(), "stops": [], "rate_card_version": card["version"]}
            fare = fair_fares.suggested_fare(probe)
            seats, bags = len(CAPACITY[vehicle]), max(CAPACITY[vehicle])
            available = self._class_available(vehicle, trip, when, minutes, miles10)
            option = {"vehicle": vehicle, "name": CLASS_NAMES[vehicle], "seats": seats, "bags": bags,
                      "drivers_available": available,
                      # No live driver positions in a quote: the pickup time is the booked one, never a guessed ETA.
                      "pickup_eta_min": None,
                      "suggested_fare_cents": fare,
                      "suggested_total_cents": breakdown(fare, trip["airport"], collection=self._display_collection())["total_cents"],
                      "max_total_cents": breakdown(fair_fares.max_fare(fare), trip["airport"], collection=self._display_collection())["total_cents"]}
            if self.BOOK_NOW_ALLOWED and available:   # nobody to take it now: offers only
                option["book_now_total_cents"] = option["suggested_total_cents"]
            options.append(option)
        if trip["direction"] == "CITY":
            ends = (trip["zone"], trip["destination_zone"])
        elif trip["direction"] == "TO_AIRPORT":
            ends = (trip["zone"], trip["airport"])
        else:
            ends = (trip["airport"], trip["zone"])
        traffic_min, traffic_level = traffic.with_traffic(minutes, when)
        return {"pickup": a, "dropoff": b, "route_shape": road_routing.shape(a, b),
                "duration_traffic_min": traffic_min, "traffic": traffic_level, "from_area": ends[0], "to_area": ends[1],
                "direction": trip["direction"], "airport": trip["airport"],
                "distance_miles10": miles10, "duration_min": minutes,
                "book_now_available": self.BOOK_NOW_ALLOWED, "options": options,
                "rate_card_version": card["version"], "policy_version": POLICY,
                "service_policy_version": service_version, "unavailable_classes": unavailable,
                "distance_source": source,
                "notice": ("Price from the road route; it's fixed once you book." if source == "ROAD"
                           else "Estimate from straight-line distance; the price is fixed once you book.")}
