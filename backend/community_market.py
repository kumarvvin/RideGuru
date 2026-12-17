# SPDX-License-Identifier: AGPL-3.0-only
"""Local-only v0.6 community marketplace. Synthetic data, no payment or provider calls.

Legacy commission pricing never enters this path. All currency is integer cents.
Single process transaction lock; durable storage and actual auth/coverage are future gates.
"""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from threading import RLock
import uuid
import re

from .app import Problem, dt, integer
from .eligibility import evaluate, DRIVER_FLAGS, VEHICLE_FLAGS, CLEAN_FLAGS
from .pricing import ROUTES, VEHICLES
from .schedule import plan

POLICY_VERSION = "community-simulation-v1"
OPERATING_FEE = 350  # illustrative cost allocation, not approved production fee
EXTERNAL_FEES = {"IAH": 300, "HOU": 275}  # placeholders, not current airport charges
# Sandbox risk threshold only: review, not a bid floor or crime conclusion.
REVIEW_UNDER = 500
MAX_REQUESTS = 100
MAX_INVITES = 8
DEMO_ACTORS = {
    "rider-a": ("rider-a", "passenger"),
    "rider-b": ("rider-b", "passenger"),
    "driver-a": ("driver-a", "driver"),
    "driver-b": ("driver-b", "driver"),
    "driver-unverified": ("driver-unverified", "driver"),
    "reviewer": ("reviewer", "reviewer"),
}

def synthetic_profile(now):
    expiry = (now + timedelta(days=100)).isoformat()
    return {
        "age": 35, "status": "APPROVED", "safety_hold": False,
        **{key: True for key in DRIVER_FLAGS},
        **{key: expiry for key in ("license_until", "background_until", "driving_record_until", "training_until")},
        "vehicle": {
            **{key: True for key in VEHICLE_FLAGS},
            **{key: expiry for key in ("insurance_until", "registration_until", "inspection_until")},
            "doors": 4, "passenger_seats": 4, "bag_capacity": 4,
            "bags_by_occupied_seats": {"1": 4, "2": 4, "3": 3, "4": 2},
            "model_year": now.year - 2, "approved_classes": ["SEDAN"],
            "airport_authorized_until": {"IAH": expiry, "HOU": expiry},
        },
        "cleanliness": {"checked_at": now.isoformat(), **{key: True for key in CLEAN_FLAGS}},
    }

def new_id():
    return str(uuid.uuid4())

def request_id(value):
    if not isinstance(value,str) or not re.fullmatch(r"[A-Za-z0-9_-]{8,80}",value):
        raise Problem(400,"request_id must be 8–80 letters, digits, underscores or hyphens")
    return value

def fields(body, required):
    if not isinstance(body,dict) or set(body) != set(required):
        raise Problem(400,"Unexpected or missing input fields; expected: "+", ".join(required))

def get_enum(value, choices, label):
    if not isinstance(value,str) or value not in choices:
        raise Problem(400,"Invalid "+label)
    return value

def breakdown(fare, airport):
    """Fund processing exactly under illustrative 2.9% + 30c per transaction.
    Iterative fixed point with integer rounding. No commission, no collective fare floor.
    No taxes, discounts, tips, tolls or actual settlement in this increment.
    """
    integer(fare, 0, 100_000, "driver_fare_cents")
    base = fare + EXTERNAL_FEES[airport] + OPERATING_FEE
    processing = 0
    # 2.9% is an illustrative processor rate. Round up conservatively.
    for _ in range(20):
        fee = ((base + processing) * 290 + 9999) // 10000 + 30
        if fee == processing:
            break
        processing = fee
    else:
        raise RuntimeError("Fee convergence failed")
    return {"driver_fare_cents":fare, "driver_payout_cents":fare,
            "commission_cents":0, "operating_fee_cents":OPERATING_FEE,
            "external_fee_cents":EXTERNAL_FEES[airport],
            "estimated_processing_cents":processing, "tax_cents":0,
            "total_cents":base+processing, "policy_version":POLICY_VERSION,
            "synthetic":True}

