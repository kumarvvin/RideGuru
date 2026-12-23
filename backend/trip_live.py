# SPDX-License-Identifier: AGPL-3.0-only
"""What a rider sees while a ride happens: the driver and car, arrival estimates, ratings.

- Driver card: the driver's active garage car (make, model, year, colour, plate), their
  completed trips, and their rider rating once at least MIN_RATINGS riders rated them.
  Synthetic data only; the plate is the test plate on the garage record.
- Arrival estimates: minutes until the driver reaches the pickup (en route) and until
  drop-off (in the car). Estimates from the booked times and the trip's own duration,
  labelled as estimates; live GPS refines the map in pilot mode.
- The car on the map: the pilot shows the driver's shared live point. The demo server has no
  phones, so it moves a simulated car (marked SIMULATED) toward the pickup and then along
  the route, matching the arrival estimate.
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
RIDER_READY_STATES = ("COMING_OUT", "AT_CAR")
ON_TIME_MIN = 5     # picked up within five minutes of the booked time
MPH = 28            # the same planning speed and road factor as the map's estimate (web: estimateTo)
ROAD_FACTOR = 1.3


def miles_between(p, q):
    x = sin(radians(q[0] - p[0]) / 2) ** 2 + cos(radians(p[0])) * cos(radians(q[0])) * sin(radians(q[1] - p[1]) / 2) ** 2
    return 3958.8 * 2 * asin(sqrt(x))


def along(line, f):
    """The point a fraction f (0..1) of the way along a polyline of [lat, lon]."""
    legs = [miles_between(p, q) for p, q in zip(line, line[1:])]
    goal, total = f * sum(legs), 0.0
    for (p, q), d in zip(zip(line, line[1:]), legs):
        if d and total + d >= goal:
            t = (goal - total) / d
            return [p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t]
        total += d
    return list(line[-1])


def approach_start(pickup, dropoff, minutes):
    """Where a simulated driver starts: about `minutes` of driving away, off to one side of the trip."""
    miles = minutes * MPH / 60 / ROAD_FACTOR
    dlat, dlon = dropoff[0] - pickup[0], dropoff[1] - pickup[1]
    size = sqrt(dlat ** 2 + dlon ** 2) or 1
    # 69 miles to a degree of latitude; turn the trip's direction a quarter turn.
    return [pickup[0] - dlon / size * miles / 69, pickup[1] + dlat / size * miles / 69 / cos(radians(pickup[0]))]


def invoice_number(ride):
    """A stable, readable invoice number: RG-<completion date>-<start of the ride id>."""
    return "RG-" + dt(ride["completed_at"]).strftime("%Y%m%d") + "-" + ride["id"][:8].upper()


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


LATE_GRACE_MIN = 5   # past the estimate by more than this, with no live point: say "running late", not "1 min"


def approach_left(ride, journey_view, now):
    """Minutes left on the booked-time estimate of the driver's approach (negative once overdue),
    or None when the driver isn't on the way."""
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
    return left


def pickup_eta(ride, journey_view, now):
    """Minutes until the driver reaches the pickup, or None when that isn't meaningful,
    including when the estimate ran out more than LATE_GRACE_MIN ago."""
    left = approach_left(ride, journey_view, now)
    if left is None or left < -LATE_GRACE_MIN:
        return None
    return max(1, ceil(left))


def dropoff_eta(ride, now):
    if ride["status"] != "IN_PROGRESS" or not ride.get("started_at"):
        return None
    end = dt(ride["started_at"]) + timedelta(minutes=ride.get("duration_min") or 0)
    return max(1, ceil((end - now).total_seconds() / 60))


