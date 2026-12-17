# SPDX-License-Identifier: AGPL-3.0-only
"""Read-only return decision model; synthetic corridor routing, no actual offer or reservation.
All money integer cents, mileage tenths, time minutes. Never treats interest as demand.
"""
from datetime import datetime, timedelta
try:
    from .pricing import VEHICLES, AIRPORT_FEE, ceildiv, settlement, floor_fare, pct
except ImportError:
    from pricing import VEHICLES, AIRPORT_FEE, ceildiv, settlement, floor_fare, pct

# Explicit ordered corridor legs from IAH. Not live distances or navigation instructions.
CORRIDOR={'Downtown':(220,35), 'Clear Lake':(430,55), 'League City':(490,65), 'Texas City':(610,80), 'Galveston':(710,90)}
VERSION='return-advisory-v1'
STAGING_MIN=15
RESERVATION_BUFFER=20

def metrics(*,ready,wait,drive,extra_min,paid,empty,cost_rate,payout,hourly):
    minutes=wait+drive+extra_min
    cost=ceildiv((paid+empty)*cost_rate,10)
    net=payout-cost
    return {'wait_min':wait,'work_min':minutes,'paid_miles10':paid,'empty_miles10':empty,
            'vehicle_cost_cents':cost,'driver_payout_cents':payout,'driver_net_cents':net,
            'net_hourly_cents':net*60//max(1,minutes),'time_adjusted_value_cents':net-ceildiv(hourly*minutes,60),
            'arrive_at':(ready+timedelta(minutes=minutes)).isoformat()}

def plan_return(*,airport,destination,vehicle,ready,deadline,max_wait,hourly,bookings,driver_id,reservations=(),min_incremental=0):
    if airport!='IAH' or destination not in CORRIDOR: raise ValueError('Only the modeled IAH–Galveston corridor is supported')
    if vehicle not in VEHICLES: raise ValueError('Unsupported vehicle')
    if not (ready.tzinfo and deadline.tzinfo and ready<deadline): raise ValueError('Invalid availability window')
    if type(max_wait) is not int or not 0<=max_wait<=180 or type(hourly) is not int or not 0<=hourly<=10000: raise ValueError('Invalid driver preferences')
    v=VEHICLES[vehicle]; miles,drive=CORRIDOR[destination]
    baseline=metrics(ready=ready,wait=0,drive=drive,extra_min=0,paid=0,empty=miles,cost_rate=v.cost_mile,payout=0,hourly=hourly)
    baseline.update(kind='LEAVE_EMPTY',certainty='BASELINE',booking_id=None,feasible=datetime.fromisoformat(baseline['arrive_at'])<=deadline)
    def annotate(x):
        x['incremental_net_cents']=x['driver_net_cents']-baseline['driver_net_cents']
        x['incremental_value_cents']=x['time_adjusted_value_cents']-baseline['time_adjusted_value_cents']
        x['empty_miles_avoided10']=baseline['empty_miles10']-x['empty_miles10']
        return x
    choices=[annotate(baseline)]
    # Existing committed time windows are hard constraints. Also avoid displacing any future reservation
    # after return by checking against its start; repositioning from home to the next ride is NOT modeled.
    def clear(until,exclude=None):
        return not any(r['id']!=exclude and datetime.fromisoformat(r['start'])<until and datetime.fromisoformat(r['end'])>ready for r in reservations)
    baseline['feasible']=baseline['feasible'] and clear(datetime.fromisoformat(baseline['arrive_at']))
    for b in bookings:
        status=b.get('status')
        if status!='REQUESTED' and not(status=='ASSIGNED' and b.get('driver_id')==driver_id): continue
        if b.get('airport')!=airport or b.get('direction')!='FROM_AIRPORT' or b.get('zone') not in CORRIDOR: continue
        z=b['zone']; paid,leg_drive=CORRIDOR[z]
        if paid>miles or b.get('vehicle')!=vehicle or int(b.get('seats',0))>v.seats or int(b.get('bags',0))>v.bags: continue
        if int(b.get('seats',0))==v.seats and vehicle in ('XL','SUV') and int(b.get('bags',0))>v.bags-1: continue
        if int(b.get('stops',0)) or int(b.get('stop_wait_min',0)): continue # no detour estimates yet
        pickup=datetime.fromisoformat(b['pickup_at']); delta=(pickup-ready).total_seconds()
        if delta<STAGING_MIN*60 or delta>max_wait*60: continue
        wait=ceildiv(int(delta+0.999999),60)
        duration=max(leg_drive,int(b['duration_min']))
        extra=duration-leg_drive+RESERVATION_BUFFER # stage/unload and safety buffer
        x=metrics(ready=ready,wait=wait,drive=drive,extra_min=extra,paid=paid,empty=miles-paid,cost_rate=v.cost_mile,payout=int(b['driver_payout_cents']),hourly=hourly)
        finish=datetime.fromisoformat(x['arrive_at'])
        if finish>deadline or not clear(finish,b['id'] if status=='ASSIGNED' else None): continue
        x.update(kind='FULL_RETURN' if paid==miles else 'PARTIAL_RETURN',certainty='ASSIGNED_TO_YOU' if status=='ASSIGNED' else 'BOOKING_REQUEST_AVAILABLE',booking_id=b['id'],dropoff_zone=z,pickup_at=b['pickup_at'],customer_fare_cents=int(b['fare_cents']),feasible=True)
        choices.append(annotate(x))
    # Existing commitments cannot be abandoned by a recommendation. If the driver has an assigned
    # overlapping booking not represented here, no discretionary recommendation is safe.
    committed=[x for x in choices if x['certainty']=='ASSIGNED_TO_YOU']
    feasible=[x for x in choices if x['feasible'] and (x['kind']=='LEAVE_EMPTY' or x['incremental_value_cents']>=min_incremental)]
    if committed: recommended=max(committed,key=lambda x:x['time_adjusted_value_cents'])
    else: recommended=max(feasible,key=lambda x:x['time_adjusted_value_cents'],default=None)
    # If a committed reservation blocks baseline, don't invent an alternative if it wasn't compatible.
    if not baseline['feasible'] and not committed: recommended=None
    return {'policy_version':VERSION,'synthetic':True,'bookable':False,'airport':airport,'destination':destination,
            'recommended':recommended,'options':sorted(choices,key=lambda x:x['time_adjusted_value_cents'],reverse=True),
            'notice':'Advisory only. Requests may be taken or cancelled; route geometry and costs are modeled. Revalidate actual itinerary and reserve atomically before dispatch.'}

