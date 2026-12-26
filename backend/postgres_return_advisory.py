# SPDX-License-Identifier: AGPL-3.0-only
"""Protected PostgreSQL two-way and partial-return advisory (#236).

Adapts the driver's own authorized PostgreSQL itinerary and live, eligible versioned invitations to
the existing deterministic return planner (`community_return.plan`) and, when enabled, its optional
OR-Tools check. It is advice only:

- one READ ONLY snapshot; no database or Redis write, no presence, offer, price, discount, booking
  or assignment change;
- the driver acts through the unchanged canonical offer path, by explicit choice;
- fixed bookings and compliance come first: a held or conflicting commitment, an unsupported route,
  a compliance hold or a stale anchor gives a bounded review/unavailable result, never a suggestion;
- unassigned requests are shown with the same coarse pickup hour as invitations, and the advice
  carries no rider identity or another driver's data.
"""
from datetime import timedelta
from math import ceil
import os
from zoneinfo import ZoneInfo

from .community_recovery import conflicts
from . import community_return
from .city_routes import estimate
from .pricing import ROUTES
from .postgres_console_reads import PostgresConsoleReads
from .postgres_reservations import PostgresReservations, ReservationError, bounded, identifier
from .return_routing import modeled

AIRPORTS = ("IAH", "HOU")
HOUSTON = ZoneInfo("America/Chicago")
STATUS = {"RESERVED_TEST": "ASSIGNED", "ASSIGNED_TEST": "ASSIGNED", "ARRIVED_TEST": "ASSIGNED",
          "IN_PROGRESS_TEST": "IN_PROGRESS", "COMPLETED_TEST": "COMPLETED"}
ANCHOR_RECENT = timedelta(hours=2)        # a completed anchor only while the driver may still be at the airport
MAX_CANDIDATES = 32
# Option fields returned to the driver. Everything else the planner computes stays server-side.
OPTION_FIELDS = (
    "kind", "certainty", "feasible", "dropoff_zone", "arrive_by", "wait_min_range",
    "pickup_window_start", "pickup_window_end", "projected_driver_fare_cents", "projected_driver_payout_cents",
    "projected_vehicle_cost_cents", "projected_return_net_cents", "projected_return_net_hourly_cents",
    "projected_value_cents", "incremental_net_cents", "incremental_value_cents", "incremental_target_payout_cents",
    "paid_miles10", "empty_miles10", "empty_miles_converted10", "additional_physical_miles10",
    "total_return_minutes", "expires_at")


def _leg(pickup, dropoff):
    """(direction, airport, zone, destination_zone, miles10, minutes) on the supported catalog, or None."""
    if pickup is None or dropoff is None or pickup == dropoff:
        return None
    if pickup in AIRPORTS and dropoff in AIRPORTS:
        return None
    if dropoff in AIRPORTS:
        leg = ROUTES[dropoff].get(pickup)
        return leg and ("TO_AIRPORT", dropoff, pickup, None, *leg)
    if pickup in AIRPORTS:
        leg = ROUTES[pickup].get(dropoff)
        return leg and ("FROM_AIRPORT", pickup, dropoff, None, *leg)
    try:
        miles, minutes = estimate(pickup, dropoff)
    except ValueError:
        return None
    return "CITY", None, pickup, dropoff, miles, minutes


def _ride(row, vehicle):
    """A PostgreSQL ride in the planner's ride shape, or None if its route isn't supported."""
    rid, status, start, seats, pickup, dropoff, fare, own_vehicle, started, completed = row
    leg = _leg(pickup, dropoff)
    if leg is None:
        return None
    direction, airport, zone, destination_zone, miles, minutes = leg
    ride = {"id": str(rid), "status": STATUS.get(status, status), "direction": direction, "zone": zone,
            "pickup_at": start.isoformat(), "duration_min": minutes, "distance_miles10": miles, "seats": seats,
            "bags": 0, "vehicle": str(own_vehicle or vehicle),
            "locked_pricing": {"driver_payout_cents": fare or 0, "driver_fare_cents": fare or 0}}
    if airport:
        ride["airport"] = airport
    if destination_zone:
        ride["destination_zone"] = destination_zone
    if started:
        ride["started_at"] = started.isoformat()
    if completed:
        ride["completed_at"] = completed.isoformat()
    return ride


