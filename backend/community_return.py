# SPDX-License-Identifier: AGPL-3.0-only
"""Private, read-only return advisory for the community marketplace.
No platform pricing, demand forecast, live routing or automatic assignment.
"""
from datetime import timedelta
from math import ceil
from .app import dt
from .community_recovery import TURNAROUND_MIN, conflicts, start, travel_end
from .pricing import ROUTES

# Only this explicitly modeled corridor supports intermediate drop-offs.
IAH_GALVESTON = ("Downtown","Clear Lake","League City","Texas City","Galveston")
POLICY = "community-return-v1"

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
         itinerary,candidates):
    airport=anchor["airport"]
    total_miles,total_drive=ROUTES[airport][destination]
    airport_end=travel_end(anchor,now)
    # When completed, driver must declare they remain at airport. No GPS assertion.
    ready=max(now,airport_end)+timedelta(minutes=TURNAROUND_MIN)
    out_min=max(1,ceil((ready-start(anchor)).total_seconds()/60))
    base_args=dict(cost_rate=cost_rate,time_rate=time_rate,out_miles=anchor["distance_miles10"],
                   out_min=out_min,out_pay=anchor["locked_pricing"]["driver_payout_cents"])
    # Treat modeled airport -> final destination as one virtual interval which reserves the
    # waiting, paid ride, unload and empty continuation; never changes real assignments.
    def feasible(finish,exclude=None):
        if finish>deadline:
            return False
        virtual=dict(id="advisory-virtual-return",status="ASSIGNED",airport=airport,zone=destination,
                     direction="FROM_AIRPORT",pickup_at=ready.isoformat(),
                     duration_min=ceil((finish-ready).total_seconds()/60))
        others=[r for r in itinerary if r["id"]!=exclude]
        if anchor["id"] not in {r["id"] for r in others}:others.append(anchor)
        return not conflicts(others+[virtual],now)
    baseline_finish=ready+timedelta(minutes=total_drive)
    baseline=calc(paid=0,empty=total_miles,wait=0,drive=total_drive,payout=0,**base_args)
    baseline.update(kind="LEAVE_EMPTY",certainty="BASELINE",feasible=feasible(baseline_finish),
                    arrive_by=baseline_finish.isoformat(),wait_min_range=[0,0],
                    projected_driver_payout_cents=0,empty_miles_converted10=0,
                    incremental_net_cents=0,incremental_value_cents=0)
    options=[baseline]
    for candidate in candidates:
        ride=candidate["ride"]
        if ride["airport"]!=airport or ride["direction"]!="FROM_AIRPORT" or ride["vehicle"]!=anchor["vehicle"]:
            continue
        route=route_leg(airport,destination,ride["zone"])
        if route is None:continue
        paid,leg_min,empty,remaining=route
        owned=candidate["certainty"]=="CONFIRMED"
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
                 empty_miles_converted10=total_miles-empty,
                 incremental_net_cents=x["projected_return_net_cents"]-baseline["projected_return_net_cents"],
                 incremental_value_cents=x["projected_value_cents"]-baseline["projected_value_cents"])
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
    return dict(policy=POLICY,synthetic=True,bookable=False,airport=airport,destination=destination,
                ready_at=ready.isoformat(),decision=decision,recommended=recommendation,
                options=options,next_review_at=min([now+timedelta(minutes=10)]+expires).isoformat(),
                notice="Planning only. Unconfirmed requests may disappear. No demand probability, actual fuel savings, fare guarantee or airport staging permission. Empty miles converted are not physical miles avoided. Recheck before accepting.")
