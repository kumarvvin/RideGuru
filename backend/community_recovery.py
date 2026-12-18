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

def connections(rides, now):
    # A late actual start can fall after another scheduled pickup. An active
    # trip must still finish first. Completed legs constrain the first pickup.
    order = {"COMPLETED": 0, "IN_PROGRESS": 1, "ASSIGNED": 2}
    ordered = sorted(rides, key=lambda r: (order.get(r["status"], 2), start(r), r["id"]))
    for a,b in zip(ordered,ordered[1:]):
        reposition = reposition_minutes(a,b)
        end = travel_end(a, now)
        uncertainty=("ROUTE_UNKNOWN" if reposition is None else
                     "ETA_STALE" if a["status"]=="IN_PROGRESS" and end<=now else
                     "PICKUP_OVERDUE" if a["status"]=="ASSIGNED" and start(a)<now else None)
        earliest = None if uncertainty else end+timedelta(minutes=reposition)
        yield a,b,earliest,uncertainty,reposition


def conflicts(rides, now):
    return [{"earlier_id":a["id"],"later_id":b["id"],
             "earliest_next_pickup":earliest.isoformat() if earliest else None,
             "reason":uncertainty or "TIME_CONFLICT"}
            for a,b,earliest,uncertainty,_ in connections(rides,now)
            if earliest is None or earliest > start(b)]


def driver_guidance(rides, now):
    """Private, derived projection. Never include another booking or rider ID."""
    result = {}
    for a,b,earliest,uncertainty,reposition in connections(rides,now):
        if b["status"] != "ASSIGNED":
            continue
        margin = int((start(b)-earliest).total_seconds() // 60) if earliest else None
        if uncertainty or b.get("pickup_change_pending") or a.get("pickup_change_pending"):
            advice = "REVIEW"
        elif margin < 0:
            advice = "RECOVER_NEXT" if start(b)>now else "REVIEW"
        else:
            advice = "FITS"
        result[b["id"]] = {
            "advice": advice, "margin_min": margin, "transfer_min": reposition,
            "earliest_pickup": earliest.isoformat() if earliest else None,
            "reason": uncertainty or ("PICKUP_CHANGE" if advice=="REVIEW" and start(b)>now else None),
        }
    return result


def connection_label(rides, candidate, window_start):
    """Coarse invitation hint. Do not expose minute-level pickup or GPS."""
    previous = [r for r in rides if start(r) < window_start]
    if not previous or any(start(r) < window_start + timedelta(hours=1) and
                           start(r) >= window_start for r in rides):
        return None
    last = max(previous, key=start)
    if location(last, True) != location(candidate):
        return None
    return "RETURN" if location(last) == location(candidate, True) else "SAME_AREA"
