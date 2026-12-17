# SPDX-License-Identifier: AGPL-3.0-only
"""Versioned, deterministic USD pricing. All distances in tenths of a mile; money in cents.
Sandbox route data only. No live fares, fees, insurance, driver or inventory verification.
"""
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

try:
    from .service_packages import get_package, VERSION as PACKAGE_VERSION
except ImportError:
    from service_packages import get_package, VERSION as PACKAGE_VERSION

VERSION='houston-sandbox-2026-12-v2'
@dataclass(frozen=True)
class Vehicle:
    seats:int; bags:int; base:int; mile:int; minute:int; minimum:int; cost_mile:int
VEHICLES={
 'SEDAN':Vehicle(4,4,500,115,35,2400,40),
 'COMFORT':Vehicle(4,5,650,135,42,2900,48),
 'XL':Vehicle(6,6,850,155,48,3500,58),
 'SUV':Vehicle(6,8,1000,175,55,4000,65),
 'PREMIUM':Vehicle(4,4,1500,225,75,5500,85),
}
# Illustrative route inputs, not measured routes. Katy duration preserves v0.2 schedule fixtures.
ROUTES={'IAH':{'Katy':(450,60),'West Houston':(330,45),'Cypress':(310,45),'Sugar Land':(440,60),'Downtown':(220,35),'Clear Lake':(430,55),'League City':(490,65),'Texas City':(610,80),'Galveston':(710,90)},
        'HOU':{'Katy':(410,60),'West Houston':(300,45),'Cypress':(460,65),'Sugar Land':(280,40),'Downtown':(110,25),'Galveston':(420,55)}}
# Placeholder fees both directions; replace by signed airport agreement, effective date and direction.
AIRPORT_FEE={'IAH':300,'HOU':275}
COMMISSION={'PRIVATE':1500,'PREFERRED':1000,'PAIR':1200,'FLASH':1000,'POOL':1500,'FLEX':1200}
DISCOUNT={'PRIVATE':0,'PREFERRED':0,'PAIR':2000,'FLASH':3500,'POOL':2000,'FLEX':1500}
HOURLY_NET=2000; FIXED_PLATFORM_COST=400; MIN_MARGIN=100; STOP_FEE=200; STOP_WAIT_RATE=50

