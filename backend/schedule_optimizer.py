# SPDX-License-Identifier: AGPL-3.0-only
"""Private optional OR-Tools advisory. No booking, driver assignment or fare mutation.

All inputs are server-derived synthetic data. An offered pickup window is uncertain:
arrive by its earliest bound and reserve through its latest bound + ride duration.
Never use this as the authoritative eligibility or reservation transaction.
"""
from dataclasses import dataclass
from datetime import timedelta
from math import ceil
from .app import Problem, dt
from .city_routes import endpoints, estimate, ZONES
from .pricing import ROUTES
from .community_recovery import TURNAROUND_MIN, travel_end

MAX_TASKS = 32
MAX_HORIZON = 720
MAX_NEW = 13
MAX_SOLVE_SECONDS = .2


@dataclass(frozen=True)
class Task:
    key: str
    origin: str
    destination: str
    earliest: int
    latest: int
    duration: int
    paid_miles10: int
    payout_cents: int
    seats: int
    bags: int
    vehicle: str
    fixed: bool = False


@dataclass(frozen=True)
class SchedulePolicy:
    """Trusted per-driver work interval relative to ready_at; never an HTTP input.

    max_new_rides is remaining capacity after all fixed rides are counted. The
    caller must account for local-day limits, existing business hours, driver
    breaks, eligibility/consent and currently valid offers. Work interval must
    cover the whole horizon (including return reposition), not just pickups.
    This adapter cannot reconstruct these authoritative rules from invitations.
    """
    work_start_min: int
    work_end_min: int
    max_new_rides: int
    vehicle: str
    passenger_seats: int
    bags_by_seats: tuple[int, ...]
    extra_buffer_min: int = 0


def _integer(v, lo, hi):
    return type(v) is int and lo <= v <= hi


def _valid_task(t, horizon, policy):
    return (
        isinstance(t, Task) and isinstance(t.key, str) and 0 < len(t.key) <= 128
        and isinstance(t.origin, str) and isinstance(t.destination, str)
        and t.vehicle == policy.vehicle and type(t.fixed) is bool
        and _integer(t.earliest, 0, horizon) and _integer(t.latest, t.earliest, horizon)
        and (not t.fixed or t.latest == t.earliest)
        and _integer(t.duration, 1, horizon) and t.latest+t.duration <= horizon
        and _integer(t.paid_miles10, 0, 10000) and _integer(t.payout_cents, 0, 1000000)
        and _integer(t.seats, 1, policy.passenger_seats) and _integer(t.bags, 0, 20)
        and t.bags <= policy.bags_by_seats[t.seats-1]
    )


def _valid_policy(policy, horizon):
    return (
        isinstance(policy, SchedulePolicy) and _integer(policy.work_start_min, -MAX_HORIZON, 0)
        and _integer(policy.work_end_min, horizon, MAX_HORIZON)
        and _integer(policy.max_new_rides, 0, MAX_NEW)
        and _integer(policy.extra_buffer_min, 0, 60)
        and isinstance(policy.vehicle, str) and bool(policy.vehicle)
        and _integer(policy.passenger_seats, 1, 7)
        and isinstance(policy.bags_by_seats, tuple)
        and len(policy.bags_by_seats) == policy.passenger_seats
        and all(_integer(x, 0, 20) for x in policy.bags_by_seats)
    )


def _safe_leg(matrix, a, b):
    """Use explicit road estimates only for multi-leg schedules.
    Retain conservative modeled drive-time constraints as a floor.
    """
    if not isinstance(a, str) or not isinstance(b, str):
        return None
    if a == b:
        return (0, 0) if a in ZONES or a in ROUTES else None
    if matrix is None or matrix.source != "OSRM_LOCAL_MATRIX":
        return None
    leg = matrix.leg(a, b)
    if (not isinstance(leg, (tuple, list)) or len(leg) != 2
        or not _integer(leg[0], 1, 10000) or not _integer(leg[1], 1, MAX_HORIZON)):
        return None
    if a in ROUTES and b in ROUTES:  # unsupported cross-airport corridor
        return None
    if a in ROUTES:
        modeled = ROUTES[a].get(b)
    elif b in ROUTES:
        modeled = ROUTES[b].get(a)
    elif a in ZONES and b in ZONES:
        # Existing airport-transfer constraints conservatively route between
        # zones via the airport. Use the larger modeled bound where available.
        city = estimate(a, b)
        via = [table[a][1]+table[b][1] for table in ROUTES.values() if a in table and b in table]
        modeled = (city[0], max([city[1], *via]))
    else:
        return None
    if modeled is None:
        return None
    return max(modeled[0], leg[0]), max(modeled[1], leg[1])


