# SPDX-License-Identifier: AGPL-3.0-only
"""Private, read-only return advisory for the community marketplace.
No platform pricing, demand forecast, live traffic or automatic assignment.
"""
from datetime import timedelta
from math import ceil
import os
from .app import dt
from .community_recovery import TURNAROUND_MIN, conflicts, start, travel_end, location, reposition_minutes
from .pricing import ROUTES
from .return_routing import modeled, zone_index

# Only this explicitly modeled corridor supports intermediate drop-offs.
IAH_GALVESTON = ("Downtown","Clear Lake","League City","Texas City","Galveston")
POLICY = "community-return-v2"
MAX_DETOUR_MILES10 = 100  # illustrative pilot limit, not a production policy
MAX_DETOUR_MIN = 20
MAX_DETOUR_PERCENT = 25

def matrix_leg(matrix, airport, destination, drop, confirmed=False):
    direct=matrix.leg(airport,destination)
    paid=matrix.leg(airport,drop)
    continuation=matrix.leg(drop,destination)
    if direct is None or paid is None or continuation is None:return None
    extra_miles=max(0,paid[0]+continuation[0]-direct[0])
    extra_min=max(0,paid[1]+continuation[1]-direct[1])
    # Confirmed obligations are never rejected merely on financial/detour preferences.
    if not confirmed and (extra_miles>MAX_DETOUR_MILES10 or extra_min>MAX_DETOUR_MIN or
                          extra_miles*100>direct[0]*MAX_DETOUR_PERCENT or
                          extra_min*100>direct[1]*MAX_DETOUR_PERCENT):
        return None
    return paid[0],paid[1],continuation[0],continuation[1]

def route_leg(airport,destination,drop):
    miles,minutes=ROUTES[airport][destination]
    if drop==destination:
        return miles,minutes,0,0
    if airport!="IAH" or destination not in IAH_GALVESTON or drop not in IAH_GALVESTON:
        return None
    if IAH_GALVESTON.index(drop)>=IAH_GALVESTON.index(destination):
        return None
    paid,drive=ROUTES[airport][drop]
    return paid,drive,miles-paid,minutes-drive

def matrix_itinerary_conflict(rides,now,matrix):
    """Keep conservative modeled constraints and check road-based durations too."""
    if conflicts(rides,now):return True
    adjusted=[]
    for r in rides:
        origin,dest=location(r)[1],location(r,True)[1]
        leg=matrix.leg(origin,dest)
        if leg is None:return True
        adjusted.append({**r,"duration_min":max(r["duration_min"],leg[1]+r.get("stop_extra_minutes",0))})
    ordered=sorted(adjusted,key=lambda r:(start(r),r["id"]))
    for a,b in zip(ordered,ordered[1:]):
        reposition=matrix.leg(location(a,True)[1],location(b)[1])
        old=reposition_minutes(a,b)
        if reposition is None or old is None:return True
        if travel_end(a,now)+timedelta(minutes=max(old,reposition[1]+TURNAROUND_MIN))>start(b):
            return True
    return False

def calc(*,paid,empty,wait,drive,cost_rate,payout,time_rate,out_miles,out_min,out_pay):
    minutes=wait+drive
    cost=((paid+empty)*cost_rate+9)//10
    net=payout-cost
    out_cost=(out_miles*cost_rate+9)//10
    return {
        "paid_miles10":paid,"empty_miles10":empty,"physical_miles10":paid+empty,
        "projected_vehicle_cost_cents":cost,"projected_return_net_cents":net,
        "projected_return_net_hourly_cents":net*60//max(1,minutes),
        "projected_cycle_net_cents":out_pay+payout-out_cost-cost,
        "projected_cycle_net_hourly_cents":(out_pay+payout-out_cost-cost)*60//max(1,out_min+minutes),
        "projected_value_cents":net-(time_rate*minutes+59)//60,
        "total_return_minutes":minutes,"projected_cycle_minutes":out_min+minutes
    }