def discount_preview(*,vehicle,regular_transport_cents,pass_through_cents,incremental_miles10,incremental_min,hourly_cents=2000,max_discount_bps=3500):
    """Private quote preview only; use only after verified reposition plan in future live service.
    Marginal incremental driver time/cost plus platform floor. No change to existing fares.
    """
    v=VEHICLES[vehicle]
    for value,lower,upper in [(regular_transport_cents,1,1000000),(pass_through_cents,0,100000),(incremental_miles10,0,10000),(incremental_min,1,600),(hourly_cents,0,10000),(max_discount_bps,0,3500)]:
        if type(value) is not int or not lower<=value<=upper: raise ValueError('Invalid discount input')
    cost=ceildiv(incremental_miles10*v.cost_mile,10)
    required=cost+ceildiv(hourly_cents*incremental_min,60)
    target=regular_transport_cents-pct(regular_transport_cents,max_discount_bps)
    # Choose the smallest sustainable price at 10–15% commission, breaking ties toward driver.
    quotes=[]
    for rate in range(1000,1501,100):
        f=floor_fare(target,pass_through_cents,'FLASH',cost,incremental_min,commission_bps=rate)
        f=max(f,ceildiv(required*10000,10000-rate))
        s=settlement(f,pass_through_cents,'FLASH',cost,incremental_min,commission_bps=rate)
        while s['driver_payout_cents']<required:
            f+=1; s=settlement(f,pass_through_cents,'FLASH',cost,incremental_min,commission_bps=rate)
        if f<regular_transport_cents: quotes.append((f,rate,s))
    if not quotes: return {'viable':False,'bookable':False,'reason':'No sustainable discount at configured margin and earnings floors'}
    f,rate,s=min(quotes,key=lambda x:(x[0],x[1]))
    return {'viable':True,'bookable':False,'synthetic':True,'regular_total_cents':regular_transport_cents+pass_through_cents,
            'savings_cents':regular_transport_cents-f,'quote':s,'notice':'Marginal reposition scenario only. Verify intended movement, driver consent, capacity, actual schedule and package economics before publishing.'}
