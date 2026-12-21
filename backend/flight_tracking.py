# SPDX-License-Identifier: AGPL-3.0-only
"""Flight tracking for airport pickups (quick demo).

The rider gives the flight at booking. RideGuru looks it up, sets the pickup to the
flight's gate arrival plus walking time, and keeps checking it. A flight that is late by
15 minutes or more moves the pickup and tells the driver; a move that clashes with the
driver's next ride is flagged so the driver can release one of them. Early arrivals are
not moved earlier. A cancelled or diverted flight puts the ride on hold: no no-show, free
cancellation, and the rider can give the new flight.

Flight data goes through one provider interface. The quick demo uses a simulated
provider with synthetic test flights (airline code RG), never real airline data. RG
flight numbers work like this: the hundreds digit is how many hours from booking the
flight arrives (RG 1xx = in about 1 hour), and the last digit is what happens:
0-4 on time, 5 a few minutes late, 6 an hour late, 7 two and a half hours late,
8 cancelled, 9 25 minutes early.
"""
import re
from copy import deepcopy
from datetime import date, timedelta
from zoneinfo import ZoneInfo

from . import airport_guide
from .app import Problem, dt
from .community_market import fields, get_enum

HOUSTON = ZoneInfo("America/Chicago")
WALK_DOMESTIC, WALK_INTERNATIONAL = 20, 60
MOVE_AT = timedelta(minutes=15)
# When to ask the flight service again. Flight times rarely change by the minute, and real
# services charge per lookup: from 3 hours before landing, every 30 minutes; every 15 minutes
# in the last hour (the driver is leaving); stop at the gate, on cancellation, or 3 hours late.
CHECK_FROM = timedelta(hours=3)
CHECK_EVERY = timedelta(minutes=30)
CHECK_LAST_HOUR = timedelta(minutes=15)
STOP_AFTER = timedelta(hours=3)


def next_flight_check(f, now):
    """ISO time of the next lookup for this flight, or None when tracking is done."""
    if f["status"] in ("AT_GATE", "CANCELLED", "DIVERTED"):
        return None
    arrival = dt(f["estimated_arrival"])
    if now > arrival + STOP_AFTER:
        return None
    if arrival - now > CHECK_FROM:
        return (arrival - CHECK_FROM).isoformat()
    return (now + (CHECK_EVERY if arrival - now > timedelta(hours=1) else CHECK_LAST_HOUR)).isoformat()
REVEAL = timedelta(hours=4)   # simulated delays are known about 4 hours before arrival
BLOCK = timedelta(hours=3)    # simulated flight time
GATE = timedelta(minutes=10)  # landing to gate
OUTCOMES = {5: 10, 6: 60, 7: 150, 9: -25}
TRACKED = ("REQUESTED", "RECOVERY_PENDING", "ASSIGNED")