def ceildiv(a,b): return -(-a//b)
def pct(x,bps): return (x*bps+5000)//10000

def peak(pickup):
    local=pickup.astimezone(ZoneInfo('America/Chicago')); h=local.hour
    if h<5 or h>=23: return ('OVERNIGHT',800)
    if local.weekday()<5 and (6<=h<9 or 16<=h<19): return ('COMMUTE',800)
    return ('STANDARD',0)

def validate_int(value,lo,hi,name):
    if type(value) is not int or not lo<=value<=hi: raise ValueError(f'{name} must be an integer from {lo} to {hi}')
    return value

def settlement(fare,pass_through,mode,operating_cost,work_min,transaction_count=1,commission_bps=None,extra_platform_cost=0):
    rate=COMMISSION[mode] if commission_bps is None else commission_bps
    commission=pct(fare,rate); payout=fare-commission
    total=fare+pass_through
    processing=ceildiv(total*290,10000)+30*transaction_count
    fixed=FIXED_PLATFORM_COST*transaction_count+extra_platform_cost
    return dict(transport_cents=fare,pass_through_cents=pass_through,total_cents=total,commission_cents=commission,commission_bps=rate,
                driver_payout_cents=payout,driver_vehicle_cost_cents=operating_cost,driver_net_cents=payout-operating_cost,
                driver_net_hourly_cents=(payout-operating_cost)*60//work_min,processing_cents=processing,
                platform_cost_cents=fixed,platform_margin_cents=commission-processing-fixed,
                driver_floor_cents=operating_cost+ceildiv(HOURLY_NET*work_min,60),work_min=work_min)

def floor_fare(target,pass_through,mode,operating_cost,work_min,transaction_count=1,commission_bps=None,extra_platform_cost=0):
    def acceptable(f):
        s=settlement(f,pass_through,mode,operating_cost,work_min,transaction_count,commission_bps,extra_platform_cost)
        return s['driver_payout_cents']>=s['driver_floor_cents'] and s['platform_margin_cents']>=MIN_MARGIN*transaction_count
    # Conservative closed-form starting floor; rounding may require a few cents.
    c=COMMISSION[mode] if commission_bps is None else commission_bps
    driver=ceildiv((operating_cost+ceildiv(HOURLY_NET*work_min,60))*10000,10000-c)
    platform=ceildiv((FIXED_PLATFORM_COST*transaction_count+MIN_MARGIN*transaction_count+30*transaction_count+extra_platform_cost)*10000+pass_through*290,c-290)
    f=max(target,driver,platform)
    while not acceptable(f): f+=1
    return f

def calculate(*,vehicle,pickup,miles10,drive_min,seats,bags,stops=0,stop_wait_min=0,detour_miles10=0,detour_min=0,
              airport_fee=0,tolls=0,empty_miles10=None,empty_min=None,mode='PRIVATE',demand_bps=0,transaction_count=1,service_package='STANDARD'):
    """Only trusted service inputs may reach this function. Non-private modes are simulations until inventory is atomically reserved."""
    if vehicle not in VEHICLES or mode not in COMMISSION: raise ValueError('Unsupported vehicle or product')
    v=VEHICLES[vehicle]
    package=get_package(service_package,vehicle)
    if service_package!='STANDARD' and (mode!='PRIVATE' or transaction_count!=1): raise ValueError('Non-standard packages currently require a private ride')
    for x,lo,hi,n in [(miles10,1,5000,'miles10'),(drive_min,1,600,'drive_min'),(seats,1,v.seats,'seats'),(bags,0,v.bags,'bags'),(stops,0,5,'stops'),(stop_wait_min,0,180,'stop_wait_min'),(detour_miles10,0,1000,'detour_miles10'),(detour_min,0,180,'detour_min'),(airport_fee,0,10000,'airport_fee'),(tolls,0,20000,'tolls'),(demand_bps,0,1200,'demand_bps'),(transaction_count,1,6,'transaction_count')]: validate_int(x,lo,hi,n)
    if not stops and any([stop_wait_min,detour_miles10,detour_min]): raise ValueError('Stop details require a stop')
    if stop_wait_min>stops*60: raise ValueError('Maximum 60 minutes per stop')
    # Cargo tradeoff: maximum bag rating at full occupancy is reduced by one bag for XL/SUV; illustrative profiles only.
    if seats==v.seats and vehicle in ('XL','SUV') and bags>v.bags-1: raise ValueError('Vehicle luggage capacity exceeded at full occupancy')
    loaded=miles10+detour_miles10; driving=drive_min+detour_min
    # Default modeled positioning + unmatched return: 60% of route mileage/time. Must be calibrated.
    empty_miles10=ceildiv(miles10*60,100) if empty_miles10 is None else validate_int(empty_miles10,0,10000,'empty_miles10')
    empty_min=ceildiv(drive_min*60,100) if empty_min is None else validate_int(empty_min,0,1200,'empty_min')
    work=driving+stop_wait_min+empty_min+15+package.reserve_min # loading/staging allowance
    cost=ceildiv((loaded+empty_miles10)*v.cost_mile,10)
    band,peak_bps=peak(pickup); uplift=min(2000,peak_bps+demand_bps)
    distance=ceildiv(loaded*v.mile,10); time=driving*v.minute
    metered=max(v.minimum,v.base+distance+time)
    peak_charge=pct(metered,uplift)
    extras=stops*STOP_FEE+stop_wait_min*STOP_WAIT_RATE
    regular=metered+peak_charge+extras+package.fee_cents
    discount=pct(metered,DISCOUNT[mode]); target=regular-discount
    passthrough=airport_fee+tolls
    # Lower commission is preferred at equal price. If a higher take rate within the
    # published range enables a lower sustainable customer fare, select it transparently.
    rates=range(COMMISSION[mode],1501,100)
    fare,rate=min((floor_fare(target,passthrough,mode,cost,work,transaction_count,c,package.platform_cost_cents),c) for c in rates)
    s=settlement(fare,passthrough,mode,cost,work,transaction_count,rate,package.platform_cost_cents)
    s.update(policy_version=VERSION,mode=mode,vehicle=vehicle,seats=seats,bags=bags,airport_fee_cents=airport_fee,tolls_cents=tolls,
             loaded_miles10=loaded,empty_miles10=empty_miles10,drive_min=driving,duration_min=driving+stop_wait_min+package.reserve_min,
             service_package=service_package,package_policy_version=PACKAGE_VERSION,package_fee_cents=package.fee_cents,package_reserve_min=package.reserve_min,package_platform_cost_cents=package.platform_cost_cents,package_benefits=list(package.benefits),
             stop_wait_min=stop_wait_min,stops=stops,base_cents=v.base,distance_cents=distance,time_cents=time,
             minimum_adjustment_cents=metered-v.base-distance-time,peak_band=band,peak_bps=peak_bps,demand_bps=demand_bps,
             uplift_cents=peak_charge,stop_cents=extras,requested_discount_cents=discount,floor_adjustment_cents=fare-target,
             conditional=mode!='PRIVATE',synthetic=True)
    return s

def sandbox_quote(airport,zone,pickup,vehicle,seats,bags,stops,stop_wait_min,service_package='STANDARD'):
    miles,minutes=ROUTES[airport][zone]
    # Each requested stop models 2 additional miles and 5 driving minutes; no routing claim.
    return calculate(vehicle=vehicle,pickup=pickup,miles10=miles,drive_min=minutes,seats=seats,bags=bags,
                     stops=stops,stop_wait_min=stop_wait_min,detour_miles10=20*stops,detour_min=5*stops,airport_fee=AIRPORT_FEE[airport],service_package=service_package)

def scenario_options(airport,zone,pickup,vehicle='SEDAN',seats=1,bags=1):
    """Illustrative conditional options. No actual matched driver or other passenger exists.
    Pool is priced as one vehicle trip with two equal parties, each separately charged.
    Pair/flash use lower incremental deadhead assumptions only after network verification in production.
    """
    miles,minutes=ROUTES[airport][zone]; fee=AIRPORT_FEE[airport]
    base=dict(vehicle=vehicle,pickup=pickup,miles10=miles,drive_min=minutes,seats=seats,bags=bags,airport_fee=fee)
    private=calculate(**base)
    result={'private':private}
    for mode,ratio in [('PAIR',15),('FLASH',5),('FLEX',40),('PREFERRED',60)]:
        q=calculate(**base,mode=mode,empty_miles10=ceildiv(miles*ratio,100),empty_min=ceildiv(minutes*ratio,100))
        q['savings_cents']=max(0,private['total_cents']-q['total_cents']); q['offer_viable']=q['total_cents']<private['total_cents']
        result[mode.lower()]=q
    try:
        pool=calculate(**{**base,'seats':seats*2,'bags':bags*2,'airport_fee':fee*2},mode='POOL',stops=1,stop_wait_min=5,detour_miles10=30,detour_min=8,transaction_count=2)
        total=pool['total_cents']; shares=[ceildiv(total,2),total//2]; pool['party_totals_cents']=shares
        pool['offer_viable']=all(x<private['total_cents'] for x in shares)
        result['pool']=pool
    except ValueError: result['pool']=None
    return result