class CommunityMarket:
    def __init__(self, clock=lambda: datetime.now(timezone.utc)):
        self.clock=clock
        self._lock=RLock()
        self._requests={}
        self._invites={}
        self._offers={}
        self._schedules={}
        self._request_keys={}
        self._bid_keys={}
        self._profiles={name:synthetic_profile(clock()) for name in ("driver-a","driver-b")}
        self._events=[]

    def _event(self, kind, subject, actor):
        self._events.append({"type":kind,"subject":subject,"actor":actor,"at":self.clock().isoformat()})

    def _eligible(self, driver, ride):
        return not evaluate(self._profiles.get(driver),ride,self.clock())

    def _schedule(self, driver, rides, remove=()):
        try:
            return plan(self._schedules.get(driver,{"id":"schedule#"+driver,"version":0,"reservations":[]}),
                        rides,remove,self.clock())
        except ValueError as e:
            raise Problem(409,"Driver has a conflicting reservation") from e

    def _available(self, driver, ride):
        if not self._eligible(driver,ride):
            return False
        try:
            self._schedule(driver,[ride])
            return True
        except Problem:
            return False

    def _invite(self, ride):
        now=self.clock()
        # Real dispatch must use indexed, consented availability and location scope.
        # Synthetic drivers are Houston-local and available unless schedule conflicts.
        for driver in sorted(self._profiles)[:MAX_INVITES]:
            if self._available(driver,ride):
                iid=new_id()
                self._invites[iid]={"id":iid,"driver":driver,"request":ride["id"],
                                    "expires_at":min(now+timedelta(minutes=10),dt(ride["pickup_at"])),
                                    "active":True}

    def _request_view(self, ride):
        return deepcopy({k:v for k,v in ride.items() if k not in ("passenger","request_key")})

    def create(self, passenger, body):
        fields(body,("request_id","airport","zone","direction","pickup_at","vehicle","seats","bags"))
        key=request_id(body["request_id"])
        airport=get_enum(body["airport"],ROUTES,"airport")
        zone=get_enum(body["zone"],ROUTES[airport],"zone")
        direction=get_enum(body["direction"],("TO_AIRPORT","FROM_AIRPORT"),"direction")
        vehicle=get_enum(body["vehicle"],("SEDAN",),"vehicle (SEDAN only in v0.6)")
        pickup=dt(body["pickup_at"])
        seats=integer(body["seats"],1,4,"seats")
        bags=integer(body["bags"],0,4,"bags")
        if bags > {"1":4,"2":4,"3":3,"4":2}[str(seats)]:
            raise Problem(400,"Luggage exceeds modeled occupied-seat capacity")
        miles,minutes=ROUTES[airport][zone]
        requested=dict(airport=airport,zone=zone,direction=direction,vehicle=vehicle,
                       pickup_at=pickup.isoformat(),seats=seats,bags=bags,
                       distance_miles10=miles,duration_min=minutes)
        previous=self._request_keys.get((passenger,key))
        if previous:
            old=self._requests[previous]
            if any(old[k]!=v for k,v in requested.items()):
                raise Problem(409,"request_id reused with different details")
            return self._request_view(old)
        if not self.clock() < pickup <= self.clock()+timedelta(days=30):
            raise Problem(400,"Pickup must be within the next 30 days")
        if len(self._requests)>=MAX_REQUESTS:
            raise Problem(409,"Synthetic demo capacity reached; restart")
        ride={**requested,"id":new_id(),"passenger":passenger,"status":"REQUESTED","version":1,"synthetic":True}
        self._requests[ride["id"]]=ride
        self._request_keys[(passenger,key)]=ride["id"]
        self._invite(ride)
        self._event("REQUEST_CREATED",ride["id"],passenger)
        return self._request_view(ride)

    def _active_invite(self,driver,iid):
        invite=self._invites.get(iid)
        if not invite or invite["driver"]!=driver:
            raise Problem(404,"Invitation not found")
        ride=self._requests[invite["request"]]
        if not invite["active"] or invite["expires_at"]<=self.clock() or ride["status"]!="REQUESTED":
            raise Problem(409,"Invitation is no longer available")
        if not self._available(driver,ride):
            raise Problem(409,"Driver not eligible or unavailable")
        return invite,ride

    def invitations(self,driver):
        result=[]
        for iid,i in self._invites.items():
            if i["driver"]!=driver:
                continue
            try:
                _,r=self._active_invite(driver,iid)
            except Problem:
                continue
            # Coarse hour, corridor and party needs only. No rider ID, request ID,
            # exact pickup, airport flight, home address, existing bids or demographics.
            start=dt(r["pickup_at"]).replace(minute=0,second=0,microsecond=0)
            result.append({"invitation_id":iid,"airport":r["airport"],"zone":r["zone"],
                           "direction":r["direction"],"pickup_window_start":start.isoformat(),
                           "pickup_window_end":(start+timedelta(hours=1)).isoformat(),
                           "vehicle":r["vehicle"],"seats":r["seats"],"bags":r["bags"],
                           "distance_miles10":r["distance_miles10"],"duration_min":r["duration_min"],
                           "expires_at":i["expires_at"].isoformat()})
        return result

    def bid(self,driver,iid,body):
        fields(body,("request_id","driver_fare_cents"))
        key=request_id(body["request_id"])
        fare=integer(body["driver_fare_cents"],0,100_000,"driver_fare_cents")
        prior=self._bid_keys.get((driver,key))
        if prior:
            existing=self._offers[prior]
            if existing["invitation"]!=iid or existing["pricing"]["driver_fare_cents"]!=fare:
                raise Problem(409,"request_id reused with different offer")
            return self._offer_view(existing)
        i,r=self._active_invite(driver,iid)
        if any(o["invitation"]==iid and o["status"] in ("OFFERED","REVIEW_REQUIRED") for o in self._offers.values()):
            raise Problem(409,"One active offer per invitation")
        oid=new_id()
        offer={"id":oid,"request":r["id"],"driver":driver,"invitation":iid,
               "status":"REVIEW_REQUIRED" if fare<REVIEW_UNDER else "OFFERED",
               "pricing":breakdown(fare,r["airport"]),"expires_at":i["expires_at"]}
        self._offers[oid]=offer
        self._bid_keys[(driver,key)]=oid
        self._event("OFFER_CREATED",oid,driver)
        return self._offer_view(offer)

    def _offer_view(self,o):
        # Driver ID in sandbox is a pseudonymous label; no other offers disclosed to drivers.
        return deepcopy({"offer_id":o["id"],"driver_label":o["driver"],"status":o["status"],
                         "pricing":o["pricing"],"expires_at":o["expires_at"].isoformat()})

    def owner(self,rid,uid):
        r=self._requests.get(rid)
        if not r or r["passenger"]!=uid:
            raise Problem(404,"Ride not found")
        return r

    def passenger_offers(self,rid,uid):
        r=self.owner(rid,uid)
        if r["status"]!="REQUESTED": return []
        out=[]
        for o in self._offers.values():
            if o["request"]!=rid or o["status"]!="OFFERED" or o["expires_at"]<=self.clock():
                continue
            try:
                self._active_invite(o["driver"],o["invitation"])
            except Problem: continue
            out.append(self._offer_view(o))
        # No cheapest-wins ranking, no automatic assignment. Stable insertion order.
        return out

    def _close_market(self,rid,accepted=None):
        for i in self._invites.values():
            if i["request"]==rid: i["active"]=False
        for o in self._offers.values():
            if o["request"]==rid and o["id"]!=accepted and o["status"] in ("OFFERED","REVIEW_REQUIRED"):
                o["status"]="CLOSED"

    def accept(self,rid,uid,body):
        fields(body,("offer_id",))
        oid=body["offer_id"]
        if not isinstance(oid,str): raise Problem(400,"Invalid offer ID")
        r=self.owner(rid,uid)
        if r.get("accepted_offer_id")==oid and r["status"]=="ASSIGNED":
            return self._request_view(r)
        if r["status"]!="REQUESTED":
            raise Problem(409,"Ride unavailable")
        o=self._offers.get(oid)
        if not o or o["request"]!=rid:
            raise Problem(404,"Offer not found")
        if o["status"]!="OFFERED" or o["expires_at"]<=self.clock():
            raise Problem(409,"Offer is not eligible for acceptance")
        self._active_invite(o["driver"],o["invitation"])
        schedule=self._schedule(o["driver"],[r])
        # Same process lock covers all changes; no external payment is performed.
        self._schedules[o["driver"]]=schedule
        o["status"]="ACCEPTED"
        r.update(status="ASSIGNED",driver=o["driver"],accepted_offer_id=oid,
                 locked_pricing=deepcopy(o["pricing"]),version=r["version"]+1)
        self._close_market(rid,oid)
        self._event("SYNTHETIC_ASSIGNMENT",rid,uid)
        return self._request_view(r)

    def reviews(self):
        return [self._offer_view(o) for o in self._offers.values()
                if o["status"]=="REVIEW_REQUIRED" and o["expires_at"]>self.clock()]

    def review(self,reviewer,oid,body):
        fields(body,("decision","reason"))
        decision=get_enum(body["decision"],("APPROVE","REJECT"),"decision")
        reason=body["reason"]
        if not isinstance(reason,str) or not 8<=len(reason)<=250:
            raise Problem(400,"A review reason of 8–250 characters is required")
        o=self._offers.get(oid)
        if not o: raise Problem(404,"Offer not found")
        if o["status"]!="REVIEW_REQUIRED" or o["expires_at"]<=self.clock():
            raise Problem(409,"Offer no longer pending review")
        self._active_invite(o["driver"],o["invitation"])
        o.update(status="OFFERED" if decision=="APPROVE" else "REJECTED",review_reason=reason)
        self._event("OFFER_REVIEW_"+decision,oid,reviewer)
        return self._offer_view(o)

    def dispatch(self,method,path,actor,body):
        # Intentionally only called from community_local.py, never AWS handler.
        with self._lock:
            if path=="/health" and method=="GET":
                return 200,{"status":"ok","mode":"synthetic-community-only","policy":POLICY_VERSION}
            if not actor or actor[0] not in DEMO_ACTORS or DEMO_ACTORS[actor[0]]!=actor:
                raise Problem(401,"Synthetic identity required")
            uid,role=actor
            if path=="/requests" and role=="passenger":
                if method=="POST": return 201,self.create(uid,body)
                if method=="GET": return 200,[self._request_view(r) for r in self._requests.values() if r["passenger"]==uid]
            if path=="/invitations" and role=="driver" and method=="GET":
                return 200,self.invitations(uid)
            if path=="/assignments" and role=="driver" and method=="GET":
                return 200,[self._request_view(r) for r in self._requests.values()
                            if r["status"]=="ASSIGNED" and r.get("driver")==uid]
            if path=="/reviews" and role=="reviewer" and method=="GET":
                return 200,self.reviews()
            match=re.fullmatch(r"/(requests|invitations|reviews)/([a-f0-9-]{36})/(offers|accept|bid|decision)",path)
            if match:
                area,rid,action=match.groups()
                if area=="requests" and role=="passenger":
                    if action=="offers" and method=="GET":return 200,self.passenger_offers(rid,uid)
                    if action=="accept" and method=="POST":return 200,self.accept(rid,uid,body)
                if area=="invitations" and role=="driver" and action=="bid" and method=="POST":
                    return 201,self.bid(uid,rid,body)
                if area=="reviews" and role=="reviewer" and action=="decision" and method=="POST":
                    return 200,self.review(uid,rid,body)
            raise Problem(404,"Endpoint unavailable for this demo identity")