def _review(decision, reason, notice, **extra):
    return {"decision": decision, "reason": reason, "recommended": None, "options": [], "bookable": False,
            "synthetic": True, "notice": notice, **extra}


class PostgresReturnAdvisory:
    def __init__(self, connect, schema):
        self._db = PostgresReservations(connect, schema)

    def advise(self, token, anchor, destination, deadline_minutes, max_wait_minutes, cost_cents_per_mile,
               time_cents_per_hour, min_value_cents, hypothetical_fare_cents, at_airport):
        anchor = identifier(anchor)
        if destination not in {z for a in AIRPORTS for z in ROUTES[a]}:
            raise ReservationError("INVALID_DESTINATION")
        deadline_minutes = bounded(deadline_minutes, 30, 720)
        max_wait = bounded(max_wait_minutes, 0, 180)
        cost_rate = bounded(cost_cents_per_mile, 0, 300)
        time_rate = bounded(time_cents_per_hour, 0, 30000)
        min_value = bounded(min_value_cents, 0, 100000)
        hypothetical = bounded(hypothetical_fare_cents, 0, 100000)
        if type(at_airport) is not bool:
            raise ReservationError("INVALID_FIELDS")
        with self._db.transaction() as cur:
            cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            # Non-locking session check (a share lock isn't allowed in a READ ONLY transaction).
            driver = PostgresConsoleReads._driver_session(cur, token)
            cur.execute("SELECT clock_timestamp()")
            now = cur.fetchone()[0]
            return self._advise(cur, driver, now, anchor, destination, now + timedelta(minutes=deadline_minutes),
                                max_wait, cost_rate, time_rate, min_value, hypothetical, at_airport)

    # The driver's own rides: held now, or the recent completed anchor. Never another driver's.
    _OWN = """SELECT r.id, CASE WHEN h.status = 'COMPLETED_TEST' THEN 'COMPLETED_TEST' ELSE r.status END, r.window_start, r.seats, c.pickup_catalog, t.dropoff_catalog, h.fare_cents,
                     a.vehicle_id, s.started_at, tc.completed_at
              FROM reservation h JOIN ride r ON r.id = h.ride_id
              LEFT JOIN synthetic_dispatch_context c ON c.ride_id = r.id
              LEFT JOIN fixture_ride_itinerary t ON t.ride_id = r.id
              LEFT JOIN synthetic_assignment_snapshot a ON a.reservation_id = h.id
              LEFT JOIN trip_start s ON s.reservation_id = h.id
              LEFT JOIN trip_completion tc ON tc.reservation_id = h.id
              WHERE h.driver_id = %s AND (h.status = 'HELD_TEST' OR (h.status = 'COMPLETED_TEST' AND r.id = %s))
              ORDER BY r.window_start, r.id LIMIT 64"""

    def _advise(self, cur, driver, now, anchor_id, destination, deadline, max_wait, cost_rate, time_rate,
                min_value, hypothetical, at_airport):
        cur.execute(self._OWN, (driver, anchor_id))
        rows = cur.fetchall()
        anchor_row = next((r for r in rows if str(r[0]) == anchor_id), None)
        if anchor_row is None:
            raise ReservationError("NOT_FOUND")       # not the caller's ride, or no longer held/completed
        if anchor_row[5] not in AIRPORTS:
            return _review("UNAVAILABLE", "ANCHOR_NOT_TO_AIRPORT",
                           "Return advice is for a ride that ends at IAH or HOU.")
        if anchor_row[1] == "RESERVED_TEST" or anchor_row[7] is None:
            return _review("UNAVAILABLE", "VEHICLE_NOT_CONFIRMED", "Confirm the vehicle for this ride first.")
        if anchor_row[1] == "COMPLETED_TEST":
            if anchor_row[9] is None or anchor_row[9] < now - ANCHOR_RECENT:
                return _review("UNAVAILABLE", "ANCHOR_STALE", "This ride finished too long ago for return advice.")
            if not at_airport:
                return _review("UNAVAILABLE", "AIRPORT_PRESENCE_REQUIRED",
                               "Confirm you are still at the airport. Nothing tracks your location.")
        vehicle = anchor_row[7]
        cur.execute("""SELECT d.eligible AND d.verified_until > %s, v.ready AND v.verified_until > %s,
                              driver_dispatch_blocked(d.id, v.id), v.seat_capacity
                       FROM driver d JOIN synthetic_vehicle v ON v.driver_id = d.id AND v.id = %s
                       WHERE d.id = %s""", (now, now, vehicle, driver))
        eligible, vehicle_ok, blocked, capacity = cur.fetchone()
        if blocked or not eligible or not vehicle_ok:
            return _review("COMPLIANCE_REVIEW", "NOT_ELIGIBLE",
                           "You or this vehicle can't take new rides right now (verification or a compliance hold).")
        airport = anchor_row[5]
        if destination not in ROUTES[airport]:
            raise ReservationError("INVALID_DESTINATION")
        planner_anchor = _ride(anchor_row, vehicle)
        itinerary = []
        for row in rows:
            ride = _ride(row, vehicle)
            if ride is None:
                # A booked ride the planner can't model is never dropped: no advice until it is resolved.
                return _review("COMMITMENT_REVIEW", "ITINERARY_UNSUPPORTED",
                               "One of your booked rides has no supported route or drop-off. "
                               "Keep your bookings; no return advice until that is resolved.")
            itinerary.append(ride)
        if conflicts(itinerary, now):
            return _review("COMMITMENT_REVIEW", "ITINERARY_CONFLICT",
                           "Your booked rides overlap. Keep your bookings and contact support.")
        business = self._business(cur, driver, now)
        candidates = [{"ride": r, "certainty": "CONFIRMED", "payout": r["locked_pricing"]["driver_payout_cents"],
                       "fare": r["locked_pricing"]["driver_fare_cents"]}
                      for r in itinerary if r["id"] != anchor_id and r["status"] == "ASSIGNED"
                      and r["direction"] == "FROM_AIRPORT"]
        skipped = {"daily_limit": 0, "buffer": 0, "seats": 0, "route": 0, "no_fare": 0}
        cur.execute("""SELECT r.id, r.version, r.window_start, r.seats, t.dropoff_catalog, i.expires_at,
                              (SELECT o.fare_cents FROM offer o WHERE o.ride_id = r.id AND o.ride_version = r.version
                                 AND o.driver_id = i.driver_id AND o.expires_at > %s)
                       FROM invitation i JOIN ride r ON r.id = i.ride_id AND r.version = i.ride_version
                       JOIN synthetic_dispatch_context c ON c.ride_id = r.id
                       LEFT JOIN fixture_ride_itinerary t ON t.ride_id = r.id
                       WHERE i.driver_id = %s AND i.expires_at > %s AND r.status = 'REQUESTED'
                         AND c.pickup_catalog = %s
                         AND NOT EXISTS (SELECT 1 FROM invitation_decline x WHERE x.ride_id = i.ride_id
                                         AND x.ride_version = i.ride_version AND x.driver_id = i.driver_id)
                       ORDER BY r.window_start, r.id LIMIT %s""", (now, driver, now, airport, MAX_CANDIDATES))
        versions = {}
        for rid, version, start, seats, dropoff, expires, own_fare in cur.fetchall():
            leg = _leg(airport, dropoff)
            if leg is None or leg[0] != "FROM_AIRPORT":
                skipped["route"] += 1
                continue
            if seats > capacity:
                skipped["seats"] += 1
                continue
            if business and business["remaining"] <= 0:
                skipped["daily_limit"] += 1
                continue
            if business and start < now + timedelta(minutes=business["buffer"]):
                skipped["buffer"] += 1
                continue
            payout = own_fare if own_fare is not None else hypothetical
            if not payout:
                skipped["no_fare"] += 1
                continue
            ride = _ride((rid, "REQUESTED", start, seats, airport, dropoff, payout, vehicle, None, None), vehicle)
            versions[str(rid)] = version
            candidates.append({"ride": ride, "certainty": "OWN_OFFER_PENDING" if own_fare is not None else "HYPOTHETICAL_FARE",
                               "payout": payout, "fare": payout, "invitation_id": str(rid),
                               "expires_at": expires.isoformat(), "multi_eligible": own_fare is not None})
        policy = self._schedule_policy(business, now, deadline, capacity, str(vehicle)) if business else None
        plan = community_return.plan(
            anchor=planner_anchor, now=now, destination=destination, deadline=deadline, max_wait=max_wait,
            min_value=min_value, cost_rate=cost_rate, time_rate=time_rate, itinerary=itinerary,
            candidates=candidates, matrix=modeled(), schedule_policy_factory=(lambda ready: policy) if policy else None)
        return self._public(plan, versions, skipped, business, hypothetical)

    @staticmethod
    def _business(cur, driver, now):
        """The driver's saved business rules for today in Houston, or None if none are saved."""
        cur.execute("""SELECT buffer_minutes, max_rides_per_day, workdays, day_start, day_end FROM driver_business
                       WHERE driver_id = %s""", (driver,))
        row = cur.fetchone()
        if row is None:
            return None
        local = now.astimezone(HOUSTON)
        cur.execute("""SELECT count(*) FROM reservation h JOIN ride r ON r.id = h.ride_id
                       WHERE h.driver_id = %s AND h.status IN ('HELD_TEST', 'COMPLETED_TEST')
                         AND (r.window_start AT TIME ZONE 'America/Chicago')::date = %s""", (driver, local.date()))
        counted = cur.fetchone()[0]
        return {"buffer": row[0], "max_rides_per_day": row[1], "remaining": max(0, row[1] - counted),
                "workday": local.weekday() in row[2], "day_start": row[3], "day_end": row[4]}

    @staticmethod
    def _schedule_policy(business, now, deadline, capacity, vehicle):
        # Trusted, server-derived only (never request input). Multi-ride sequencing also needs a local
        # road matrix, which this runtime doesn't have, so the solver reports that honestly.
        from .schedule_optimizer import MAX_HORIZON, MAX_NEW, SchedulePolicy
        horizon = int((deadline - now).total_seconds() // 60)
        if not business["workday"] or not 1 <= horizon <= MAX_HORIZON or not 1 <= capacity <= 7:
            return None
        return SchedulePolicy(0, horizon, min(MAX_NEW, business["remaining"]), vehicle, capacity, (0,) * capacity,
                              extra_buffer_min=business["buffer"])

    @staticmethod
    def _public(plan, versions, skipped, business, hypothetical):
        def option(o):
            out = {k: o[k] for k in OPTION_FIELDS if k in o}
            if "invitation_id" in o:
                out["ride_id"] = o["invitation_id"]
                out["ride_version"] = versions[o["invitation_id"]]
            if "assignment_id" in o:
                out["booked_ride_id"] = o["assignment_id"]
            return out
        options = [option(o) for o in plan["options"]]
        recommended = option(plan["recommended"]) if plan.get("recommended") else None
        solver = plan.get("solver_advisory")
        return {
            "decision": plan["decision"], "recommended": recommended, "options": options,
            "ready_at": plan["ready_at"], "next_review_at": plan["next_review_at"], "airport": plan["airport"],
            "destination": plan["destination"], "routing_source": plan["routing_source"], "policy": plan["policy"],
            "notice": plan["notice"], "bookable": False, "synthetic": True,
            "pricing": {"basis": "Your own bid or offer is the fare. No return discount, surge or platform fee "
                                 "applies in this test runtime; costs use only the rates you entered.",
                        "hypothetical_fare_cents": hypothetical or None},
            "business": None if business is None else {
                "buffer_minutes": business["buffer"], "max_rides_per_day": business["max_rides_per_day"],
                "remaining_today": business["remaining"], "workday": business["workday"]},
            "skipped": {k: v for k, v in skipped.items() if v},
            "solver": None if solver is None else {
                "status": solver["status"],
                "multi_schedule": (solver.get("multi_schedule") or {}).get("status")},
        }