def _result(status, **kwargs):
    return {"source": "OR_TOOLS", "status": status, "synthetic": True,
            "bookable": False, **kwargs}


def best_existing_option(options, recommended, cp=None, seconds=MAX_SOLVE_SECONDS):
    """Solver check on the existing one-ride options. Keep baseline on all failures.
    A deterministic score reproduces the existing recommendation's full ordering.
    """
    if recommended is None:
        return _result("BASELINE_REVIEW")
    if recommended.get("certainty") == "CONFIRMED":
        return _result("KEEP_CONFIRMED")
    try:
        if cp is None:
            from ortools.sat.python import cp_model as cp
        if len(options) > MAX_TASKS+1 or not 0 < seconds <= MAX_SOLVE_SECONDS:
            return _result("BOUNDED_FALLBACK")
        # The authoritative planner has already enforced minimum incremental
        # threshold and fixed commitments. Never expand its decision here.
        if recommended.get("kind") == "LEAVE_EMPTY":
            allowed = [recommended]
        else:
            allowed = [o for o in options if o.get("feasible") and o.get("kind") != "LEAVE_EMPTY"]
        key = lambda o: (o["incremental_value_cents"], o["empty_miles_converted10"],
                         -o["total_return_minutes"])
        ranked = sorted(range(len(allowed)), key=lambda i: (key(allowed[i]), -i))
        if not ranked or allowed[ranked[-1]] != recommended:
            return _result("BASELINE_FALLBACK")
        model = cp.CpModel()
        choices = [model.new_bool_var("option_"+str(i)) for i in range(len(allowed))]
        model.add_exactly_one(choices)
        model.maximize(sum((rank+1)*choices[i] for rank,i in enumerate(ranked)))
        solver = cp.CpSolver()
        solver.parameters.max_time_in_seconds = seconds
        solver.parameters.num_search_workers = 1
        if solver.solve(model) != cp.OPTIMAL:
            return _result("SOLVER_FALLBACK")
        chosen = next(i for i,v in enumerate(choices) if solver.value(v))
        if allowed[chosen] != recommended:
            return _result("BASELINE_FALLBACK")
        return _result("BASELINE_MATCH", evaluated_options=len(allowed),
                       incremental_value_cents=recommended["incremental_value_cents"])
    except ImportError:
        return _result("DEPENDENCY_UNAVAILABLE")
    except Exception:
        return _result("SOLVER_FALLBACK")


