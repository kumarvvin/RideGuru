# SPDX-License-Identifier: AGPL-3.0-only
"""Synthetic area-to-area estimates. Never use for live navigation or fares."""
from math import asin, ceil, cos, radians, sin, sqrt
from .local_routing import POINTS
from .pricing import ROUTES

ZONES = frozenset(POINTS).difference(ROUTES)


def estimate(origin, destination):
    """Return tenths of a mile and minutes for distinct approved areas."""
    if origin not in ZONES or destination not in ZONES or origin == destination:
        raise ValueError("Two distinct city zones required")
    a, x = map(radians, POINTS[origin])
    b, y = map(radians, POINTS[destination])
    h = sin((a-b)/2)**2 + cos(a)*cos(b)*sin((x-y)/2)**2
    # Fixture assumptions: 25% indirect travel, 35 mph and five minutes local access.
    miles10 = ceil(2 * 3958.8 * asin(sqrt(h)) * 1.25 * 10)
    return miles10, 5 + ceil(miles10 * 6 / 35)


def endpoints(ride):
    if ride["direction"] == "CITY":
        return ride["zone"], ride["destination_zone"]
    if ride["direction"] == "TO_AIRPORT":
        return ride["zone"], ride["airport"]
    return ride["airport"], ride["zone"]
