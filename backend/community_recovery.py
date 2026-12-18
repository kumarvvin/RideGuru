# SPDX-License-Identifier: AGPL-3.0-only
"""Pure, synthetic itinerary feasibility. Not live routing or operating policy."""
from datetime import timedelta
from .app import dt
from .pricing import ROUTES
from .city_routes import estimate

TURNAROUND_MIN = 20
NO_SHOW_GRACE_MIN = 15  # simulation only; not a fee policy
ACTIVE = {"ASSIGNED", "IN_PROGRESS"}
OPEN = {"REQUESTED", "RECOVERY_PENDING"}

def start(ride):
    return dt(ride.get("started_at") or ride["pickup_at"])

def travel_end(ride, now):
    if ride["status"]=="COMPLETED":
        return dt(ride["completed_at"])
    end = start(ride) + timedelta(minutes=ride["duration_min"])
    reported = ride.get("estimated_end_at")
    if reported:
        end = max(end, dt(reported))
    # A running ride with a stale estimate is NOT treated as finished.
    if ride["status"] == "IN_PROGRESS":
        end = max(end, now)
    return end

def location(ride, end=False):
    if ride["direction"] == "CITY":
        return ("ZONE", ride["destination_zone"] if end else ride["zone"])
    airport_side = (ride["direction"] == "TO_AIRPORT") == end
    return ("AIRPORT", ride["airport"]) if airport_side else ("ZONE", ride["zone"])

def reposition_minutes(a, b):
    """Conservative local approximation; cross-airport unknown -> infeasible."""
    x, y = location(a, True), location(b)
    if x == y:
        return TURNAROUND_MIN
    if "CITY" in (a["direction"], b["direction"]):
        if x[0] == y[0] == "ZONE":
            return TURNAROUND_MIN + estimate(x[1], y[1])[1]
        airport, zone = (x[1], y[1]) if x[0] == "AIRPORT" else (y[1], x[1])
        leg = ROUTES[airport].get(zone)
        return TURNAROUND_MIN + leg[1] if leg else None
    if a["airport"] != b["airport"]:
        return None
    # No zone-to-zone matrix: use a conservative via-airport approximation.
    table = ROUTES[a["airport"]]
    minutes = sum(table[z[1]][1] for z in (x,y) if z[0] == "ZONE")
    return TURNAROUND_MIN + minutes

def conflicts(rides, now):
    ordered = sorted(rides, key=lambda r: (start(r), r["id"]))
    found = []
    for a,b in zip(ordered,ordered[1:]):
        reposition = reposition_minutes(a,b)
        uncertainty=("ROUTE_UNKNOWN" if reposition is None else
                     "ETA_STALE" if a["status"]=="IN_PROGRESS" and travel_end(a,now)<=now else
                     "PICKUP_OVERDUE" if a["status"]=="ASSIGNED" and start(a)<now else None)
        earliest = None if uncertainty else travel_end(a,now)+timedelta(minutes=reposition)
        if earliest is None or earliest > start(b):
            found.append({"earlier_id":a["id"],"later_id":b["id"],
                          "earliest_next_pickup":earliest.isoformat() if earliest else None,
                          "reason":uncertainty or "TIME_CONFLICT"})
    return found
