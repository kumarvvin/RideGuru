# SPDX-License-Identifier: AGPL-3.0-only
"""Test-only airport party, equipment and stop models. No actual vehicle certification."""
from .app import Problem, integer

# Conservative illustrative occupied-seat luggage tables, subject to actual inspection.
CAPACITY = {
    "SEDAN": (4,4,3,2),
    "COMFORT": (5,5,4,4),
    "XL": (6,6,6,5,4,4),
    "SUV": (8,8,8,7,6,6),
    "PREMIUM": (4,4,3,3),
}
STOP_KINDS = ("FOOD","GROCERY","RESTROOM")
POLICIES = ("ANY","PREFERRED_FIRST","PREFERRED_ONLY")
EXPERIENCE_FIELDS = ("stops","child_seats","wheelchair_accessible","preferred_driver_id","preferred_policy")

def equipment(body):
    child=integer(body["child_seats"],0,2,"child_seats")
    wheelchair=body["wheelchair_accessible"]
    if type(wheelchair) is not bool:raise Problem(400,"Boolean wheelchair requirement required")
    return child,wheelchair

def request_details(body, saved):
    vehicle=body["vehicle"]
    if not isinstance(vehicle,str) or vehicle not in CAPACITY:raise Problem(400,"Unsupported vehicle class")
    seats=integer(body["seats"],1,len(CAPACITY[vehicle]),"seats")
    bags=integer(body["bags"],0,max(CAPACITY[vehicle]),"bags")
    exp=body.get("experience")
    if "experience" not in body:
        exp={"stops":[],"child_seats":0,"wheelchair_accessible":False,"preferred_driver_id":None,"preferred_policy":"ANY"}
    if not isinstance(exp,dict) or set(exp)!=set(EXPERIENCE_FIELDS):raise Problem(400,"Invalid experience requirements")
    child,wheelchair=equipment(exp)
    # One occupied wheelchair position uses an extra modeled seat/cargo allowance.
    occupied=seats+int(wheelchair)
    if child+int(wheelchair)>seats or (wheelchair and vehicle not in ("XL","SUV")) or occupied>len(CAPACITY[vehicle]):
        raise Problem(400,"Party exceeds modeled equipment/seat capacity")
    if bags>CAPACITY[vehicle][occupied-1]-int(wheelchair):
        raise Problem(400,"Luggage exceeds modeled occupied-seat capacity")
    stops=exp["stops"]
    if not isinstance(stops,list) or len(stops)>2:raise Problem(400,"At most two planned en-route stops")
    for stop in stops:
        if not isinstance(stop,dict) or set(stop)!=set(("kind","minutes")) or stop["kind"] not in STOP_KINDS:
            raise Problem(400,"Invalid stop")
        integer(stop["minutes"],5,30,"stop minutes")
    driver,policy=exp["preferred_driver_id"],exp["preferred_policy"]
    if policy not in POLICIES or (policy=="ANY" and driver is not None) or (policy!="ANY" and (not isinstance(driver,str) or driver not in saved)):
        raise Problem(400,"Choose a saved driver and explicit preference policy")
    details={"vehicle":vehicle,"seats":seats,"bags":bags}
    # Preserve identical legacy request shape, including idempotency.
    if child or wheelchair or stops or policy!="ANY":
        details.update(child_seats=child,wheelchair_accessible=wheelchair,stops=stops,
                       stop_extra_minutes=sum(s["minutes"]+10 for s in stops),stop_extra_miles10=50*len(stops),
                       preferred_driver_id=driver,preferred_policy=policy)
    return details

def fixture_profile(profile, vehicle, child, wheelchair):
    """Populate only from a reviewer-approved synthetic fixture."""
    cap=CAPACITY[vehicle]
    profile["vehicle"].update(passenger_seats=len(cap),bag_capacity=max(cap),
        bags_by_occupied_seats={str(i+1):b for i,b in enumerate(cap)},approved_classes=[vehicle],
        test_child_seats=child,test_wheelchair_accessible=wheelchair)
    return profile