class TripLive:
    """Mixed into the market."""

    SIMULATE_CAR = True   # demo server only; the pilot shows real shared points

    def _route_line(self, ride, pickup, dropoff):
        from .road_routing import shape
        line = shape({"lat": pickup[0], "lon": pickup[1]}, {"lat": dropoff[0], "lon": dropoff[1]})
        return line if line and len(line) >= 2 else [pickup, dropoff]

    def simulated_car(self, ride, journey_view, now):
        """[lat, lon] of the demo car, or None when there's nothing to show."""
        stage = journey_view.get("driver_stage")
        pickup, dropoff = ends_of(ride)
        if not pickup or not dropoff:
            return None
        if ride["status"] == "ASSIGNED" and stage == "ARRIVED":
            return pickup
        if ride["status"] == "ASSIGNED" and stage == "EN_ROUTE" and journey_view.get("driver_stage_at"):
            started = dt(journey_view["driver_stage_at"])
            leg = (dt(ride["pickup_at"]) - started).total_seconds() / 60
            leg = min(max(leg, 3), 25) if leg > 0 else DEFAULT_APPROACH_MIN
            f = min(max((now - started).total_seconds() / 60 / leg, 0), 0.97)
            start = approach_start(pickup, dropoff, leg)
            return [start[0] + (pickup[0] - start[0]) * f, start[1] + (pickup[1] - start[1]) * f, start]
        if ride["status"] == "IN_PROGRESS" and ride.get("started_at"):
            total = max(ride.get("duration_min") or 1, 1)
            f = min(max((now - dt(ride["started_at"])).total_seconds() / 60 / total, 0), 0.98)
            return along(self._route_line(ride, pickup, dropoff), f)
        return None

    def _rider_ratings(self, driver):
        """Riders' ratings of one driver, from both stores (demo: on the ride; pilot: _feedback)."""
        out = [r["rider_feedback"]["rating"] for r in self._requests.values()
               if r.get("driver") == driver and r.get("rider_feedback")]
        for row in getattr(self, "_feedback", {}).values():
            ride = self._requests.get(row["ride_id"])
            if row.get("author_role") == "passenger" and ride and ride.get("driver") == driver:
                out.append(row["rating"])
        return out

    def _car_now(self, driver):
        """The driver's active car as the rider sees it, or None."""
        cars = self._cars_of(driver) if hasattr(self, "_cars_of") else []   # seeds the profile car, as GET /vehicles does
        v = next((v for v in cars if v["active"]), None)
        if not v:
            return None
        car = v["car"]
        return {"vehicle_id": v["id"], "make": car["make"], "model": car["model"], "model_year": car["model_year"],
                "color": car["exterior_color"], "plate": car["plate"], "body": car["body"]}

    def _pin_trip_car(self, ride):
        """At assignment: keep the car this driver is bringing, so the trip's record never changes
        when they later switch, update or retire a car (#111). A replacement driver gets a new one."""
        car = self._car_now(ride["driver"])
        ride.pop("trip_vehicle", None)
        if car:
            ride["trip_vehicle"] = {**car, "driver": ride["driver"], "at": self.clock().isoformat()}

    def driver_card(self, driver, ride=None):
        pinned = (ride or {}).get("trip_vehicle")
        if pinned and pinned.get("driver") == driver:
            shown = {k: pinned[k] for k in ("make", "model", "model_year", "color", "plate", "body")}
        elif ride is not None and ride.get("status") == "COMPLETED":
            shown = None   # an older trip with no record of its car: never substitute today's car
        else:
            shown = {k: v for k, v in (self._car_now(driver) or {}).items() if k != "vehicle_id"} or None
        ratings = self._rider_ratings(driver)
        trips = sum(1 for r in self._requests.values() if r.get("driver") == driver and r["status"] == "COMPLETED")
        card = {"trips_completed": trips,
                "rating": round(sum(ratings) / len(ratings), 1) if len(ratings) >= MIN_RATINGS else None,
                "ratings_count": len(ratings)}
        if shown:
            card["vehicle"] = shown
        elif ride is not None and ride.get("status") == "COMPLETED":
            card["vehicle_unavailable"] = True
        return card

    def live_fields(self, ride, journey_view):
        """Arrival estimates. The car's live point (pilot, while the driver shares it) wins over
        the booked-time estimate, so the hero and the map never disagree."""
        now = self.clock()
        out = {}
        eta = pickup_eta(ride, journey_view, now)
        left = approach_left(ride, journey_view, now)
        late = left is not None and left < -LATE_GRACE_MIN
        drop = dropoff_eta(ride, now)
        car = self._shared_point(ride) if (eta is not None or late or drop is not None) and hasattr(self, "_shared_point") else None
        if late and car:
            eta = 1   # a fresh live point brings the estimate back
        elif late:
            out["pickup_eta_status"] = "DELAYED"
        pickup, dropoff = ends_of(ride) if car else (None, None)
        if eta is not None:
            out["pickup_eta_min"] = live_minutes((car["lat"], car["lon"]), pickup) if car and pickup else eta
        if drop is not None:
            out["dropoff_eta_min"] = live_minutes((car["lat"], car["lon"]), dropoff) if car and dropoff else drop
        if car and ("pickup_eta_min" in out or "dropoff_eta_min" in out):
            out["eta_source"] = "LIVE"
        elif "pickup_eta_min" in out or "dropoff_eta_min" in out:
            out["eta_source"] = "SCHEDULE"
        if not car and self.SIMULATE_CAR:
            point = self.simulated_car(ride, journey_view, now)
            if point:
                out["car_point"] = {"lat": round(point[0], 5), "lon": round(point[1], 5), "source": "SIMULATED"}
                if len(point) == 3:   # on the way: where the simulated drive began, so the map can hold its zoom
                    out["car_point"]["from"] = {"lat": round(point[2][0], 5), "lon": round(point[2][1], 5)}
        summary = self.journey_summary(ride)
        if summary:
            out["journey"] = summary
        if ride["status"] == "ASSIGNED" and ride.get("rider_ready") and ride["rider_ready"].get("driver", ride.get("driver")) == ride.get("driver"):
            out["rider_ready"] = {k: v for k, v in ride["rider_ready"].items() if k != "driver"}
        # In the signed-in pilot the underway UI retains status and safety
        # tracking, not a second route display. The quick demo still animates.
        from .navigation_policy import map_budget
        if map_budget(ride["status"]).route_refresh or (
                self.SIMULATE_CAR and ride["status"] == "IN_PROGRESS"):
            pickup, dropoff = ends_of(ride)
            if pickup and dropoff:
                from .road_routing import shape
                line = shape({"lat": pickup[0], "lon": pickup[1]}, {"lat": dropoff[0], "lon": dropoff[1]})
                if line:
                    out["route_shape"] = line
        return out

    def rider_ready(self, uid, rid, body):
        """The rider confirms they've seen the driver's arrival and are coming out (or are at the car).
        Tells the driver; it doesn't start the ride: the driver still needs the rider's PIN."""
        from .community_market import fields
        fields(body, ("request_id", "state"))
        r = self._requests.get(rid)
        if not r or r["passenger"] != uid:
            raise Problem(404, "Ride not found")
        if body["state"] not in RIDER_READY_STATES:
            raise Problem(400, "state must be COMING_OUT or AT_CAR")
        view = self._request_view(r)
        if r["status"] != "ASSIGNED" or view.get("driver_stage") != "ARRIVED":
            raise Problem(409, "Your driver hasn't arrived yet")

        def operation():
            # Tied to this driver: a replacement driver starts with no readiness from the last one.
            r["rider_ready"] = {"state": body["state"], "at": self.clock().isoformat(), "driver": r["driver"]}
            self._event("RIDER_READY", rid, uid)
            return 200, {"ride_id": rid, "state": body["state"], "at": r["rider_ready"]["at"]}
        return self._once(uid, rid, "rider-ready", body, operation)

    def journey_summary(self, ride):
        """What actually happened, for the trip-complete card and the invoice."""
        if ride["status"] != "COMPLETED" or not ride.get("started_at") or not ride.get("completed_at"):
            return None
        start, end = dt(ride["started_at"]), dt(ride["completed_at"])
        late = (start - dt(ride["pickup_at"])).total_seconds() / 60
        return {"picked_up_at": ride["started_at"], "dropped_off_at": ride["completed_at"],
                "ride_minutes": max(1, round((end - start).total_seconds() / 60)),
                "booked_minutes": ride.get("duration_min"), "distance_miles10": ride.get("distance_miles10"),
                "pickup_on_time": late <= ON_TIME_MIN,
                "invoice_number": invoice_number(ride)}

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