def plan(*,anchor,now,destination,deadline,max_wait,min_value,cost_rate,time_rate,
         itinerary,candidates,matrix=None,schedule_policy=None,schedule_policy_factory=None):
    airport=anchor["airport"]
    matrix=matrix or modeled()
    road=matrix.source=="OSRM_LOCAL_MATRIX"
    direct=matrix.leg(airport,destination) if road else None
    outbound=matrix.leg(anchor["zone"],airport) if road else None
    total_miles,total_drive=ROUTES[airport][destination]
    baseline_schedule_drive=total_drive
    airport_end=travel_end(anchor,now)
    if outbound and anchor["status"]!="COMPLETED":
        airport_end=max(airport_end,start(anchor)+timedelta(minutes=outbound[1]+anchor.get("stop_extra_minutes",0)))
    if direct:
        total_miles,total_drive=direct
        baseline_schedule_drive=max(baseline_schedule_drive,total_drive)
    source=matrix.source
    if road and (direct is None or (outbound is None and anchor["status"]!="COMPLETED")):
        return dict(policy=POLICY,synthetic=True,bookable=False,airport=airport,destination=destination,
                    ready_at=(max(now,airport_end)+timedelta(minutes=TURNAROUND_MIN)).isoformat(),
                    decision="ROUTE_UNAVAILABLE",recommended=None,options=[],
                    next_review_at=(now+timedelta(minutes=2)).isoformat(),routing_source=source,
                    zone_index=zone_index(airport,destination,[]),
                    notice="OSRM reports an unavailable route; no departure advice. Protect existing commitments; review with support.")
    # When completed, driver must declare they remain at airport. No GPS assertion.
    ready=max(now,airport_end)+timedelta(minutes=TURNAROUND_MIN)
    out_min=max(1,ceil((ready-start(anchor)).total_seconds()/60))
    base_args=dict(cost_rate=cost_rate,time_rate=time_rate,out_miles=outbound[0]+anchor.get("stop_extra_miles10",0) if outbound else anchor["distance_miles10"],
                   out_min=out_min,out_pay=anchor["locked_pricing"]["driver_payout_cents"])
    # A road-aware conflict in existing work is never cured by suggesting another trip.
    current_itinerary=list(itinerary)
    if anchor["id"] not in {r["id"] for r in current_itinerary}:current_itinerary.append(anchor)
    if road and matrix_itinerary_conflict(current_itinerary,now,matrix):
        return dict(policy=POLICY,synthetic=True,bookable=False,airport=airport,destination=destination,
                    ready_at=ready.isoformat(),decision="COMMITMENT_REVIEW",recommended=None,options=[],
                    next_review_at=(now+timedelta(minutes=2)).isoformat(),routing_source=source,
                    zone_index=zone_index(airport,destination,[]),
                    notice=matrix.notice+" Existing commitments conflict or a required route is missing; review with support.")
    # Treat airport -> final destination as one virtual interval which reserves the
    # waiting, paid ride, unload and empty continuation; never changes real assignments.
    def feasible(finish,exclude=None):
        if finish>deadline:
            return False
        virtual=dict(id="advisory-virtual-return",status="ASSIGNED",airport=airport,zone=destination,
                     direction="FROM_AIRPORT",pickup_at=ready.isoformat(),
                     duration_min=ceil((finish-ready).total_seconds()/60))
        others=[r for r in itinerary if r["id"]!=exclude]
        if anchor["id"] not in {r["id"] for r in others}:others.append(anchor)
        return not (matrix_itinerary_conflict(others+[virtual],now,matrix) if road else conflicts(others+[virtual],now))
    baseline_finish=ready+timedelta(minutes=baseline_schedule_drive)
    baseline=calc(paid=0,empty=total_miles,wait=0,drive=total_drive,payout=0,**base_args)
    baseline.update(kind="LEAVE_EMPTY",certainty="BASELINE",feasible=feasible(baseline_finish),
                    arrive_by=baseline_finish.isoformat(),wait_min_range=[0,0],
                    projected_driver_payout_cents=0,projected_driver_fare_cents=0,app_fee_cents=0,
                    empty_miles_converted10=0,additional_physical_miles10=0,
                    incremental_net_cents=0,incremental_value_cents=0)
    options=[baseline]
    for candidate in candidates:
        ride=candidate["ride"]
        if ride["airport"]!=airport or ride["direction"]!="FROM_AIRPORT" or ride["vehicle"]!=anchor["vehicle"]:
            continue
        owned=candidate["certainty"]=="CONFIRMED"
        route=(matrix_leg(matrix,airport,destination,ride["zone"],owned) if road else
               route_leg(airport,destination,ride["zone"]))
        if route is None:continue
        paid,leg_min,empty,remaining=route
        paid+=ride.get("stop_extra_miles10",0)
        leg_min+=ride.get("stop_extra_minutes",0)
        if owned:
            low=high=dt(ride["pickup_at"])
        else:
            # Same coarse hour already disclosed in scoped invitations. Do not use
            # exact unassigned pickup in the estimates or return it indirectly.
            low=dt(ride["pickup_at"]).replace(minute=0,second=0,microsecond=0)
            high=low+timedelta(hours=1)
        # A scoped active invite has already been checked against the real itinerary.
        # Require the whole public pickup window to fit: conservative on purpose.
        if low<ready:continue
        wait_low=ceil((low-ready).total_seconds()/60)
        wait_high=ceil((high-ready).total_seconds()/60)
        if wait_high>max_wait:continue
        drive=max(leg_min,ride["duration_min"])+remaining+TURNAROUND_MIN
        # Include unloading/turnaround even on full return so all estimates are conservative.
        finish=ready+timedelta(minutes=wait_high+drive)
        if not feasible(finish,ride["id"] if owned else None):continue
        x=calc(paid=paid,empty=empty,wait=wait_high,drive=drive,payout=candidate["payout"],**base_args)
        x.update(kind="FULL_RETURN" if empty==0 else "PARTIAL_RETURN",
                 certainty=candidate["certainty"],feasible=True,dropoff_zone=ride["zone"],
                 arrive_by=finish.isoformat(),wait_min_range=[wait_low,wait_high],
                 pickup_window_start=low.isoformat(),pickup_window_end=high.isoformat(),
                 projected_driver_payout_cents=candidate["payout"],
                 # What the rider is offered, and what of it the app keeps (#115): the plan bids the fare.
                 projected_driver_fare_cents=candidate.get("fare",candidate["payout"]),
                 app_fee_cents=candidate.get("fare",candidate["payout"])-candidate["payout"],
                 **({"collection":candidate["collection"]} if candidate.get("collection") else {}),
                 empty_miles_converted10=max(0,total_miles-empty),additional_physical_miles10=paid+empty-total_miles,
                 incremental_net_cents=x["projected_return_net_cents"]-baseline["projected_return_net_cents"],
                 incremental_value_cents=x["projected_value_cents"]-baseline["projected_value_cents"])
        # Private, independently entered cost/time assumptions only. The
        # incremental threshold is NOT a fare floor or a standalone profit guarantee.
        standalone=x["projected_vehicle_cost_cents"]+(time_rate*x["total_return_minutes"]+59)//60
        threshold=max(0,standalone+baseline["projected_value_cents"]+max(1,min_value))
        x.update(incremental_target_payout_cents=threshold,
                 standalone_time_valued_cost_cents=standalone,
                 incremental_headroom_cents=candidate["payout"]-threshold)
        if owned:x["assignment_id"]=ride["id"]
        else:
            x["invitation_id"]=candidate["invitation_id"]
            x["expires_at"]=candidate["expires_at"]
        options.append(x)
    # Existing passenger commitments take precedence over elective trips, even
    # if those commitments do not fit the driver's latest declared deadline.
    confirmed=[r for r in itinerary if r["id"]!=anchor["id"] and r["status"]=="ASSIGNED"
               and r["direction"]=="FROM_AIRPORT" and r["airport"]==airport
               and ready-timedelta(minutes=TURNAROUND_MIN)<=dt(r["pickup_at"])<=deadline]
    assigned=[o for o in options if o["certainty"]=="CONFIRMED"]
    eligible=[o for o in options if o["feasible"] and o["kind"]!="LEAVE_EMPTY"
              and o["incremental_value_cents"]>=min_value and o["incremental_value_cents"]>0]
    if confirmed:
        # If a commitment cannot fit within these constraints, don't suggest a
        # competing passenger or leaving. Multiple feasible commitments need review.
        if len(confirmed)==1 and len(assigned)==1:recommendation=assigned[0];decision="KEEP_CONFIRMED"
        else:recommendation=None;decision="COMMITMENT_REVIEW"
    elif not baseline["feasible"]:
        recommendation=None;decision="DEADLINE_UNREACHABLE" if baseline_finish>deadline else "COMMITMENT_REVIEW"
    elif eligible:
        recommendation=max(eligible,key=lambda o:(o["incremental_value_cents"],o["empty_miles_converted10"],-o["total_return_minutes"]))
        decision="CONSIDER_RETURN_OFFER"
    else:
        recommendation=baseline;decision="LEAVE_IF_NO_MATCH"
    expires=[dt(o["expires_at"]) for o in options if "expires_at" in o]
    result = dict(policy=POLICY,synthetic=True,bookable=False,airport=airport,destination=destination,
                ready_at=ready.isoformat(),decision=decision,recommended=recommendation,
                options=options,next_review_at=min([now+timedelta(minutes=10)]+expires).isoformat(),
                routing_source=source,zone_index=zone_index(airport,destination,[o["dropoff_zone"] for o in options if "dropoff_zone" in o]),
                notice=matrix.notice+" Planning only. Unconfirmed requests may disappear. No demand probability, actual fuel savings, fare guarantee or airport staging permission. Empty miles converted are not physical miles avoided. Recheck before accepting. The incremental payout threshold uses your own inputs only; it is not a fare floor or standalone profit guarantee.")

    # Optional, additive and read-only. The HTTP caller cannot assert a work
    # policy: it must be derived from authoritative availability and daily caps.
    # Keep all existing recommendations, options and booking logic untouched.
    if os.environ.get("RIDEGURU_ORTOOLS_ADVISORY") == "1":
        from .schedule_optimizer import best_existing_option, plan_multi
        advisory = best_existing_option(options, recommendation)
        if advisory["status"] == "BASELINE_MATCH":
            # Only server-side code can supply the factory. Resolve with the
            # planner's own ready time so business rules and model use identical
            # boundaries. This never accepts a policy from the HTTP body.
            if schedule_policy is None and schedule_policy_factory is not None:
                try:
                    schedule_policy = schedule_policy_factory(ready)
                except Exception:
                    # Optional advisory snapshot only. A failure cannot replace
                    # the previously validated original recommendation.
                    schedule_policy = None
            if schedule_policy is None:
                advisory["multi_schedule"] = {"status": "TRUSTED_POLICY_REQUIRED"}
            else:
                multi = plan_multi(candidates=candidates, itinerary=itinerary, anchor=anchor,
                                   now=now, ready=ready, deadline=deadline, destination=destination,
                                   policy=schedule_policy, matrix=matrix, max_wait=max_wait,
                                   cost_rate=cost_rate, time_rate=time_rate)
                if multi["status"] == "OPTIMAL" and (
                    len(multi["selected"]) < 2
                    or multi["projected_value_cents"] <= recommendation["projected_value_cents"]
                    or multi["projected_value_cents"] - baseline["projected_value_cents"] < max(1, min_value)
                ):
                    multi = {"status": "BASELINE_RETAINED"}
                advisory["multi_schedule"] = multi
        result["solver_advisory"] = advisory
    return result
