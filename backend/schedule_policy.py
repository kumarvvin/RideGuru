# SPDX-License-Identifier: AGPL-3.0-only
"""Derive a conservative, trusted synthetic schedule policy for private advice.

No client-provided policy, inferred work hours, writes, reservation or production
identity. Refuse speculative multi-ride advice when the supported same-day
work interval, driver availability, selected car or complete commitments are
not known. Existing return and booking rules remain authoritative.
"""
from datetime import datetime, time
from math import ceil
from zoneinfo import ZoneInfo

from .app import Problem, dt
from .community_recovery import start
from .schedule_optimizer import MAX_HORIZON, MAX_NEW, SchedulePolicy

HOUSTON = ZoneInfo("America/Chicago")
MAX_ARCHIVED = 1000


def _int(value, minimum, maximum):
    return type(value) is int and minimum <= value <= maximum


def _unsupported(ride):
    # Matrix is between modeled zone centres, not precise address/stop routes.
    return any(ride.get(k) for k in ("sharing", "pickup_point", "dropoff_point",
                                     "stop_extra_minutes", "stop_extra_miles10",
                                     "wheelchair_accessible", "child_seats"))


def derive_schedule_policy(market, driver, anchor, *, now, ready, deadline):
    """Caller holds existing market transaction/lock; no external I/O.

    Only a driver with explicitly saved work settings qualifies. For now the
    solver covers one Houston local date without blocked intervals; otherwise
    return None and preserve the original advisory. A conservative bounded
    archive scan accounts for completed rides even in test configurations with
    rapid archival. An incomplete history never increases daily capacity.
    """
    try:
        rule = market._businesses.get(driver)
        if not isinstance(rule, dict) or not _int(rule.get("version"), 1, 1000000):
            return None
        if anchor.get("driver") != driver or _unsupported(anchor):
            return None
        if not market._verified(driver):
            return None
        available = market._availability.get(driver, {})
        if available.get("available") is not True or dt(available["until"]) < deadline:
            return None

        begin, end = ready.astimezone(HOUSTON), deadline.astimezone(HOUSTON)
        anchor_at = start(anchor).astimezone(HOUSTON)
        day = begin.date()
        if end.date() != day or anchor_at.date() != day or day.weekday() not in rule["workdays"]:
            return None
        horizon = int((deadline-ready).total_seconds()//60)
        if not 1 <= horizon <= MAX_HORIZON:
            return None
        work_start = datetime.combine(day, time.fromisoformat(rule["start"]), HOUSTON)
        work_end = datetime.combine(day, time.fromisoformat(rule["end"]), HOUSTON)
        # Do not guess at DST transitions/ambiguous local working times.
        if (work_start.utcoffset() != work_end.utcoffset()
                or work_start.utcoffset() != work_start.replace(fold=1).utcoffset()
                or work_end.utcoffset() != work_end.replace(fold=1).utcoffset()
                or not work_start <= anchor_at <= begin < end <= work_end):
            return None
        extra = rule["buffer_minutes"]
        cap = rule["max_rides_per_day"]
        if not _int(extra, 0, 60) or not _int(cap, 1, 20):
            return None
        if any(b["driver"] == driver and dt(b["start"]) < deadline and ready < dt(b["end"])
               for b in market._blocks.values()):
            return None

        # Actual active and completed ride count (including anchor, no exclusion).
        # Refuse unsupported current obligations rather than dropping them.
        rides = market._rides_of(driver)
        fixed = [r for r in rides if r["status"] in ("ASSIGNED", "IN_PROGRESS")]
        if any(r["id"] != anchor["id"] and (
                _unsupported(r) or r["vehicle"] != anchor["vehicle"]
                or r["status"] != "ASSIGNED" or start(r) < ready
                or start(r).astimezone(HOUSTON).date() != day
                or r.get("pickup_change_pending") or r.get("no_show_reported")
            ) for r in fixed):
            return None
        counted = {r["id"] for r in rides if r["status"] in ("ASSIGNED", "IN_PROGRESS", "COMPLETED")
                   and start(r).astimezone(HOUSTON).date() == day}
        archived = market._archived().rides(driver=driver, status="COMPLETED", limit=MAX_ARCHIVED+1)
        if len(archived) > MAX_ARCHIVED:
            return None
        counted.update(r["id"] for r in archived if start(r).astimezone(HOUSTON).date() == day)
        # All fixed rides consume capacity, even if the subsequent solver
        # cannot represent them. A zero remaining cap permits no elective ride.
        remaining = min(MAX_NEW, max(0, cap-len(counted)))

        profile = market._profiles[driver]
        vehicle = profile["vehicle"]
        seats = vehicle["passenger_seats"]
        bags = vehicle["bag_capacity"]
        if not _int(seats, 1, 7) or not _int(bags, 0, 20):
            return None
        cls = anchor["vehicle"]
        if cls not in vehicle["approved_classes"]:
            return None
        by_seats = tuple(vehicle["bags_by_occupied_seats"][str(n)] for n in range(1,seats+1))
        if not all(_int(v, 0, bags) for v in by_seats):
            return None
        # If the pinned car is known, require that same active reviewed car.
        # Read the existing garage without seeding/mutating a profile.
        pinned = (anchor.get("trip_vehicle") or {}).get("vehicle_id")
        if pinned:
            car = market._vehicles.get(pinned, {})
            if car.get("driver") != driver or car.get("active") is not True or car.get("status") != "APPROVED":
                return None
            if vehicle.get("vehicle_id") not in (None, pinned):
                return None
        # Validation must hold through the entire schedule, including road
        # delays modeled by the solver (not just the original anchor pickup).
        probe = {**anchor, "pickup_at":ready.isoformat(),
                 "duration_min":ceil((deadline-ready).total_seconds()/60)}
        if not market._eligible(driver, probe):
            return None
        # Ready is the existing planner's airport arrival + turnaround.
        # The additional driver-specific buffer is handled on solver arcs.
        return SchedulePolicy(0,horizon,remaining,cls,seats,by_seats,extra_buffer_min=extra)
    except (Problem, KeyError, TypeError, ValueError, AttributeError, OverflowError):
        return None
