# SPDX-License-Identifier: AGPL-3.0-only
"""Versioned public rate cards (Requirements v5 PRICE-02).

Every ride records the rate card in effect when it was booked, and its
suggested fare always comes from that card, so a later change never moves the
price of a ride already booked. Cards are public (GET /public/rates) with
their effective dates, so drivers and riders see a change before it applies.
Figures are sandbox planning numbers, not a published tariff.
"""
from datetime import datetime, timezone

from .pricing import STOP_FEE, VEHICLES

CARDS = (
    {
        "version": "houston-sandbox-2026-12-v2",
        "effective_from": "2026-12-01T06:00:00+00:00",
        "area": "Houston (test)",
        "vehicles": {name: {"base_cents": v.base, "per_mile_cents": v.mile, "per_minute_cents": v.minute,
                            "minimum_cents": v.minimum, "seats": v.seats, "bags": v.bags} for name, v in VEHICLES.items()},
        "stop_cents": STOP_FEE,
        "peak": [{"name": "Weekday commute", "when": "Mon–Fri 6–9 am and 4–7 pm", "percent": 8},
                 {"name": "Overnight", "when": "Every day 11 pm–5 am", "percent": 8}],
        "peak_cap_percent": 20,
        "driver_raise_cap_percent": 30,
        "note": "Sandbox planning figures for the test version.",
    },
)


def _at(value):
    return datetime.fromisoformat(value) if isinstance(value, str) else value


def current(now=None):
    """The card in effect at `now` (the latest one already effective)."""
    now = now or datetime.now(timezone.utc)
    live = [c for c in CARDS if _at(c["effective_from"]) <= now]
    return max(live, key=lambda c: _at(c["effective_from"])) if live else CARDS[0]


def by_version(version):
    return next((c for c in CARDS if c["version"] == version), None)


def for_ride(ride):
    """The card a ride was booked under; rides booked before versioning use the first card."""
    return by_version(ride.get("rate_card_version")) or CARDS[0]


def public(now):
    from . import fair_fares, subscriptions
    from .community_market import EXTERNAL_FEES
    card = current(now)
    example = {"vehicle": "SEDAN", "distance_miles10": 450, "duration_min": 60, "stops": [],
               "pickup_at": "2026-12-19T19:00:00+00:00", "rate_card_version": card["version"]}
    return {"current": card, "upcoming": [c for c in CARDS if _at(c["effective_from"]) > now],
            "pass_through": {"trip_insurance_cents": fair_fares.TRIP_INSURANCE_CENTS,
                             "airport_fee_cents": {k: v for k, v in EXTERNAL_FEES.items() if k},
                             "card_processing": "2.9% + 30¢"},
            "driver_subscription": {"per_trip_cents": subscriptions.PER_TRIP_CENTS, "daily_cap_cents": subscriptions.DAILY_CAP_CENTS,
                                    "free_days": subscriptions.FREE_DAYS},
            "example": {"route": "Katy → IAH", "vehicle": "SEDAN", "miles": 45.0, "minutes": 60, "when": "Saturday 1 pm",
                        "suggested_fare_cents": fair_fares.suggested_fare(example)},
            "history": [{"version": c["version"], "effective_from": c["effective_from"]} for c in CARDS],
            "policy": "Each ride keeps the rate card in effect when it was booked.", "synthetic": True}
