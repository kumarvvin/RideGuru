# SPDX-License-Identifier: AGPL-3.0-only
"""Any pickup or drop-off point, mapped onto RideGuru's service areas.

Riders can now pick a real point (their current location, or an address they
searched for) instead of a test place. Matching, shared rides, flash discounts
and driver invitations still work by area, so each point is snapped:

- within AIRPORT_RADIUS_MI of an airport's centre -> that airport;
- otherwise the nearest city area, if it's within SERVICE_RADIUS_MI.

Distance and time come from the road route (road_routing, an OSRM route planner)
when one is set up. Otherwise from the straight line between the two points with
the same model as city_routes.estimate (25% indirect travel, 35 mph, five minutes
to get going), and the quote says so. Live ETAs belong to the dispatch work (MATCH-08).

Drivers see only the area until a ride is theirs; the exact points are kept on
the ride for the rider and the assigned driver.
"""
from math import asin, ceil, cos, radians, sin, sqrt

from . import road_routing
from .app import Problem
from .local_routing import POINTS
from .pricing import ROUTES

AIRPORT_RADIUS_MI = {"IAH": 3.0, "HOU": 2.0}
SERVICE_RADIUS_MI = 20.0
MIN_TRIP_MI = 0.3
LABEL_MAX = 160


def miles_between(a, b):
    (la1, lo1), (la2, lo2) = a, b
    x, y, p, q = map(radians, (la1, lo1, la2, lo2))
    h = sin((p - x) / 2) ** 2 + cos(x) * cos(p) * sin((q - y) / 2) ** 2
    return 2 * 3958.8 * asin(sqrt(h))


def point(value, name):
    """Validate {lat, lon, label} from the rider. Coordinates are rounded to ~1 m."""
    if not isinstance(value, dict) or set(value) - {"lat", "lon", "label"} or not {"lat", "lon"} <= set(value):
        raise Problem(400, f"{name} needs lat and lon (and an optional label)")
    lat, lon = value["lat"], value["lon"]
    if type(lat) not in (int, float) or type(lon) not in (int, float) or not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise Problem(400, f"Invalid {name} coordinates")
    label = value.get("label") or ""
    if not isinstance(label, str) or len(label) > LABEL_MAX or any(ord(c) < 32 for c in label):
        raise Problem(400, f"Invalid {name} label")
    return {"lat": round(float(lat), 5), "lon": round(float(lon), 5), "label": label.strip() or f"{lat:.4f}, {lon:.4f}"}


def area_of(p):
    """The airport or city area a point belongs to."""
    here = (p["lat"], p["lon"])
    for airport, radius in AIRPORT_RADIUS_MI.items():
        if miles_between(here, POINTS[airport]) <= radius:
            return airport
    zones = [z for z in POINTS if z not in ROUTES]
    nearest = min(zones, key=lambda z: miles_between(here, POINTS[z]))
    if miles_between(here, POINTS[nearest]) > SERVICE_RADIUS_MI:
        raise Problem(400, "That place is outside the Houston service area")
    return nearest


def route_estimate(a, b):
    """(tenths of a mile, minutes, "ROAD" | "STRAIGHT_LINE") between two points."""
    straight = miles_between((a["lat"], a["lon"]), (b["lat"], b["lon"]))
    if straight < MIN_TRIP_MI:
        raise Problem(400, "Pickup and drop-off are too close together")
    by_road = road_routing.road(a, b)
    if by_road:
        return (*by_road, "ROAD")
    miles10 = ceil(straight * 1.25 * 10)
    return miles10, 5 + ceil(miles10 * 6 / 35), "STRAIGHT_LINE"


def estimate(a, b):
    """Tenths of a mile and minutes between two points (road route, else model estimate)."""
    return route_estimate(a, b)[:2]


def corridor(pickup, dropoff):
    """Areas and direction for a point-to-point trip, like itineraries.corridor."""
    a, b = area_of(pickup), area_of(dropoff)
    if a in ROUTES and b in ROUTES:
        raise Problem(400, "Airport-to-airport trips aren't offered")
    if a in ROUTES or b in ROUTES:
        airport, zone = (a, b) if a in ROUTES else (b, a)
        if zone not in ROUTES[airport]:
            raise Problem(400, f"Trips between {airport} and {zone} aren't offered yet")
        return dict(airport=airport, zone=zone, direction="FROM_AIRPORT" if a == airport else "TO_AIRPORT")
    return dict(airport=None, zone=a, destination_zone=b, direction="CITY")


def anchors(trip):
    """Catalog place IDs standing in for the two areas (the itinerary tables need them)."""
    if trip["direction"] == "CITY":
        a, b = trip["zone"], trip["destination_zone"]
    elif trip["direction"] == "TO_AIRPORT":
        a, b = trip["zone"], trip["airport"]
    else:
        a, b = trip["airport"], trip["zone"]
    slug = lambda area, i: "v1-" + area.lower().replace(" ", "-") + "-" + str(i)
    return slug(a, 0), slug(b, 1 if a == b else 0)
