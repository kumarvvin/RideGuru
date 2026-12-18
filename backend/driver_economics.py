# SPDX-License-Identifier: AGPL-3.0-only
"""Empty miles before a pickup, for drivers deciding whether to offer (DRV-03).

When a driver has a booked ride that ends before an invitation's pickup hour,
the empty drive is from that ride's drop-off area to the new pickup area:
straight-line distance between area centers x 1.3 for roads. Without such a
ride the start point is unknown (no GPS is used), so nothing is estimated.
"""
from math import asin, cos, radians, sin, sqrt

from .community_recovery import location, start
from .local_routing import POINTS

ROAD_FACTOR = 1.3


def miles_between(a, b):
    (la1, lo1), (la2, lo2) = POINTS[a], POINTS[b]
    x = sin(radians(la2 - la1) / 2) ** 2 + cos(radians(la1)) * cos(radians(la2)) * sin(radians(lo2 - lo1) / 2) ** 2
    return 3958.8 * 2 * asin(sqrt(x))


def approach(itinerary, candidate, window_start):
    """{"from_area", "miles10"} for the empty drive from the previous drop-off, or None."""
    previous = [r for r in itinerary if start(r) < window_start]
    if not previous:
        return None
    last = max(previous, key=start)
    origin, target = location(last, True)[1], location(candidate)[1]
    if origin not in POINTS or target not in POINTS:
        return None
    return {"from_area": origin, "miles10": round(miles_between(origin, target) * ROAD_FACTOR * 10)}