class SimulatedFlights:
    """Synthetic test flights only (airline RG). A real provider adapter has the same two calls."""
    name = "simulated"

    def lookup(self, airline, number, day, airport, now):
        if airline != "RG":
            raise Problem(409, "Test mode has no real flight data. Use a test flight like RG 106 (airline RG).")
        n = int(number)
        if day not in (now.astimezone(HOUSTON).date(), now.astimezone(HOUSTON).date() + timedelta(days=1)) and n // 100 < 24:
            raise Problem(400, "Test flights fly today or tomorrow")
        base = now.replace(second=0, microsecond=0) + timedelta(minutes=5 - now.minute % 5, hours=n // 100)
        if day > now.astimezone(HOUSTON).date() and base.astimezone(HOUSTON).date() < day:
            base += timedelta(days=1)
        return {"airline": airline, "number": str(n), "date": day.isoformat(), "airport": airport,
                "terminal": "C" if airport == "IAH" else "Main", "scheduled_arrival": base.isoformat(),
                "provider": self.name}

    def status(self, flight, now):
        """(status, estimated gate arrival) at time now."""
        base = dt(flight["scheduled_arrival"])
        last = int(flight["number"]) % 10
        known = now >= base - REVEAL
        if last == 8 and known:
            return "CANCELLED", base
        est = base + timedelta(minutes=OUTCOMES.get(last, 0)) if known else base
        if now < est - BLOCK:
            state = "DELAYED" if est > base + timedelta(minutes=14) else "EARLY" if est < base else "SCHEDULED"
        elif now < est - GATE:
            state = "DELAYED" if est > base + timedelta(minutes=14) else "IN_AIR"
        elif now < est:
            state = "LANDED"
        else:
            state = "AT_GATE"
        return state, est


class FlightTracking:
    FLIGHT_TRACKING = True
    FLIGHT_PROVIDER = SimulatedFlights()

    def _flight_input(self, value):
        if not isinstance(value, dict) or set(value) - {"airline", "number", "date", "international"} or not {"airline", "number", "date"} <= set(value):
            raise Problem(400, "flight needs airline, number and date (and optional international)")
        airline = value["airline"].strip().upper() if isinstance(value["airline"], str) else ""
        number = value["number"].strip() if isinstance(value["number"], str) else ""
        if not re.fullmatch(r"[A-Z0-9]{2}", airline) or not re.fullmatch(r"\d{1,4}", number):
            raise Problem(400, "Flight is two letters and a number, like RG 106")
        try:
            day = date.fromisoformat(value["date"])
        except (TypeError, ValueError):
            raise Problem(400, "Flight date must be YYYY-MM-DD")
        international = value.get("international", False)
        if type(international) is not bool:
            raise Problem(400, "international must be true or false")
        return airline, number, day, international

    def flight_lookup(self, body):
        fields(body, ("airline", "number", "date", "airport", "international"))
        airline, number, day, international = self._flight_input({k: body[k] for k in ("airline", "number", "date", "international")})
        airport = get_enum(body["airport"], ("IAH", "HOU"), "airport")
        found = self.FLIGHT_PROVIDER.lookup(airline, number, day, airport, self.clock())
        walk = WALK_INTERNATIONAL if international else WALK_DOMESTIC
        state, est = self.FLIGHT_PROVIDER.status(found, self.clock())
        return {**found, "international": international, "walk_minutes": walk, "status": state,
                "estimated_arrival": est.isoformat(),
                "guide": airport_guide.guide(airport, found["terminal"], international, walk),
                "suggested_pickup_at": (max(est, dt(found["scheduled_arrival"])) + timedelta(minutes=walk)).isoformat()}

    def _attach_flight(self, ride_details, value, airport, direction, pickup):
        """Called by create(): store a looked-up flight on the ride."""
        airline, number, day, international = self._flight_input(value)
        found = self.FLIGHT_PROVIDER.lookup(airline, number, day, airport, self.clock())
        walk = WALK_INTERNATIONAL if international else WALK_DOMESTIC
        if self.FLIGHT_PROVIDER.status(found, self.clock())[0] in ("CANCELLED", "DIVERTED"):
            raise Problem(409, "That flight is cancelled. Book with your new flight.")
        ready = dt(found["scheduled_arrival"]) + timedelta(minutes=walk)
        if direction == "FROM_AIRPORT" and pickup < ready - timedelta(minutes=1):
            raise Problem(400, "Pickup is before the flight lands and the rider walks out; choose " +
                          ready.astimezone(HOUSTON).strftime("%I:%M %p").lstrip("0") + " or later")
        ride_details["flight"] = {**found, "international": international, "walk_minutes": walk,
                                  "status": "SCHEDULED", "estimated_arrival": found["scheduled_arrival"],
                                  "checked_at": self.clock().isoformat(), "tracked": direction == "FROM_AIRPORT",
                                  # first tracking check: now if it lands within 3 hours, else 3 hours before
                                  "next_check_at": max(self.clock(), dt(found["scheduled_arrival"]) - CHECK_FROM).isoformat()}

    def _flight_view(self, ride):
        f = ride.get("flight")
        if not f:
            return None
        view = {k: f[k] for k in ("airline", "number", "date", "airport", "terminal", "scheduled_arrival", "estimated_arrival",
                                  "status", "walk_minutes", "international", "checked_at", "tracked")}
        view["ready_at"] = (dt(f["estimated_arrival"]) + timedelta(minutes=f["walk_minutes"])).isoformat()
        view["guide"] = airport_guide.guide(f["airport"], f["terminal"], f["international"], f["walk_minutes"])
        for k in ("early_ready_at", "moved_from", "clash"):
            if f.get(k):
                view[k] = f[k]
        return view

    def _tracked_flight_hold(self, rid):
        r = self._requests.get(rid)
        f = r and r.get("flight")
        if not f or not f["tracked"]:
            return False
        if f["status"] in ("CANCELLED", "DIVERTED"):
            return True
        # No no-show before the rider can be at the curb.
        ready = dt(f["estimated_arrival"]) + timedelta(minutes=f["walk_minutes"])
        return f["status"] not in ("LANDED", "AT_GATE") or self.clock() < ready

    def track_flights(self):
        now = self.clock()
        for r in self._requests.values():
            f = r.get("flight")
            if not f or not f["tracked"] or r["status"] not in TRACKED:
                continue
            due = f.get("next_check_at", now.isoformat())
            if due is None or now < dt(due):
                continue   # not time to ask the flight service yet (or tracking finished)
            state, est = self.FLIGHT_PROVIDER.status(f, now)
            changed = state != f["status"] or est.isoformat() != f["estimated_arrival"]
            f.update(status=state, estimated_arrival=est.isoformat(), checked_at=now.isoformat())
            f["next_check_at"] = next_flight_check(f, now)
            if not changed:
                continue
            self._event("FLIGHT_STATUS_" + state, r["id"], "FLIGHT_TRACKER")
            if state == "CANCELLED":
                continue
            ready = est + timedelta(minutes=f["walk_minutes"])
            committed = dt(r.get("confirmed_pickup_at") or r["pickup_at"])
            if ready >= dt(r["pickup_at"]) + MOVE_AT:
                self._move_for_flight(r, ready)
            elif ready < committed:
                f["early_ready_at"] = ready.isoformat()  # advisory only; never moved earlier

    def _move_for_flight(self, r, ready):
        f = r["flight"]
        f["moved_from"] = f.get("moved_from") or r["pickup_at"]
        r.update(pickup_at=ready.isoformat(), version=r["version"] + 1)
        r.pop("coordination_reset_requested", None)
        r["flight_ready_at"] = ready.isoformat()
        if r["status"] == "ASSIGNED":
            r["pickup_change_pending"] = r["pickup_at"] != r.get("confirmed_pickup_at")
            if r["pickup_change_pending"]:
                self._reset_pickup_coordination(r)
            from .community_recovery import conflicts
            clash = conflicts(self._itinerary(r["driver"]), self.clock())
            f["clash"] = bool(clash)
            self._recheck(r["driver"])
        else:
            self._close_market(r["id"])
            self._invite(r)
            self._refresh_recovery(r)
        self._event("FLIGHT_PICKUP_MOVED", r["id"], "FLIGHT_TRACKER")

    def change_flight(self, uid, rid, body):
        """The rider gives the new flight after a cancellation or a rebooking."""
        def operation(r):
            if r["passenger"] != uid:
                raise Problem(404, "Ride not found")
            if r["status"] not in TRACKED or r["direction"] != "FROM_AIRPORT":
                raise Problem(409, "Only an unstarted airport pickup can change its flight")
            details = {}
            self._attach_flight(details, body["flight"], r["airport"], "TO_AIRPORT", self.clock())
            f = details["flight"]
            f["tracked"] = True
            ready = dt(f["scheduled_arrival"]) + timedelta(minutes=f["walk_minutes"])
            r["flight"] = f
            if ready.isoformat() != r["pickup_at"]:
                self._move_for_flight(r, max(ready, self.clock() + timedelta(minutes=5)))
            self.track_flights()
            self._event("FLIGHT_CHANGED", rid, uid)
            return self._receipt(r)
        return self._mutate(uid, rid, "flight-change", body, ("flight",), operation)
