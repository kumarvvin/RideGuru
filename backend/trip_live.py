# SPDX-License-Identifier: AGPL-3.0-only
"""What a rider sees while a ride happens: the driver and car, arrival estimates, ratings.

- Driver card: the driver's active garage car (make, model, year, colour, plate), their
  completed trips, and their rider rating once at least MIN_RATINGS riders rated them.
  Synthetic data only; the plate is the test plate on the garage record.
- Arrival estimates: minutes until the driver reaches the pickup (en route) and until
  drop-off (in the car). Estimates from the booked times and the trip's own duration,
  labelled as estimates; live GPS refines the map in pilot mode.
- Ratings in demo mode: the same POST /requests/{id}/feedback and GET /feedback as the
  pilot server, stored on the ride. Private: the driver sees an average, never one rating.
"""
from datetime import timedelta
from math import asin, ceil, cos, radians, sin, sqrt

from .app import Problem, dt, integer

POLICY_VERSION = "rideguru-trip-live-v1"
MIN_RATINGS = 3
FEEDBACK_TAGS = {
    "passenger": ("PUNCTUAL", "CLEAN_VEHICLE", "COURTEOUS", "HELPFUL", "SMOOTH_RIDE"),
    "driver": ("READY_AT_PICKUP", "COURTEOUS", "CLEAR_COMMUNICATION"),
}
DEFAULT_APPROACH_MIN = 8
MPH = 28            # the same planning speed and road factor as the map's estimate (web: estimateTo)
ROAD_FACTOR = 1.3


def miles_between(p, q):
    x = sin(radians(q[0] - p[0]) / 2) ** 2 + cos(radians(p[0])) * cos(radians(q[0])) * sin(radians(q[1] - p[1]) / 2) ** 2
    return 3958.8 * 2 * asin(sqrt(x))


def live_minutes(car, target):
    """Minutes from the car's shared point to a target, as the map works it out."""
    return max(1, round(miles_between(car, target) * ROAD_FACTOR / MPH * 60))


def ends_of(ride):
    """(pickup, drop-off) as [lat, lon]: the exact points when the ride has them, else the areas."""
    from .local_routing import POINTS
    if ride.get("direction") == "CITY":
        areas = ride.get("zone"), ride.get("destination_zone")
    elif ride.get("direction") == "TO_AIRPORT":
        areas = ride.get("zone"), ride.get("airport")
    else:
        areas = ride.get("airport"), ride.get("zone")
    out = []
    for point, area in zip((ride.get("pickup_point"), ride.get("dropoff_point")), areas):
        out.append([point["lat"], point["lon"]] if point else list(POINTS[area]) if area in POINTS else None)
    return out


def pickup_eta(ride, journey_view, now):
    """Minutes until the driver reaches the pickup, or None when that isn't meaningful."""
    if ride["status"] != "ASSIGNED" or journey_view.get("driver_stage") != "EN_ROUTE":
        return None
    started = journey_view.get("driver_stage_at")
    pickup = dt(ride["pickup_at"])
    if started:
        leg = (pickup - dt(started)).total_seconds() / 60
        total = min(max(leg, 3), 25) if leg > 0 else DEFAULT_APPROACH_MIN
        left = total - (now - dt(started)).total_seconds() / 60
    else:
        left = (pickup - now).total_seconds() / 60
    return max(1, ceil(left))


def dropoff_eta(ride, now):
    if ride["status"] != "IN_PROGRESS" or not ride.get("started_at"):
        return None
    end = dt(ride["started_at"]) + timedelta(minutes=ride.get("duration_min") or 0)
    return max(1, ceil((end - now).total_seconds() / 60))


class TripLive:
    """Mixed into the market."""

    def _rider_ratings(self, driver):
        """Riders' ratings of one driver, from both stores (demo: on the ride; pilot: _feedback)."""
        out = [r["rider_feedback"]["rating"] for r in self._requests.values()
               if r.get("driver") == driver and r.get("rider_feedback")]
        for row in getattr(self, "_feedback", {}).values():
            ride = self._requests.get(row["ride_id"])
            if row.get("author_role") == "passenger" and ride and ride.get("driver") == driver:
                out.append(row["rating"])
        return out

    def driver_card(self, driver):
        cars = self._cars_of(driver) if hasattr(self, "_cars_of") else []   # seeds the profile car, as GET /vehicles does
        car = next((v["car"] for v in cars if v["active"]), None)
        ratings = self._rider_ratings(driver)
        trips = sum(1 for r in self._requests.values() if r.get("driver") == driver and r["status"] == "COMPLETED")
        card = {"trips_completed": trips,
                "rating": round(sum(ratings) / len(ratings), 1) if len(ratings) >= MIN_RATINGS else None,
                "ratings_count": len(ratings)}
        if car:
            card["vehicle"] = {"make": car["make"], "model": car["model"], "model_year": car["model_year"],
                               "color": car["exterior_color"], "plate": car["plate"], "body": car["body"]}
        return card

    def live_fields(self, ride, journey_view):
        """Arrival estimates. The car's live point (pilot, while the driver shares it) wins over
        the booked-time estimate, so the hero and the map never disagree."""
        now = self.clock()
        out = {}
        eta = pickup_eta(ride, journey_view, now)
        drop = dropoff_eta(ride, now)
        car = self._shared_point(ride) if (eta is not None or drop is not None) and hasattr(self, "_shared_point") else None
        pickup, dropoff = ends_of(ride) if car else (None, None)
        if eta is not None:
            out["pickup_eta_min"] = live_minutes((car["lat"], car["lon"]), pickup) if car and pickup else eta
        if drop is not None:
            out["dropoff_eta_min"] = live_minutes((car["lat"], car["lon"]), dropoff) if car and dropoff else drop
        if car and out:
            out["eta_source"] = "LIVE"
        elif out:
            out["eta_source"] = "SCHEDULE"
        return out

    # Demo-mode ratings (pilot_support.SupportDesk serves these paths on the pilot server).
    def demo_feedback_list(self, uid, role):
        key = "rider_feedback" if role == "passenger" else "driver_feedback"
        return [{**r[key], "ride_id": r["id"]} for r in self._requests.values()
                if r.get(key) and r[key]["author"] == uid]

    def demo_feedback(self, uid, role, rid, body):
        from .community_market import fields, new_id  # defined there; imported late to avoid a cycle
        fields(body, ("request_id", "rating", "tags"))
        r = self._requests.get(rid)
        mine = r and (r["passenger"] == uid if role == "passenger" else r.get("driver") == uid)
        if not mine:
            raise Problem(404, "Ride not found")
        if r["status"] != "COMPLETED":
            raise Problem(409, "Completed ride required")
        rating = integer(body["rating"], 1, 5, "rating")
        tags = body["tags"]
        if (not isinstance(tags, list) or len(tags) > 3 or len(set(tags)) != len(tags)
                or any(not isinstance(t, str) or t not in FEEDBACK_TAGS[role] for t in tags)):
            raise Problem(400, "Choose up to three distinct feedback tags")
        key = "rider_feedback" if role == "passenger" else "driver_feedback"

        def operation():
            if r.get(key):
                raise Problem(409, "You already rated this ride")
            r[key] = {"id": new_id(), "author": uid, "author_role": role, "rating": rating, "tags": list(tags),
                      "created_at": self.clock().isoformat(), "synthetic": True}
            return 201, {k: r[key][k] for k in ("id", "author_role", "rating", "tags", "created_at", "synthetic")} | {"ride_id": rid}
        return self._once(uid, rid, "feedback-submit", body, operation)
