# SPDX-License-Identifier: AGPL-3.0-only
"""Fair fares (Requirements v5, PRICE-01 and PRICE-04).

The server computes a suggested fare from the public rate card for every ride.
A driver may offer that fare or raise it by at most RAISE_CAP_BPS. Drivers keep
100% of the fare: no commission and no platform fee. The rider also pays the
actual pass-through costs (trip insurance, airport fee, payment processing),
each shown as its own line. Sandbox figures only; real insurance and fees come
from signed contracts.
"""
from datetime import datetime

from .pricing import VEHICLES, STOP_FEE, ceildiv, pct, peak

POLICY_VERSION = "rideguru-fair-fares-v1"
RAISE_CAP_BPS = 3000  # a driver may ask up to 30% above the suggested fare
RAISE_STEPS_BPS = (0, 1000, 2000, 3000)
# Sandbox allocation of per-trip insurance (v4 planning assumption, not a quote).
TRIP_INSURANCE_CENTS = 300


def suggested_fare(ride):
    """Rate-card fare in cents for a stored ride. Deterministic; never client supplied."""
    v = VEHICLES[ride["vehicle"]]
    metered = max(v.minimum, v.base + ceildiv(ride["distance_miles10"] * v.mile, 10) + ride["duration_min"] * v.minute)
    when = ride["pickup_at"]
    pickup = datetime.fromisoformat(when) if isinstance(when, str) else when
    _, peak_bps = peak(pickup)
    return metered + pct(metered, min(2000, peak_bps)) + STOP_FEE * len(ride.get("stops") or ())


def max_fare(suggested):
    return suggested + pct(suggested, RAISE_CAP_BPS)


def raise_steps(suggested):
    """The offer buttons a driver sees: suggested, then +10%, +20%, +30%."""
    return [suggested + pct(suggested, bps) for bps in RAISE_STEPS_BPS]