def solve_schedule(*, tasks, policy, origin, destination, horizon, max_wait,
                   cost_rate, time_rate, matrix, seconds=MAX_SOLVE_SECONDS, cp=None):
    """Select one conservative forward path via CP-SAT; optional trips never
    displace mandatory fixed rides. Input rows are complete scoped snapshots.
    No stale or partially built plan is returned on timeout/unknown/infeasible.
    """
    if not (_integer(horizon, 1, MAX_HORIZON) and _integer(max_wait, 0, 180)
            and _integer(cost_rate, 0, 300) and _integer(time_rate, 0, 30000)
            and _valid_policy(policy, horizon) and 0 < seconds <= MAX_SOLVE_SECONDS):
        return _result("POLICY_OR_INPUT_UNAVAILABLE")
    if matrix is None or matrix.source != "OSRM_LOCAL_MATRIX":
        return _result("ROUTE_UNAVAILABLE")
    if not isinstance(tasks, (tuple, list)) or len(tasks)>MAX_TASKS:
        return _result("BOUNDED_FALLBACK")
    if any(not _valid_task(t,horizon,policy) for t in tasks):
        return _result("CANDIDATE_REVIEW")
    if len({t.key for t in tasks}) != len(tasks):
        return _result("CANDIDATE_REVIEW")
    for task in tasks:
        leg = _safe_leg(matrix, task.origin, task.destination)
        if not leg or task.origin == task.destination or task.paid_miles10 < leg[0] or task.duration < leg[1]:
            return _result("COMMITMENT_REVIEW" if task.fixed else "CANDIDATE_REVIEW")
    order = sorted(tasks, key=lambda t:(t.earliest,t.latest,t.key))
    n = len(order)
    src, sink = n, n+1
    # Edge data: empty tenths of a mile, latest final arrival when entering sink.
    edges = {}
    direct = _safe_leg(matrix, origin, destination)
    if direct is None:
        return _result("ROUTE_UNAVAILABLE")
    if direct[1] <= horizon:
        edges[src,sink] = (direct[0], direct[1])
    for j,t in enumerate(order):
        first = _safe_leg(matrix, origin, t.origin)
        if first and first[1]+policy.extra_buffer_min <= t.earliest and (t.fixed or t.latest-first[1] <= max_wait):
            edges[src,j] = (first[0], 0)
        tail = _safe_leg(matrix, t.destination, destination)
        finish = t.latest+t.duration+TURNAROUND_MIN
        if tail and finish+tail[1] <= horizon:
            edges[j,sink] = (tail[0], finish+tail[1])
        for i in range(j):
            previous = order[i]
            leg = _safe_leg(matrix, previous.destination, t.origin)
            # Entire coarse pickup window fits, not just actual private pickup.
            if leg is None:
                continue
            arrival = previous.latest+previous.duration+TURNAROUND_MIN+leg[1]+policy.extra_buffer_min
            # Earlier prior pickups can mean longer waiting; include the entire
            # public window and business buffer, not only the latest arrival.
            earliest_arrival = previous.earliest+previous.duration+TURNAROUND_MIN+leg[1]
            if arrival <= t.earliest and (t.fixed or t.latest-earliest_arrival <= max_wait):
                edges[i,j] = (leg[0], 0)
    try:
        if cp is None:
            from ortools.sat.python import cp_model as cp
        model = cp.CpModel()
        chosen = [model.new_bool_var("task_"+str(i)) for i in range(n)]
        arcs = {k:model.new_bool_var("arc_%s_%s"%k) for k in edges}
        model.add(sum(v for (i,j),v in arcs.items() if i==src)==1)
        model.add(sum(v for (i,j),v in arcs.items() if j==sink)==1)
        for i,t in enumerate(order):
            model.add(sum(v for (a,b),v in arcs.items() if b==i)==chosen[i])
            model.add(sum(v for (a,b),v in arcs.items() if a==i)==chosen[i])
            if t.fixed:
                model.add(chosen[i]==1)
        model.add(sum(chosen[i] for i,t in enumerate(order) if not t.fixed)<=policy.max_new_rides)
        payout = sum(t.payout_cents*chosen[i] for i,t in enumerate(order))
        paid = sum(t.paid_miles10*chosen[i] for i,t in enumerate(order))
        empty = sum(edges[k][0]*v for k,v in arcs.items())
        elapsed = sum(edges[k][1]*v for k,v in arcs.items() if k[1]==sink)
        # Match the existing planner's integer-cent rounding conservatively.
        cost = model.new_int_var(0, 10000000, "vehicle_cost_cents")
        time = model.new_int_var(0, 10000000, "time_cost_cents")
        model.add(10*cost>=cost_rate*(paid+empty))
        model.add(10*cost<=cost_rate*(paid+empty)+9)
        model.add(60*time>=time_rate*elapsed)
        model.add(60*time<=time_rate*elapsed+59)
        objective = payout-cost-time
        # Prefer fewer speculative trips at equal economic value.
        optional = sum(chosen[i] for i,t in enumerate(order) if not t.fixed)
        model.maximize(objective*(MAX_NEW+1)-optional)
        solver = cp.CpSolver()
        solver.parameters.max_time_in_seconds = seconds
        solver.parameters.num_search_workers = 1
        status = solver.solve(model)
        if status == cp.INFEASIBLE:
            return _result("COMMITMENT_REVIEW" if any(t.fixed for t in order) else "INFEASIBLE")
        if status != cp.OPTIMAL:
            return _result("SOLVER_FALLBACK")
        path = [t for i,t in enumerate(order) if solver.value(chosen[i])]
        # All returned task keys are caller's own assignment or scoped invitation keys.
        return _result("OPTIMAL", selected=[t.key for t in path],
                       confirmed=[t.key for t in path if t.fixed],
                       paid_miles10=solver.value(paid), empty_miles10=solver.value(empty),
                       projected_payout_cents=solver.value(payout),
                       projected_vehicle_cost_cents=solver.value(cost),
                       projected_net_cents=solver.value(payout)-solver.value(cost),
                       projected_value_cents=solver.value(objective),
                       elapsed_min=solver.value(elapsed),
                       incremental_value_cents=solver.value(objective)-(
                           -((direct[0]*cost_rate+9)//10)-((direct[1]*time_rate+59)//60)),
                       routing_source="OSRM_LOCAL_MATRIX")
    except ImportError:
        return _result("DEPENDENCY_UNAVAILABLE")
    except Exception:
        return _result("SOLVER_FALLBACK")


def plan_multi(*, candidates, itinerary, anchor, now, ready, deadline,
               destination, policy, matrix, max_wait, cost_rate, time_rate):
    """Translate only authorized planning inputs without exposing exact invited pickup.
    Unknown/unsupported confirmed obligations abort, not disappear from model.
    """
    if policy is None:
        return _result("TRUSTED_POLICY_REQUIRED")
    if matrix is None or matrix.source != "OSRM_LOCAL_MATRIX":
        return _result("ROUTE_UNAVAILABLE")
    horizon = int((deadline-ready).total_seconds()//60)
    if not _valid_policy(policy, horizon) or policy.vehicle != anchor["vehicle"]:
        return _result("POLICY_OR_INPUT_UNAVAILABLE")
    if len(candidates)>MAX_TASKS:
        return _result("BOUNDED_FALLBACK")
    tasks=[]
    fixed_ids={r["id"] for r in itinerary if r["id"]!=anchor["id"] and r["status"] in ("ASSIGNED","IN_PROGRESS")}
    modeled_fixed=set()
    try:
        for c in candidates:
            r=c["ride"]
            if r["id"] == anchor["id"]:
                continue
            fixed = c["certainty"]=="CONFIRMED"
            if fixed and (r["id"] not in fixed_ids or r["status"]!="ASSIGNED"):
                return _result("COMMITMENT_REVIEW")
            if not fixed and (c["certainty"] not in ("HYPOTHETICAL_FARE", "OWN_OFFER_PENDING", "REPLACEMENT_INVITATION")
                              or c.get("multi_eligible") is False
                              or not c.get("invitation_id") or dt(c["expires_at"])<=now):
                continue
            if r["vehicle"]!=policy.vehicle or (r.get("airport") not in (None,anchor["airport"])):
                if fixed: return _result("COMMITMENT_REVIEW")
                continue
            # Preserve known special equipment and stop constraints; stop geometry
            # is not collected, so do not sequence these trips.
            if any(r.get(k) for k in ("stop_extra_minutes", "stop_extra_miles10", "wheelchair_accessible",
                                      "child_seats", "sharing", "pickup_point", "dropoff_point")):
                if fixed: return _result("COMMITMENT_REVIEW")
                continue
            a,b=endpoints(r)
            leg=_safe_leg(matrix,a,b)
            if leg is None:
                if fixed: return _result("COMMITMENT_REVIEW")
                continue
            at=dt(r["pickup_at"])
            low=at if fixed else at.replace(minute=0,second=0,microsecond=0)
            high=low if fixed else low+timedelta(hours=1)
            earliest=int((low-ready).total_seconds()//60)
            latest=ceil((high-ready).total_seconds()/60)
            if fixed and (low-ready).total_seconds()%60:
                return _result("COMMITMENT_REVIEW")
            actual_estimate = ceil((travel_end(r,now)-at).total_seconds()/60) if fixed else 0
            t=Task(r["id"] if fixed else c["invitation_id"],a,b,earliest,latest,
                   max(r["duration_min"],leg[1],actual_estimate),max(r["distance_miles10"],leg[0]),
                   c["payout"],r["seats"],r["bags"],r["vehicle"],fixed)
            if not _valid_task(t,horizon,policy):
                if fixed: return _result("COMMITMENT_REVIEW")
                continue
            if fixed: modeled_fixed.add(r["id"])
            tasks.append(t)
        if fixed_ids!=modeled_fixed:
            return _result("COMMITMENT_REVIEW")
        return solve_schedule(tasks=tasks,policy=policy,origin=anchor["airport"],
                              destination=destination,horizon=horizon,max_wait=max_wait,
                              cost_rate=cost_rate,time_rate=time_rate,matrix=matrix)
    except (Problem, TypeError, KeyError, ValueError, AttributeError, OverflowError):
        return _result("CANDIDATE_REVIEW")
