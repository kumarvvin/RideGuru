# SPDX-License-Identifier: AGPL-3.0-only
"""Local-only v0.6 community marketplace. Synthetic data, no payment or provider calls.

Legacy commission pricing never enters this path. All currency is integer cents.
Domain transaction lock; SQLite adapter provides durable local transactions. Actual auth/coverage are future gates.
"""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from threading import RLock
from contextlib import contextmanager
import uuid
import re
from hashlib import sha256

from .app import Problem, dt, integer
from .eligibility import evaluate, DRIVER_FLAGS, VEHICLE_FLAGS, CLEAN_FLAGS
from .pricing import ROUTES, VEHICLES
from . import itineraries
from . import fair_fares, driver_economics, rate_cards
from .subscriptions import DriverSubscriptions
from .driver_statement import DriverStatement
from .driver_today import DriverToday
from .trip_live import TripLive
from .ledger import PublicLedger
from .city_routes import ZONES, estimate
from .community_recovery import ACTIVE, OPEN, conflicts, travel_end, start, driver_guidance, connection_label
from .community_return import plan as return_advisory
from . import community_journey as journey

POLICY_VERSION = "community-simulation-v1"
PAYMENT_CHOICE_POLICY = "rideguru-payment-choice-v1"
# Requirements v5: no platform fee per ride; RideGuru is funded by driver subscriptions.
OPERATING_FEE = 0
EXTERNAL_FEES = {None: 0, "IAH": 300, "HOU": 275}  # placeholders, not current airport charges
# Sandbox risk threshold only: review, not a bid floor or crime conclusion.
REVIEW_UNDER = 500
# Storage ceiling for the whole sandbox, plus a per-rider limit on rides that are
# still open or underway, so one rider can't lock everyone else out (#45).
MAX_REQUESTS = 5000
MAX_OPEN_PER_RIDER = 20
MAX_INVITES = 8
# Idempotency keys are kept so retries stay safe. One person's activity must not
# block anyone else (#42): the limit is per person, and actions that finish or
# make a trip safe are never refused for capacity.
ACTION_KEYS_PER_PERSON = 2000
ACTION_KEYS_TOTAL = 100000
# A new ride gets up to 3 invitation rounds 10 minutes apart. If nobody offers,
# the search reopens about once an hour while pickup is more than an hour away,
# up to SEARCH_WINDOWS times in total, and the rider can reopen it sooner (#43).
SEARCH_ROUNDS = 3
SEARCH_WINDOWS = 48
SEARCH_WINDOW_GAP = timedelta(minutes=60)
PROTECTED_ACTIONS = {"complete", "cancel", "no-show", "release", "safety-report", "ack-pickup",
                     "verified-start", "driver-stage", "rider-stage", "issue-pin", "delay"}
DEMO_ACTORS = {
    "rider-a": ("rider-a", "passenger"),
    "rider-b": ("rider-b", "passenger"),
    "driver-a": ("driver-a", "driver"),
    "driver-b": ("driver-b", "driver"),
    # Larger and premium cars, so every class in "Choose a ride" has real drivers in the demo.
    "driver-c": ("driver-c", "driver"),
    "driver-d": ("driver-d", "driver"),
    "driver-unverified": ("driver-unverified", "driver"),
    "reviewer": ("reviewer", "reviewer"),
    # The co-op team in the admin console (backend/staff_console.py).
    "staff-admin": ("staff-admin", "reviewer"),
    "staff-support": ("staff-support", "reviewer"),
    "staff-safety": ("staff-safety", "reviewer"),
    "staff-ops": ("staff-ops", "reviewer"),
    "staff-treasurer": ("staff-treasurer", "reviewer"),
    "staff-membership": ("staff-membership", "reviewer"),
    "staff-auditor": ("staff-auditor", "reviewer"),
    # A staff account that isn't on the team yet: invite it from Team (#137).
    "staff-new": ("staff-new", "reviewer"),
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

def demo_class_profile(now, vehicle, classes):
    """A demo driver whose approved car fits other classes (synthetic fixture)."""
    from .community_experience import CAPACITY
    p = synthetic_profile(now)
    cap = CAPACITY[vehicle]
    p["vehicle"].update(passenger_seats=len(cap), bag_capacity=max(cap), approved_classes=list(classes),
                        bags_by_occupied_seats={str(i + 1): b for i, b in enumerate(cap)})
    return p

def new_id():
    return str(uuid.uuid4())


class NoArchive:
    """History of rides that left the working set. In memory there is none; SQLite provides one."""

    def rides(self, driver=None, passenger=None, status=None, limit=None):
        return []

    def entities(self, bucket, person=None):
        return []

    def completed_counts(self, since_day):
        return []

    def first_days(self):
        return {}

    def context(self, ride_ids):
        return {}

    def status_counts(self):
        return {}

    def money(self):
        return {}

    def completed_between(self, day_from, day_to):
        return []

    def entities_for(self, bucket, ride_ids):
        return []

    def search(self, filters, newest_first, limit):
        return 0, []

    def window_counts(self, since, before):
        return {}

    def people_index(self):
        return {}, set()

    def people(self):
        return {"riders": {}, "drivers": {}}


NO_ARCHIVE = NoArchive()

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

APP_FEE_PERCENT = 5  # in-app payment: the app keeps 5% of what the rider pays, to cover card costs
COLLECTIONS = ("IN_APP", "DIRECT")


def breakdown(fare, airport, suggested=None, collection=None):
    """What the rider pays and what the driver gets (PRICE-04).

    collection=None is the original model (signed-in mode until its payments
    support the choice): the driver keeps the whole fare and the rider pays
    itemized pass-through costs, including card processing funded exactly under
    an illustrative 2.9% + 30c (iterative fixed point, integer rounding).

    With a payment choice (quick demo), the rider pays the fare plus trip
    insurance and the airport fee, the same however they pay:
    - IN_APP: the rider pays through the app; the app keeps APP_FEE_PERCENT of
      that payment to cover card costs and the driver gets the rest.
    - DIRECT: the rider pays the driver (cash, Zelle, ...). The driver keeps it
      all and owes the co-op the pass-through costs (added to their next
      subscription bill).
    """
    integer(fare, 0, 100_000, "driver_fare_cents")
    if collection is not None:
        if collection not in COLLECTIONS:
            raise Problem(400, "collection must be IN_APP or DIRECT")
        passthrough = EXTERNAL_FEES[airport] + OPERATING_FEE + fair_fares.TRIP_INSURANCE_CENTS
        total = fare + passthrough
        fee = (total * APP_FEE_PERCENT + 99) // 100 if collection == "IN_APP" else 0
        out = {"driver_fare_cents":fare, "driver_payout_cents":fare-fee,
               "commission_cents":0, "operating_fee_cents":OPERATING_FEE,
               "insurance_cents":fair_fares.TRIP_INSURANCE_CENTS,
               "external_fee_cents":EXTERNAL_FEES[airport],
               "estimated_processing_cents":0, "app_fee_cents":fee, "app_fee_percent":APP_FEE_PERCENT if fee else 0,
               "collection":collection, "owed_to_coop_cents":passthrough if collection == "DIRECT" else 0,
               "tax_cents":0, "total_cents":total, "policy_version":PAYMENT_CHOICE_POLICY,
               "fare_policy_version":fair_fares.POLICY_VERSION, "synthetic":True}
        if suggested is not None:
            out.update(suggested_fare_cents=suggested, driver_raise_cents=fare-suggested)
        return out
    base = fare + EXTERNAL_FEES[airport] + OPERATING_FEE + fair_fares.TRIP_INSURANCE_CENTS
    processing = 0
    # 2.9% is an illustrative processor rate. Round up conservatively.
    for _ in range(20):
        fee = ((base + processing) * 290 + 9999) // 10000 + 30
        if fee == processing:
            break
        processing = fee
    else:
        raise RuntimeError("Fee convergence failed")
    out = {"driver_fare_cents":fare, "driver_payout_cents":fare,
           "commission_cents":0, "operating_fee_cents":OPERATING_FEE,
           "insurance_cents":fair_fares.TRIP_INSURANCE_CENTS,
           "external_fee_cents":EXTERNAL_FEES[airport],
           "estimated_processing_cents":processing, "tax_cents":0,
           "total_cents":base+processing, "policy_version":POLICY_VERSION,
           "fare_policy_version":fair_fares.POLICY_VERSION, "synthetic":True}
    if suggested is not None:
        out.update(suggested_fare_cents=suggested, driver_raise_cents=fare-suggested)
    return out

# Imported here: trip_contact uses fields() and new_id() defined above.
from .trip_contact import TripContact  # noqa: E402
from .trip_share import TripShare  # noqa: E402
from .travel_profiles import TravelProfiles  # noqa: E402
from .saved_places import SavedPlaces  # noqa: E402
from .pickup_notes import PickupNotes  # noqa: E402
from .dropoff_change import DropoffChange  # noqa: E402
from .emergency import Emergency  # noqa: E402
from .rider_blocks import RiderBlocks  # noqa: E402
from .ride_extras import RideExtras  # noqa: E402
from .shared_rides import SharedRides  # noqa: E402
from .empty_legs import EmptyLegs  # noqa: E402
from .quotes import Quotes  # noqa: E402
from .payment_choice import PaymentChoice  # noqa: E402
from .tips import Tips  # noqa: E402
from .staff_console import StaffConsole  # noqa: E402
from .guest_bookings import GuestBookings  # noqa: E402
from .staff_team import StaffTeam  # noqa: E402
from .ops_workbench import OpsWorkbench, booking_ref  # noqa: E402
from .case_queue import CaseQueue  # noqa: E402
from .finance_reconcile import FinanceReconcile  # noqa: E402
from .service_policy import ServicePolicy  # noqa: E402
from .driver_business import DriverBusiness  # noqa: E402
from .driver_verification import DriverVerification  # noqa: E402
from .vehicles import DriverVehicles  # noqa: E402
from .flight_tracking import FlightTracking  # noqa: E402


class CommunityMarket(DriverToday, GuestBookings, StaffTeam, OpsWorkbench, CaseQueue, FinanceReconcile, ServicePolicy, StaffConsole, DriverBusiness, DriverVehicles, DriverVerification, FlightTracking, PaymentChoice, Tips, Quotes, EmptyLegs, SharedRides, TripContact, TripShare, PublicLedger, DriverSubscriptions, DriverStatement, TripLive, TravelProfiles, SavedPlaces, PickupNotes, DropoffChange, Emergency, RiderBlocks, RideExtras):
    def __init__(self, clock=lambda: datetime.now(timezone.utc)):
        self.clock=clock
        self._lock=RLock()
        self._requests={}
        self._itineraries={}
        self._messages={}
        self._share_links={}
        self._share_groups={}
        self._empty_legs={}
        self._pay_settings={}
        self._staff={}
        self._staff_requests={}
        self._case_assignments={}
        self._case_work={}
        self._finance_reviews={}
        self._service_policies={}
        self._guest_bookings={}
        self._businesses={}
        self._customers={}
        self._proposals={}
        self._blocks={}
        self._verifications={}
        self._vehicles={}
        self._travel_profiles={}
        self._saved_places={}
        self._pickup_notes={}
        self._emergency_contacts={}
        self._sos_alerts={}
        self._rider_blocks={}
        self._staff_audit={}
        self._trip_points={}
        self._invites={}
        self._offers={}
        self._action_keys={}
        self._released={}
        self._original_requests={}
        self._request_keys={}
        self._bid_keys={}
        self._profiles={name:synthetic_profile(clock()) for name in ("driver-a","driver-b")}
        self._profiles["driver-c"]=demo_class_profile(clock(),"SUV",("SUV","XL"))
        self._profiles["driver-d"]=demo_class_profile(clock(),"PREMIUM",("PREMIUM","COMFORT"))
        self._events=[]
        self._archive=None
        self._by_driver=None
        self._invited=None
        # True while serving a read (set by SQLiteMarket): lookups may use indexes built once.
        self._read_phase=False
        # False only when the store knows nothing changed since the last full refresh, moments ago.
        self._maintenance_due=True
        # Only pre-approved synthetic demo identities start with consent.
        self._availability={name:{"available":True,"until":(clock()+timedelta(days=30)).isoformat(),"version":1}
                            for name in self._profiles}
        self._dispatch_state={}
        self._journeys={}
        self._cases={}

    def _role(self,uid):
        return DEMO_ACTORS.get(uid,(None,None))[1]

    def _admit_action(self, uid, action):
        """Refuse a new idempotency key only when this person has used too many."""
        if action in PROTECTED_ACTIONS:
            return
        if len(self._action_keys) >= ACTION_KEYS_TOTAL:
            raise Problem(409, "Synthetic action capacity reached")
        if sum(1 for k in self._action_keys if k[0] == uid) >= ACTION_KEYS_PER_PERSON:
            raise Problem(409, "Synthetic action capacity reached for this account")

    def _event(self, kind, subject, actor):
        self._events.append({"event_id":new_id(),"type":kind,"subject":subject,"actor":actor,"at":self.clock().isoformat()})

    def _eligible(self, driver, ride):
        return not evaluate(self._profiles.get(driver),ride,self.clock())

    def _archived(self):
        """Rides finished long ago, kept in the database (read-only copies)."""
        return self._archive or NO_ARCHIVE

    @contextmanager
    def _with_history(self, rides):
        """Lay archived rides and their records back in place while views are built, then remove them."""
        added = []
        for bucket, items in self._archived().context([r["id"] for r in rides]).items():
            target = getattr(self, bucket)
            for k, v in items.items():
                if k not in target:
                    target[k] = v
                    added.append((target, k))
        try:
            yield
        finally:
            for target, k in reversed(added):
                target.pop(k, None)

    @contextmanager
    def _driver_index(self):
        """Look up each driver's rides from one pass over all rides, while nothing reassigns them.
        Without it, checking every invitation rescanned every ride: quadratic as bookings grow."""
        if self._by_driver is not None:
            yield
            return
        index = {}
        for r in self._requests.values():
            if r.get("driver"):
                index.setdefault(r["driver"], []).append(r)
        self._by_driver = index
        try:
            yield
        finally:
            self._by_driver = None

    def _rides_of(self, driver):
        if self._by_driver is None and self._read_phase:
            self._by_driver = {}
            for r in self._requests.values():
                if r.get("driver"):
                    self._by_driver.setdefault(r["driver"], []).append(r)
        return self._by_driver.get(driver, ()) if self._by_driver is not None else \
            [r for r in self._requests.values() if r.get("driver")==driver]

    def _searching(self, rid):
        """Does this ride have an active invitation? (indexed while serving a read)"""
        if self._invited is None and self._read_phase:
            self._invited = {i["request"] for i in self._invites.values() if i["active"]}
        if self._invited is not None:
            return rid in self._invited
        return any(i["request"]==rid and i["active"] for i in self._invites.values())

    def _drop_indexes(self):
        self._by_driver = None
        self._invited = None

    def _driver_rides(self, driver, exclude=None):
        return [r for r in self._rides_of(driver) if r.get("driver")==driver
                and r["status"] in ACTIVE and r["id"]!=exclude]

    def _itinerary(self,driver,exclude=None):
        rides=self._collapse_shared(self._driver_rides(driver,exclude))
        completed=[r for r in self._rides_of(driver) if r.get("driver")==driver
                   and r["status"]=="COMPLETED" and self.clock()-dt(r["completed_at"])<timedelta(hours=24)]
        if completed:
            rides.append(max(completed,key=lambda r:dt(r["completed_at"])))
        return rides

    def _available(self, driver, ride):
        if self._rider_blocked(ride.get("passenger"), driver):
            return False  # #94: this rider blocked this driver; never matched again
        if not self._verified(driver):
            return False  # license and work authorization must be current
        if not self._collection_ok(driver, ride):
            return False  # this driver only takes the other way of paying
        if not self._business_ok(driver, ride):
            return False  # the owner's business rules (marketplace, blocks, hours, day limit)
        consent=self._availability.get(driver,{})
        offline=not consent.get("available") or dt(consent["until"])<=self.clock() or dt(consent["until"])<dt(ride["pickup_at"])+timedelta(minutes=ride["duration_min"])
        if offline and not self._owner_booked(driver, ride):
            return False
        if driver in self._released.get(ride["id"],set()):
            return False
        if not self._eligible(driver,ride) or dt(ride["pickup_at"])<=self.clock():
            return False
        if any(x.get("pickup_change_pending") or x.get("no_show_reported") for x in self._driver_rides(driver,ride["id"])):
            return False
        candidate={**ride,"status":"ASSIGNED"}
        return not conflicts(self._itinerary(driver,ride["id"])+[candidate],self.clock())

    def availability(self,driver,body=None):
        current=self._availability.get(driver,{"available":False,"until":None,"version":0})
        if body is None:
            return deepcopy({**current,"effective":bool(current["available"] and dt(current["until"])>self.clock())})
        fields(body,("available","until","expected_version","request_id"))
        key=(driver,"availability","set",request_id(body["request_id"]))
        prior=self._action_keys.get(key)
        if prior:
            if prior[0]!=body: raise Problem(409,"Request ID reused with different availability")
            return deepcopy(prior[1])
        self._admit_action(driver,"availability")
        if driver not in self._profiles:raise Problem(403,"Approved synthetic profile required")
        if body["available"] is True and not self._verified(driver):raise Problem(403,"Finish verification first: license and work authorization")
        if type(body["available"]) is not bool:raise Problem(400,"Boolean availability required")
        if integer(body["expected_version"],0,1000000,"expected_version")!=current["version"]:
            raise Problem(409,"Availability changed; refresh")
        until=None
        if body["available"]:
            until=dt(body["until"])
            if not self.clock()<until<=self.clock()+timedelta(days=30):
                raise Problem(400,"Availability must end within 30 days")
            until=until.isoformat()
        elif body["until"] is not None:
            raise Problem(400,"Offline availability must have null until")
        self._availability[driver]={"available":body["available"],"until":until,"version":current["version"]+1}
        self._expire_market()
        self._event("DRIVER_AVAILABILITY_UPDATED",driver,driver)
        result=self.availability(driver)
        self._action_keys[key]=(deepcopy(body),deepcopy(result))
        return result

    def _expire_market(self):
        # Checking invitations reassigns no ride, so one index of drivers' rides serves the pass.
        with self._driver_index():
            for i in self._invites.values():
                if i["active"]:
                    try:self._active_invite(i["driver"],i["id"])
                    except Problem:i["active"]=False
        for o in self._offers.values():
            if o["status"] in ("OFFERED","REVIEW_REQUIRED") and not self._invites[o["invitation"]]["active"]:
                o["status"]="CLOSED"

    def _set_dispatch_proximity(self, observations=None):
        """Trusted local simulator only; not an API route or persisted setting.

        Replace/clear the snapshot atomically. In the absence of explicit
        independently consented synthetic observations, ordinary dispatch runs.
        """
        from .dispatch_proximity import DispatchProximity
        with self._lock:
            self._dispatch_proximity = None
            self._dispatch_proximity_result = None
            if observations is not None:
                try:
                    self._dispatch_proximity = DispatchProximity(
                        observations, now=self.clock(), availability=self._availability)
                except Exception:
                    # Optional fixture/index boundary only. Never retain an old snapshot
                    # if replacement fails; authoritative dispatch checks run independently.
                    pass

    def _install_redis_dispatch_snapshot(self, snapshot):
        """Trusted simulator only; Redis prefetch MUST already be complete."""
        from .redis_dispatch_proximity import RedisDispatchProximity
        if snapshot is not None and type(snapshot) is not RedisDispatchProximity:
            raise ValueError("Redis prefetch snapshot required")
        with self._lock:
            self._dispatch_proximity = snapshot
            self._dispatch_proximity_result = None

    def _invitation_candidates(self, ride, round_number):
        drivers = sorted(self._profiles)
        proximity = getattr(self, "_dispatch_proximity", None)
        if proximity is not None:
            from .redis_dispatch_proximity import RedisDispatchProximity
            # Redis represents idle discovery, not a driver's future schedule.
            # Do not expose an occupied driver's location as a discovery hint.
            # Residual candidates still use all existing eligibility/itinerary rules.
            scoped_drivers = drivers
            if isinstance(proximity, RedisDispatchProximity):
                occupied = {r.get("driver") for r in self._requests.values()
                            if r.get("status") in ("ASSIGNED", "IN_PROGRESS")}
                scoped_drivers = [d for d in drivers if d not in occupied]
            result = proximity.partition(ride, now=self.clock(), driver_ids=scoped_drivers,
                                         availability=self._availability)
            # Proximity candidates are evaluated first, but no geographical
            # exclusion: check every residual driver to preserve future bookings,
            # preferred/owned clients and drivers without fresh location consent.
            near = set(result.near)
            drivers = list(result.near) + [d for d in drivers if d not in near]
            # Internal anonymous diagnostics only; never persisted or returned via API.
            self._dispatch_proximity_result = {
                "source": result.source, "nearby_count": len(result.near),
                "examined": result.examined}
        # Keep the original sorted order for business and fair invitation rules.
        candidates = sorted(d for d in drivers if self._available(d, ride))
        return self._business_candidates(ride, round_number, candidates)

    def _invite(self, ride, reset=True):
        now=self.clock()
        rid=ride["id"]
        state=self._dispatch_state.get(rid,{"rounds":0})
        self._dispatch_state[rid]={**state,"rounds":1 if reset else state["rounds"]+1,
                                  "next_retry_at":(now+timedelta(minutes=10)).isoformat()}
        # A reviewed anomalous fare is approved for its original driver only.
        # A replacement needs a separate review flow; fail closed in this slice.
        if ride["status"]=="RECOVERY_PENDING" and ride["locked_pricing"]["driver_fare_cents"]<REVIEW_UNDER:
            return
        # Optional synthetic proximity partition never excludes a driver.
        # The existing eligibility, business scope and fair ordering remain authoritative.
        candidates=self._invitation_candidates(ride,self._dispatch_state[rid]["rounds"])
        # Prefer not-yet-invited eligible drivers. Stable per-request hash ordering
        # avoids repeatedly excluding higher-sorted account IDs. No price or
        # protected-trait ranking. Preferred-only/first candidates remain scoped
        # by the subclass; every candidate still undergoes eligibility checks.
        seen={i["driver"] for i in self._invites.values() if i["request"]==rid}
        candidates=sorted(candidates,key=lambda d:(d in seen,sha256((rid+":"+d).encode()).digest()))
        for driver in candidates[:MAX_INVITES]:
            if self._available(driver,ride):
                iid=new_id()
                self._invites[iid]={"id":iid,"driver":driver,"request":ride["id"],
                                    "expires_at":min(now+timedelta(minutes=10),dt(ride["pickup_at"])),
                                    "active":True}

    def _request_view(self, ride, share_readiness=True):
        result=deepcopy({k:v for k,v in ride.items() if k not in ("passenger","request_key","flight_observed_at","delay_observed_at","preferred_driver_id","flight","trip_vehicle","booked_by")})
        result["booking_ref"]=booking_ref(ride["id"])
        if ride.get("flight"):
            result["flight"]=self._flight_view(ride)
        if ride["status"] in OPEN:
            state=self._dispatch_state.get(ride["id"],{"rounds":0})
            active=self._searching(ride["id"])
            exhausted=state["rounds"]>=SEARCH_ROUNDS
            manual=exhausted and not active and self._search_can_reopen(ride,state,self.clock())
            result["dispatch_status"]=("SEARCHING" if active else
                "SUPPORT_REQUIRED" if (exhausted and not manual) or dt(ride["pickup_at"])<=self.clock() else "AWAITING_RETRY")
            result["dispatch_rounds"]=state["rounds"]
            if manual:
                result["search_again_available"]=True
                if self._search_can_reopen(ride,state,self._next_window_at(state)):
                    result["next_search_at"]=self._next_window_at(state).isoformat()
        sharing=self._sharing_view(ride)
        if sharing:
            result["sharing"]=sharing
        if ride["status"] in ("ASSIGNED","IN_PROGRESS"):
            # Explicitly fabricated pickup identity, never a claim of real verification.
            driver=ride.get("driver")
            result["pickup_identity"]={"driver_label":driver,"vehicle_class":ride["vehicle"],
                                       "sample_plate":"DEMO-"+driver.rsplit("-",1)[-1].upper(),
                                       "synthetic":True}
        if ride.get("trip_profile"):
            result["trip_profile"]=dict(ride["trip_profile"])
        result.pop("rider_ready",None)   # live_fields adds it back, and only for the current driver
        if ride["status"] in ("ASSIGNED","IN_PROGRESS","COMPLETED"):
            result.update(journey.state_view(self._journeys.get(ride["id"]),self.clock()))
            result.update(self.live_fields(ride,result))
            if ride.get("driver"):
                result["driver_card"]=self.driver_card(ride["driver"],ride)
            result["safety_review_required"]=self._safety_block(ride["id"])
            if not share_readiness:
                result.pop("passenger_stage",None);result.pop("passenger_stage_stale",None)
        return result

    def _search_can_reopen(self, ride, state, at):
        """Whether another search window may open at `at` for a still-unmatched ride."""
        return (ride["status"]=="REQUESTED" and state.get("windows",1)<SEARCH_WINDOWS
                and dt(ride["pickup_at"])-at>SEARCH_WINDOW_GAP)

    def _next_window_at(self, state):
        # next_retry_at is 10 minutes after the last round; the next window opens an hour after that round.
        return dt(state["next_retry_at"])-timedelta(minutes=10)+SEARCH_WINDOW_GAP

    def _open_search_window(self, ride):
        state=self._dispatch_state.get(ride["id"],{"rounds":0})
        self._dispatch_state[ride["id"]]={**state,"windows":state.get("windows",1)+1}
        self._close_market(ride["id"])
        self._invite(ride,reset=True)

    def search_again(self, uid, rid, body):
        """Rider asks to look for drivers now instead of waiting for the next window."""
        def operation(r):
            if r["status"]!="REQUESTED":
                raise Problem(409,"This ride isn't waiting for offers")
            if any(i["request"]==rid and i["active"] for i in self._invites.values()):
                raise Problem(409,"Already looking for drivers")
            state=self._dispatch_state.get(rid,{"rounds":0})
            if state["rounds"]<SEARCH_ROUNDS:
                raise Problem(409,"Still looking; the next round starts automatically")
            if not self._search_can_reopen(r,state,self.clock()):
                raise Problem(409,"Search limit reached or pickup is too close; contact support")
            self._open_search_window(r)
            r["version"]+=1
            self._event("DISPATCH_SEARCH_AGAIN",rid,uid)
            return self._receipt(r)
        return self._mutate(uid,rid,"search-again",body,(),operation)

    def dispatch_cycle(self):
        self._expire_market()
        retried=0
        invited={i["request"] for i in self._invites.values() if i["active"]}   # one pass, not one per ride
        for ride in self._requests.values():
            if ride["status"] not in OPEN or dt(ride["pickup_at"])<=self.clock():
                continue
            state=self._dispatch_state.get(ride["id"],{"rounds":0,"next_retry_at":self.clock().isoformat()})
            if ride["id"] in invited:
                continue
            if state["rounds"]>=SEARCH_ROUNDS:
                if self._next_window_at(state)>self.clock() or not self._search_can_reopen(ride,state,self.clock()):
                    continue
                self._open_search_window(ride)
                self._refresh_recovery(ride)
                self._event("DISPATCH_WINDOW_REOPENED",ride["id"],"system")
                retried+=1
                continue
            if dt(state["next_retry_at"])>self.clock():
                continue
            self._invite(ride,reset=False)
            self._refresh_recovery(ride)
            self._event("DISPATCH_RETRY",ride["id"],"system")
            retried+=1
        return {"retried":retried,"open_requests":sum(r["status"] in OPEN for r in self._requests.values())}


    def _request_details(self, passenger, body):
        fields(body,("request_id","airport","zone","direction","pickup_at","vehicle","seats","bags"))
        vehicle=get_enum(body["vehicle"],("SEDAN",),"vehicle (SEDAN only in v0.6)")
        seats=integer(body["seats"],1,4,"seats")
        bags=integer(body["bags"],0,4,"bags")
        if bags > {"1":4,"2":4,"3":3,"4":2}[str(seats)]:
            raise Problem(400,"Luggage exceeds modeled occupied-seat capacity")
        return dict(vehicle=vehicle,seats=seats,bags=bags)

    def create(self, passenger, body, route=None, price_mode="OFFERS", pay_with=None, preferred=None, flight=None, comfort=None):
        """route (from itineraries, never from the client body): exact points and their estimate."""
        destination = None
        if isinstance(body, dict) and body.get("direction") == "CITY":
            destination = get_enum(body.get("destination_zone"), ZONES, "destination area")
            # Two addresses in the same area are fine; two test places in one area aren't a trip.
            if body.get("airport") is not None or (destination == body.get("zone") and route is None):
                raise Problem(400, "Choose two different city areas without an airport")
            body = {k:v for k,v in body.items() if k != "destination_zone"}
        details=self._request_details(passenger,body)
        key=request_id(body["request_id"])
        pickup=dt(body["pickup_at"])
        if destination is not None:
            airport, direction = None, "CITY"
            zone = get_enum(body["zone"], ZONES, "pickup area")
            miles, minutes = (route["miles10"], route["minutes"]) if route else estimate(zone, destination)
            details["destination_zone"] = destination
        else:
            airport=get_enum(body["airport"],ROUTES,"airport")
            zone=get_enum(body["zone"],ROUTES[airport],"zone")
            direction=get_enum(body["direction"],("TO_AIRPORT","FROM_AIRPORT"),"direction")
            miles,minutes=(route["miles10"], route["minutes"]) if route else ROUTES[airport][zone]
        if route:
            details.update(pickup_point=dict(route["pickup"]), dropoff_point=dict(route["dropoff"]))
        if price_mode == "BOOK_NOW":
            details["price_mode"] = "BOOK_NOW"
        if pay_with is not None:
            details["pay_with"] = pay_with
        if preferred is not None:
            details["preferred_driver_id"], details["preferred_policy"] = preferred
        if comfort:
            details["comfort"] = dict(comfort)  # requests to the driver; never priced or used to choose drivers
        if flight is not None:
            if direction == "CITY":
                raise Problem(400, "A flight goes with an airport ride")
            self._attach_flight(details, flight, airport, direction, pickup)
        requested=dict(airport=airport,zone=zone,direction=direction,pickup_at=pickup.isoformat(),
                       distance_miles10=miles+details.get("stop_extra_miles10",0),
                       duration_min=minutes+details.get("stop_extra_minutes",0),**deepcopy(details))
        previous=self._request_keys.get((passenger,key))
        if previous:
            old=self._requests[previous]
            if self._original_requests[previous]!=requested:
                raise Problem(409,"request_id reused with different details")
            return self._request_view(old)
        if not self.clock() < pickup <= self.clock()+timedelta(days=30):
            raise Problem(400,"Pickup must be within the next 30 days")
        if sum(r["passenger"]==passenger and r["status"] in OPEN|ACTIVE for r in self._requests.values())>=MAX_OPEN_PER_RIDER:
            raise Problem(409,f"You have {MAX_OPEN_PER_RIDER} rides open; cancel or finish one first")
        # #140: the service rules in effect now (areas, car types, booking window, open rides); kept on the ride.
        service_version=self.check_new_booking(requested,requested.get("vehicle"),pickup,passenger)
        if len(self._requests)>=MAX_REQUESTS:
            raise Problem(409,"Synthetic demo capacity reached; reset synthetic database after stopping server")
        ride={**requested,"id":new_id(),"passenger":passenger,"status":"REQUESTED","version":1,"synthetic":True,
              "created_at":self.clock().isoformat(),
              "rate_card_version":rate_cards.current(self.clock())["version"],"service_policy_version":service_version}
        if ride.get("price_mode")=="BOOK_NOW":
            # Fixed price from the public rate card; the first driver to accept it gets the ride.
            ride["book_now_fare_cents"]=fair_fares.suggested_fare(ride)
        self._requests[ride["id"]]=ride
        self._original_requests[ride["id"]]=deepcopy(requested)
        self._request_keys[(passenger,key)]=ride["id"]
        self._invite(ride)
        self._match_empty_legs()
        self._event("REQUEST_CREATED",ride["id"],passenger)
        return self._request_view(ride)

    def _active_invite(self,driver,iid):
        invite=self._invites.get(iid)
        if not invite or invite["driver"]!=driver:
            raise Problem(404,"Invitation not found")
        ride=self._requests[invite["request"]]
        if not invite["active"] or invite["expires_at"]<=self.clock() or ride["status"] not in OPEN:
            raise Problem(409,"Invitation is no longer available")
        if not self._available(driver,ride):
            raise Problem(409,"Driver not eligible or unavailable")
        return invite,ride

    def invitations(self,driver):
        result=[]
        itinerary=self._itinerary(driver)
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
            item={"invitation_id":iid,"airport":r["airport"],"zone":r["zone"],
                           "direction":r["direction"],"pickup_window_start":start.isoformat(),
                           "pickup_window_end":(start+timedelta(hours=1)).isoformat(),
                           "vehicle":r["vehicle"],"seats":r["seats"],"bags":r["bags"],
                           "distance_miles10":r["distance_miles10"],"duration_min":r["duration_min"],
                           "expires_at":i["expires_at"].isoformat()}
            connection=connection_label(itinerary,r,start)
            if connection:
                item["connection"]=connection
            empty=driver_economics.approach(itinerary,r,start)
            if empty:
                item["approach"]=empty
            for key in ("destination_zone","child_seats","wheelchair_accessible","stops","stop_extra_minutes","stop_extra_miles10","comfort"):
                if key in r:item[key]=deepcopy(r[key])
            if r["status"]=="RECOVERY_PENDING":
                item["replacement_driver_fare_cents"]=r["locked_pricing"]["driver_fare_cents"]
                item["expected_version"]=r["version"]
            else:
                suggested=fair_fares.suggested_fare(r)
                item.update(suggested_fare_cents=suggested,max_fare_cents=fair_fares.max_fare(suggested),
                            fare_steps_cents=fair_fares.raise_steps(suggested))
                if r.get("book_now_fare_cents") is not None:
                    item["book_now_fare_cents"]=r["book_now_fare_cents"]
            collection=(r.get("locked_pricing") or {}).get("collection") or self._collection_for(driver,r)
            if collection:
                item["collection"]=collection
            if r.get("flight"):
                item["flight"]=self._flight_view(r)
            # This driver's own latest offer, so a reload shows it (#40). Never other drivers' offers.
            mine=[o for o in self._offers.values() if o["invitation"]==iid and o["driver"]==driver]
            if mine:
                o=mine[-1]
                item["my_offer"]={"offer_id":o["id"],"status":o["status"],
                                  "driver_fare_cents":o["pricing"]["driver_fare_cents"],
                                  "expires_at":o["expires_at"].isoformat()}
                if o.get("flash_listing"):
                    item["my_offer"]["flash_discount_percent"]=o["pricing"]["flash_discount_percent"]
            result.append(item)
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
        if r["status"]!="REQUESTED":
            raise Problem(409,"Replacement invitations accept the locked driver fare; no bidding")
        if any(o["invitation"]==iid and o["status"] in ("OFFERED","REVIEW_REQUIRED") for o in self._offers.values()):
            raise Problem(409,"One active offer per invitation")
        suggested=fair_fares.suggested_fare(r)
        book_now=r.get("book_now_fare_cents")
        if book_now is not None and fare!=book_now:
            raise Problem(409,f"This rider booked at a fixed price: accept ${book_now/100:.2f}")
        if fare>fair_fares.max_fare(suggested):
            # PRICE-01: drivers may raise the rate-card fare, but only up to the published cap.
            raise Problem(400,f"Offer at most ${fair_fares.max_fare(suggested)/100:.2f}, 30% above the suggested ${suggested/100:.2f}")
        oid=new_id()
        offer={"id":oid,"request":r["id"],"driver":driver,"invitation":iid,
               "status":"REVIEW_REQUIRED" if fare<REVIEW_UNDER else "OFFERED",
               "pricing":{**breakdown(fare,r["airport"],suggested,self._collection_for(driver,r)),"rate_card_version":rate_cards.for_ride(r)["version"]},"expires_at":i["expires_at"]}
        self._offers[oid]=offer
        self._bid_keys[(driver,key)]=oid
        self._event("OFFER_CREATED",oid,driver)
        if book_now is not None and offer["status"]=="OFFERED":
            # The rider already agreed to this price: the first driver to accept it is assigned.
            self.accept(r["id"],r["passenger"],{"offer_id":oid})
        return self._offer_view(offer)

    def withdraw(self,driver,iid,body):
        """A driver takes back their own open offer before the rider accepts it.

        Afterwards they may send a new offer on the same invitation (for example
        a different price) while it is still open. An accepted offer can't be
        withdrawn: releasing the ride is the path after acceptance."""
        fields(body,("request_id",))
        request_id(body["request_id"])
        mine=[o for o in self._offers.values() if o["invitation"]==iid and o["driver"]==driver]
        if not mine:
            raise Problem(404,"Offer not found")
        o=mine[-1]
        if o["status"]=="WITHDRAWN":
            return self._offer_view(o)
        if o["status"]=="ACCEPTED":
            raise Problem(409,"The rider already accepted this offer. Release the ride instead.")
        if o["status"] not in ("OFFERED","REVIEW_REQUIRED"):
            raise Problem(409,"This offer is no longer open")
        o["status"]="WITHDRAWN"
        self._event("OFFER_WITHDRAWN",o["id"],driver)
        return self._offer_view(o)

    def _offer_view(self,o):
        # Driver ID in sandbox is a pseudonymous label; no other offers disclosed to drivers.
        view={"offer_id":o["id"],"driver_label":o["driver"],"status":o["status"],
              "pricing":o["pricing"],"expires_at":o["expires_at"].isoformat()}
        if o["pricing"].get("collection")=="DIRECT":
            view["direct_methods"]=self.payment_settings(o["driver"])["direct_methods"]
        return deepcopy(view)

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
        # Same process lock covers all changes; no external payment is performed.
        o["status"]="ACCEPTED"
        r.update(status="ASSIGNED",driver=o["driver"],accepted_offer_id=oid,
                 locked_pricing=deepcopy(o["pricing"]),version=r["version"]+1,
                 confirmed_pickup_at=r["pickup_at"])
        self._pin_trip_car(r)
        self._journeys[rid]=journey.new_journey()
        self._close_market(rid,oid)
        self._event("SYNTHETIC_ASSIGNMENT",rid,uid)
        self._recheck(o["driver"])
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

    def _recheck(self, driver):
        rides=self._driver_rides(driver)
        found=conflicts(self._itinerary(driver),self.clock())
        affected={c[k] for c in found for k in ("earlier_id","later_id")}
        for r in rides:
            details=[c for c in found if r["id"] in (c["earlier_id"],c["later_id"])]
            # Other trip IDs must not leak to this passenger or replacement drivers.
            risk=[{"role":"NEXT" if c["later_id"]==r["id"] else "CURRENT",
                   "earliest_next_pickup":c["earliest_next_pickup"] if c["later_id"]==r["id"] else None,"reason":c["reason"]} for c in details]
            if r["id"] in affected:
                state="CONFLICT"
            elif not self._eligible(driver,r):
                state="ELIGIBILITY_REVIEW"
            elif r["status"]=="ASSIGNED" and dt(r["pickup_at"])<=self.clock():
                state="PICKUP_DUE"
            elif r["status"]=="IN_PROGRESS" and travel_end(r,self.clock())<=self.clock():
                state="ETA_STALE"
            else:
                state="FEASIBLE"
            old=(r.get("schedule_status"),r.get("schedule_conflicts",[]))
            if old!=(state,risk):
                r.update(schedule_status=state,schedule_conflicts=risk,version=r["version"]+1)
                self._event("SCHEDULE_"+state,r["id"],"system")

    def _refresh_recovery(self, ride):
        if ride["status"]!="RECOVERY_PENDING":
            return
        candidates=0
        for iid,i in list(self._invites.items()):
            if i["request"]==ride["id"]:
                try:
                    self._active_invite(i["driver"],iid)
                    candidates+=1
                except Problem:
                    i["active"]=False
        recovery="SEARCHING" if candidates else "SUPPORT_REQUIRED"
        if ride.get("recovery_status")!=recovery:
            ride.update(recovery_status=recovery,version=ride["version"]+1)
            self._event("RECOVERY_"+recovery,ride["id"],"system")

    # The two fabricated demo drivers are always approved test fixtures. Their
    # 24-hour cleanliness stamp and document dates are renewed automatically so
    # a demo database keeps working for days (#41). Real eligibility checks are
    # untouched, and signed-in pilot drivers (PilotMarket) are never renewed here.
    DEMO_FIXTURE_DRIVERS = ("driver-a", "driver-b")

    def _renew_demo_fixtures(self):
        now = self.clock()
        for name in self.DEMO_FIXTURE_DRIVERS:
            profile = self._profiles.get(name)
            if profile is None or profile.get("safety_hold") is not False or profile.get("status") != "APPROVED":
                continue
            checked = dt(profile["cleanliness"]["checked_at"])
            if not timedelta(0) <= now - checked <= timedelta(hours=12) or \
                    dt(profile["license_until"]) <= now + timedelta(days=30):
                fresh = synthetic_profile(now)
                fresh["vehicle"]["approved_classes"] = profile["vehicle"].get("approved_classes", ["SEDAN"])
                self._profiles[name] = fresh

    def _refresh(self):
        # Maintenance changes rides and invitations: no read indexes while it runs, none left after.
        reading, self._read_phase = self._read_phase, False
        self._drop_indexes()
        try:
            self._refresh_now()
        finally:
            self._drop_indexes()
            self._read_phase = reading

    def _refresh_now(self):
        self._renew_demo_fixtures()
        if not self._maintenance_due:
            return   # a read just after a full refresh that changed nothing (see SQLiteMarket)
        if self.VERIFICATION:
            self.check_all_expiry()
        self.vehicle_upkeep()
        if self.FLIGHT_TRACKING:
            self.track_flights()
        self._expire_market()
        for driver in self._profiles:
            self._recheck(driver)
        for r in self._requests.values():
            self._refresh_recovery(r)
        self._refresh_sharing()
        self._refresh_empty_legs()

    def _receipt(self,r):
        return {k:r[k] for k in ("id","status","version","pickup_at","recovery_status","schedule_status","cancellation_fee_status") if k in r}

    def _mutate(self,uid,rid,action,body,required,operation):
        fields(body,("request_id","expected_version",*required))
        key=(uid,rid,action,request_id(body["request_id"]))
        prior=self._action_keys.get(key)
        if prior:
            if prior[0]!=body:
                raise Problem(409,"Request ID reused with different action details")
            return deepcopy(prior[1])
        self._admit_action(uid,action)
        r=self._requests.get(rid)
        if not r:
            raise Problem(404,"Ride not found")
        if self._role(uid)=="passenger" and r["passenger"]!=uid:
            raise Problem(404,"Ride not found")
        if self._role(uid)=="driver" and not action.startswith("replacement:") and r.get("driver")!=uid:
            raise Problem(404,"Ride not found")
        if integer(body["expected_version"],1,1000000,"expected_version")!=r["version"]:
            raise Problem(409,"Ride changed; refresh and retry")
        result=operation(r)
        self._action_keys[key]=(deepcopy(body),deepcopy(result))
        return result

    def _retire_assignment(self,r,reason,actor):
        driver=r.pop("driver")
        self._journeys.pop(r["id"],None)
        self._released.setdefault(r["id"],set()).add(driver)
        oid=r.pop("accepted_offer_id",None)
        if oid:
            self._offers[oid]["status"]="RELEASED"
        for key in ("schedule_status","schedule_conflicts","estimated_end_at","delay_observed_at","no_show_reported","rider_ready"):
            r.pop(key,None)
        r.pop("trip_vehicle",None)
        r.update(status="RECOVERY_PENDING",recovery_status="SEARCHING",version=r["version"]+1)
        self._close_market(r["id"])
        self._event("RELEASE_"+reason,r["id"],actor)
        self._recheck(driver)
        self._invite(r)
        self._refresh_recovery(r)

    def _guidance(self,uid):
        hints=driver_guidance(self._itinerary(uid),self.clock())
        for ride in self._driver_rides(uid):
            if (self._safety_block(ride["id"]) or self._flight_hold(ride["id"])
                    or ride.get("no_show_reported") or not self._eligible(uid,ride)):
                for hint in hints.values():
                    hint.update(advice="REVIEW", reason="SUPPORT")
                break
        return hints

    def release(self,uid,rid,body):
        guarded=isinstance(body,dict) and "only_if_conflict" in body
        def operation(r):
            if r.get("driver")!=uid:
                raise Problem(404,"Ride not found")
            if r["status"]!="ASSIGNED":
                raise Problem(409,"Only unstarted assignments may be released")
            reason=get_enum(body["reason"],("SCHEDULE_CONFLICT","VEHICLE_ISSUE","PERSONAL_EMERGENCY","CANNOT_FULFILL"),"release reason")
            if guarded:
                if body["only_if_conflict"] is not True or reason!="SCHEDULE_CONFLICT":
                    raise Problem(400,"Expected a confirmed schedule conflict")
                if self._guidance(uid).get(rid,{}).get("advice")!="RECOVER_NEXT":
                    raise Problem(409,"Schedule changed. Review your rides before releasing")
            self._retire_assignment(r,reason,uid)
            return self._receipt(r)
        required=("reason","only_if_conflict") if guarded else ("reason",)
        return self._mutate(uid,rid,"release",body,required,operation)

    def replacement(self,uid,iid,body):
        # Invitation is scoped to one driver. Replay remains a minimal historical receipt.
        i=self._invites.get(iid)
        if not i or i["driver"]!=uid:
            raise Problem(404,"Invitation not found")
        rid=i["request"]
        def operation(r):
            self._active_invite(uid,iid)
            if r["status"]!="RECOVERY_PENDING":
                raise Problem(409,"Not a replacement opportunity")
            if body["driver_fare_cents"]!=r["locked_pricing"]["driver_fare_cents"] or type(body["driver_fare_cents"]) is not int:
                raise Problem(409,"Replacement must accept the unchanged driver fare")
            r.update(status="ASSIGNED",driver=uid,recovery_status="REPLACED",version=r["version"]+1,
                     confirmed_pickup_at=r["pickup_at"],pickup_change_pending=False)
            self._pin_trip_car(r)
            self._journeys[rid]=journey.new_journey()
            self._close_market(rid)
            self._event("REPLACEMENT_CONFIRMED",rid,uid)
            self._recheck(uid)
            return self._receipt(r)
        return self._mutate(uid,rid,"replacement:"+iid,body,("driver_fare_cents",),operation)

    def change_pickup(self,uid,rid,body,flight=False):
        def operation(r):
            if not flight and r["passenger"]!=uid:
                raise Problem(404,"Ride not found")
            if r["status"] not in OPEN|{"ASSIGNED"}:
                raise Problem(409,"Ride is not eligible for pickup updates")
            observed=dt(body["observed_at"])
            if observed>self.clock() or self.clock()-observed>timedelta(minutes=30):
                raise Problem(409,"Stale or future observation")
            if r.get("flight_observed_at") and observed<=dt(r["flight_observed_at"]):
                raise Problem(409,"Out-of-order pickup observation")
            target=dt(body["ready_at"])
            if not self.clock()<target<=self.clock()+timedelta(days=30):
                raise Problem(400,"New pickup must be within the next 30 days")
            if flight and r["direction"]!="FROM_AIRPORT":
                raise Problem(409,"Flight readiness applies only to inbound pickups")
            effective = max(target,dt(r.get("confirmed_pickup_at",r["pickup_at"]))) if flight else target
            itineraries.check_change(self,r,effective)
            r["flight_observed_at"]=observed.isoformat()
            # Early flight arrivals are advisory: do not silently move a commitment earlier.
            if flight:
                r["flight_ready_at"]=target.isoformat()
                target=max(target,dt(r.get("confirmed_pickup_at",r["pickup_at"])))
            if r["pickup_at"]!=target.isoformat():r.pop("coordination_reset_requested",None)
            r.update(pickup_at=target.isoformat(),version=r["version"]+1)
            if r["status"]=="ASSIGNED":
                r["pickup_change_pending"]=r["pickup_at"]!=r.get("confirmed_pickup_at")
                if r["pickup_change_pending"]:self._reset_pickup_coordination(r)
            if r["status"] in OPEN:
                self._close_market(rid)
                self._invite(r)
                self._refresh_recovery(r)
            else:
                self._recheck(r["driver"])
            self._event("FLIGHT_READINESS_UPDATE" if flight else "PASSENGER_PICKUP_UPDATE",rid,uid)
            return self._receipt(r)
        return self._mutate(uid,rid,"flight" if flight else "pickup",body,("observed_at","ready_at"),operation)

    def _journey(self,r):
        return self._journeys.setdefault(r["id"],journey.new_journey())

    def _flight_hold(self,rid):
        # Quick demo: tracked flights. Signed-in mode overrides this with its flight continuity policy.
        return self._tracked_flight_hold(rid)

    def _safety_block(self,rid):
        return any(c["ride_id"]==rid and c["status"]!="RESOLVED" and c["category"] in ("IDENTITY_MISMATCH","EMERGENCY","UNSAFE_DRIVING","HARASSMENT")
                   for c in self._cases.values())

    def _reset_pickup_coordination(self,r):
        # Reassignment/rescheduling removes old arrival, readiness and PIN.
        # Keep the failed-attempt and issue budgets on a rescheduled same assignment.
        j=self._journeys.get(r["id"])
        if j:
            self._journeys[r["id"]]={**journey.new_journey(),"attempts":j["attempts"],"issues":j["issues"]}
            if j.get("pin_issued_at"):self._journeys[r["id"]]["pin_issued_at"]=j["pin_issued_at"]

    def rider_stage(self,uid,rid,body):
        def operation(r):
            if r["status"]!="ASSIGNED":raise Problem(409,"Readiness sharing requires a current assignment")
            stage=get_enum(body["stage"],(*journey.RIDER_STAGES[r["direction"]],"HIDDEN"),"passenger stage")
            j=self._journey(r)
            if stage=="HIDDEN":
                j.pop("passenger_stage",None);j.pop("passenger_stage_at",None)
            else:j.update(passenger_stage=stage,passenger_stage_at=self.clock().isoformat())
            r["version"]+=1
            self._event("RIDER_READINESS_CHANGED",rid,uid)
            return self._receipt(r)
        return self._mutate(uid,rid,"rider-stage",body,("stage",),operation)

    def driver_stage(self,uid,rid,body):
        def operation(r):
            if not self._eligible(uid,r):raise Problem(409,"Driver eligibility review required")
            if self._safety_block(rid):raise Problem(409,"Safety review required before approach")
            now=self.clock();j=self._journey(r)
            stage=get_enum(body["stage"],("EN_ROUTE","ARRIVED"),"driver stage")
            if any(x["status"]=="IN_PROGRESS" and not self._same_shared_trip(x,r) for x in self._driver_rides(uid,rid)):
                raise Problem(409,"Another ride is still in progress")
            journey.assert_can_arrive(r,now,j,stage)
            if stage=="ARRIVED" and not j.get("arrived_at"):j["arrived_at"]=now.isoformat()
            j.update(driver_stage=stage,driver_stage_at=now.isoformat())
            r["version"]+=1
            self._event("DRIVER_"+stage,rid,uid)
            return self._receipt(r)
        return self._mutate(uid,rid,"driver-stage",body,("stage",),operation)

    def issue_pin(self,uid,rid,body):
        r=self.owner(rid,uid)
        if r["status"]!="ASSIGNED":raise Problem(409,"PIN requires a current assignment")
        generated=[]
        def operation(r):
            if body["identity_matched"] is not True:raise Problem(409,"Confirm the assigned driver and vehicle before issuing PIN")
            if r.get("pickup_change_pending") or r.get("no_show_reported") or self._safety_block(rid) or self._flight_hold(rid) or not self._eligible(r["driver"],r):
                raise Problem(409,"Pickup requires review before verification")
            code=journey.issue(self._journey(r),self.clock())
            generated.append(code)
            r["version"]+=1
            self._event("PICKUP_PIN_ISSUED",rid,uid)
            return self._receipt(r)
        result=self._mutate(uid,rid,"issue-pin",body,("identity_matched",),operation)
        # A retry returns receipt only, never a stored PIN; reissue after cooldown if lost.
        return {**result,"pin":generated[0] if generated else None}

    def start_verified(self,uid,rid,body):
        fields(body,("request_id","expected_version","pin"))
        request_id(body["request_id"])
        code=body["pin"]
        if not isinstance(code,str) or not re.fullmatch(r"[0-9]{6}",code):
            raise Problem(400,"Enter a six-digit pickup PIN")
        r=self._requests.get(rid)
        if not r or r.get("driver")!=uid:raise Problem(404,"Ride not found")
        # Never persist raw PIN (including in idempotency payload/audit).
        # Replayed request_id returns original decision, regardless of newly supplied code.
        safe={k:v for k,v in body.items() if k!="pin"}
        def operation(r):
            now=self.clock()
            if r["status"]!="ASSIGNED" or r.get("pickup_change_pending") or r.get("no_show_reported") or self._safety_block(rid) or self._flight_hold(rid) or not self._eligible(uid,r):
                raise Problem(409,"Ride cannot start; resolve assignment or safety review first")
            others=[x for x in self._driver_rides(uid,rid) if not self._same_shared_trip(x,r)]
            if now<dt(r["pickup_at"]) or any(x["status"]=="IN_PROGRESS" or dt(x["pickup_at"])<dt(r["pickup_at"]) for x in others):
                raise Problem(409,"Pickup not due or another ride is in progress")
            j=self._journey(r)
            if not journey.verify(j,now,code):
                r["version"]+=1
                self._event("PICKUP_PIN_REJECTED",rid,uid)
                return {**self._receipt(r),"verification":"REJECTED","error":"Incorrect PIN; support required after five failed attempts"}
            r.update(status="IN_PROGRESS",started_at=now.isoformat(),version=r["version"]+1)
            self._event("TRIP_START_VERIFIED",rid,uid)
            self._recheck(uid)
            return {**self._receipt(r),"verification":"VERIFIED"}
        result=self._mutate(uid,rid,"verified-start",safe,(),operation)
        # An unsuccessful PIN attempt must still commit its counter + audit.
        return (409 if result["verification"]=="REJECTED" else 200),result

    def safety_report(self,uid,role,rid,body):
        fields(body,("request_id","category"))
        key=(uid,rid,"safety-report",request_id(body["request_id"]))
        r=self._requests.get(rid)
        if not r or (role=="passenger" and r["passenger"]!=uid) or (role=="driver" and r.get("driver")!=uid):
            raise Problem(404,"Ride not found")
        prior=self._action_keys.get(key)
        if prior:
            if prior[0]!=body:raise Problem(409,"Request ID reused")
            return deepcopy(prior[1])
        if sum(c["reporter"]==uid for c in self._cases.values())>=300:raise Problem(409,"Synthetic case capacity reached")
        category=get_enum(body["category"],("IDENTITY_MISMATCH","UNSAFE_DRIVING","HARASSMENT","EMERGENCY","OTHER"),"safety category")
        if any(c["ride_id"]==rid and c["reporter"]==uid and c["category"]==category and c["status"]!="RESOLVED" for c in self._cases.values()):
            raise Problem(409,"Existing open report for this category")
        cid=new_id()
        case={"id":cid,"ride_id":rid,"reporter":uid,"reporter_role":role,"category":category,
              "status":"OPEN","created_at":self.clock().isoformat(),"version":1,"synthetic":True}
        self._cases[cid]=case
        if category!="OTHER" and r["status"]=="ASSIGNED":
            journey.clear_pin(self._journey(r))
            r["version"]+=1
        self._event("SAFETY_CASE_REPORTED",cid,uid)
        result=self._case_view(case)
        self._action_keys[key]=(deepcopy(body),deepcopy(result))
        return result

    def _case_view(self,c):
        return deepcopy({k:v for k,v in c.items() if k!="reporter"})

    def case_list(self,uid,role):
        return [self._case_view(c) for c in self._cases.values() if role=="reviewer" or c["reporter"]==uid]

    def case_decision(self,uid,cid,body):
        fields(body,("request_id","expected_version","decision","reason"))
        key=(uid,cid,"case-decision",request_id(body["request_id"]))
        prior=self._action_keys.get(key)
        if prior:
            if prior[0]!=body:raise Problem(409,"Request ID reused")
            return deepcopy(prior[1])
        self._admit_action(uid,"case-decision")
        c=self._cases.get(cid)
        if not c:raise Problem(404,"Case not found")
        if integer(body["expected_version"],1,1000000,"expected_version")!=c["version"]:raise Problem(409,"Case changed; refresh")
        decision=get_enum(body["decision"],("ACKNOWLEDGE","RESOLVE"),"case decision")
        reason=get_enum(body["reason"],("REVIEW_IN_PROGRESS","SYNTHETIC_CHECK_COMPLETE","DUPLICATE","REFERRED_TO_SUPPORT"),"reason")
        if (decision=="ACKNOWLEDGE" and (c["status"]!="OPEN" or reason not in ("REVIEW_IN_PROGRESS","REFERRED_TO_SUPPORT"))) or (decision=="RESOLVE" and (c["status"]!="ACKNOWLEDGED" or reason not in ("SYNTHETIC_CHECK_COMPLETE","DUPLICATE"))):
            raise Problem(409,"Invalid incident review transition")
        c.update(status="ACKNOWLEDGED" if decision=="ACKNOWLEDGE" else "RESOLVED",reason=reason,version=c["version"]+1,updated_at=self.clock().isoformat())
        self._event("SAFETY_CASE_"+decision,cid,uid)
        result=self._case_view(c)
        self._action_keys[key]=(deepcopy(body),deepcopy(result))
        return result

    def progress(self,uid,rid,action,body):
        if action not in ("delay","complete","no-show","ack-pickup"):raise Problem(404,"Unknown progress action")
        extra=("estimated_end_at","observed_at") if action=="delay" else (("contact_attempted",) if action=="no-show" else ())
        def operation(r):
            if r.get("driver")!=uid:
                raise Problem(404,"Ride not found")
            now=self.clock()
            if action=="ack-pickup":
                if r["status"]!="ASSIGNED" or not r.get("pickup_change_pending") or not self._eligible(uid,r):
                    raise Problem(409,"No eligible pickup change to confirm")
                if conflicts(self._itinerary(uid),now):
                    raise Problem(409,"Changed itinerary conflicts; release or seek support")
                r.update(confirmed_pickup_at=r["pickup_at"],pickup_change_pending=False)
            elif action=="complete":
                if r["status"]!="IN_PROGRESS":
                    raise Problem(409,"Only a running ride may complete")
                r.update(status="COMPLETED",completed_at=now.isoformat())
                j=self._journey(r);journey.clear_pin(j)
                j.update(driver_stage="COMPLETED",driver_stage_at=now.isoformat())
                j.pop("passenger_stage",None);j.pop("passenger_stage_at",None)
                r.pop("schedule_status",None)
                r.pop("schedule_conflicts",None)
                self._settle_tip(r)
                self._settle_extras(r)
            elif action=="delay":
                if r["status"]!="IN_PROGRESS":
                    raise Problem(409,"Only a running ride may report an updated completion estimate")
                observed=dt(body["observed_at"])
                end=dt(body["estimated_end_at"])
                if observed>now or now-observed>timedelta(minutes=30) or (r.get("delay_observed_at") and observed<=dt(r["delay_observed_at"])):
                    raise Problem(409,"Stale or out-of-order delay observation")
                if not now<end<=now+timedelta(hours=24):
                    raise Problem(400,"Invalid completion estimate")
                r.update(estimated_end_at=end.isoformat(),delay_observed_at=observed.isoformat())
            elif action=="no-show":
                if self._flight_hold(rid):raise Problem(409,"Passenger flight review required; seek support instead of reporting no-show")
                journey.assert_no_show(self._journey(r),r,now,body["contact_attempted"])
                journey.clear_pin(self._journey(r))
                r["no_show_reported"]=True  # Support review only; no cancellation or fees.
            r["version"]+=1
            self._event("TRIP_"+action.upper(),rid,uid)
            self._recheck(uid)
            return self._receipt(r)
        return self._mutate(uid,rid,action,body,extra,operation)

    def cancel(self,uid,rid,body):
        def operation(r):
            if r["passenger"]!=uid:
                raise Problem(404,"Ride not found")
            if r["status"] not in OPEN|{"ASSIGNED"}:
                raise Problem(409,"Only an unstarted ride may be cancelled")
            driver=r.pop("driver",None)
            self._journeys.pop(rid,None)
            oid=r.pop("accepted_offer_id",None)
            if oid:self._offers[oid]["status"]="CANCELLED"
            self._close_market(rid)
            # While a pickup change awaits the driver, the last confirmed time is the commitment (#44).
            committed=min(dt(r["pickup_at"]),dt(r["confirmed_pickup_at"])) if r.get("pickup_change_pending") and r.get("confirmed_pickup_at") else dt(r["pickup_at"])
            fee="NOT_APPLICABLE" if not r.get("locked_pricing") or r["status"]=="RECOVERY_PENDING" or committed-self.clock()>timedelta(hours=1) else "POLICY_REVIEW_REQUIRED"
            if fee=="POLICY_REVIEW_REQUIRED" and self._flight_hold(rid):
                fee="FLIGHT_DISRUPTION_REVIEW_REQUIRED"
            r.update(status="CANCELLED",cancellation_fee_status=fee,version=r["version"]+1)
            for key in ("schedule_status","schedule_conflicts","recovery_status","coordination_reset_requested"):
                r.pop(key,None)
            if driver:self._recheck(driver)
            self._event("PASSENGER_CANCELLED",rid,uid)
            return self._receipt(r)
        return self._mutate(uid,rid,"cancel",body,(),operation)

    def retry_recovery(self,uid,rid,body):
        def operation(r):
            if r["status"]!="RECOVERY_PENDING":
                raise Problem(409,"Ride is not awaiting replacement")
            state=self._dispatch_state.get(rid,{"rounds":0,"next_retry_at":self.clock().isoformat()})
            if state["rounds"]>=3 or dt(state["next_retry_at"])>self.clock():
                raise Problem(409,"Retry cooldown or limit reached; support review required")
            if any(i["request"]==rid and i["active"] for i in self._invites.values()):
                raise Problem(409,"Replacement search already active")
            self._close_market(rid)
            self._invite(r,reset=False)
            r["version"]+=1
            self._refresh_recovery(r)
            self._event("RECOVERY_RETRIED",rid,uid)
            return self._receipt(r)
        return self._mutate(uid,rid,"retry",body,(),operation)

    def return_anchors(self,uid):
        now=self.clock()
        if uid not in self._profiles:return []
        completed=[r for r in self._requests.values() if r.get("driver")==uid and r["status"]=="COMPLETED"]
        latest=max(completed,key=lambda r:dt(r["completed_at"]),default=None)
        rides=self._driver_rides(uid)
        if latest and timedelta(0)<=now-dt(latest["completed_at"])<=timedelta(minutes=30) and not any(r["status"]=="IN_PROGRESS" for r in rides):
            rides=rides+[latest]
        return [{"id":r["id"],"airport":r["airport"],"origin_zone":r["zone"],"status":r["status"],
                 "estimated_airport_arrival":travel_end(r,now).isoformat(),
                 "destination_choices":list(ROUTES[r["airport"]])}
                for r in rides if r["direction"]=="TO_AIRPORT" and self._eligible(uid,r)
                and (r["status"]=="COMPLETED" or (r.get("schedule_status")=="FEASIBLE" and not r.get("pickup_change_pending") and not r.get("no_show_reported")))]

    def _return_candidate_blocked(self,ride):
        return False  # Authenticated pilot adds safety and flight continuity holds.

    def return_plan(self,uid,body,matrix=None):
        fields(body,("anchor_id","destination","deadline","max_wait_min","vehicle_cost_cents_per_mile",
                     "time_value_cents_per_hour","min_incremental_value_cents","hypothetical_driver_fare_cents",
                     "at_airport_if_completed"))
        if uid not in self._profiles:raise Problem(403,"Approved synthetic driver required")
        aid=body["anchor_id"]
        if not isinstance(aid,str):raise Problem(400,"Invalid anchor")
        r=self._requests.get(aid)
        if not r or r.get("driver")!=uid:raise Problem(404,"Own outbound ride not found")
        if self._return_candidate_blocked(r) and r["status"]!="COMPLETED":raise Problem(409,"Outbound ride requires review")
        if aid not in {a["id"] for a in self.return_anchors(uid)}:raise Problem(409,"Outbound anchor no longer eligible or feasible")
        if type(body["at_airport_if_completed"]) is not bool:raise Problem(400,"Airport presence declaration required")
        if r["status"]=="COMPLETED" and not body["at_airport_if_completed"]:raise Problem(409,"Confirm you are still at the airport")
        now=self.clock()
        deadline=dt(body["deadline"])
        if not now<deadline<=now+timedelta(days=31) or deadline>max(now,travel_end(r,now))+timedelta(hours=12):
            raise Problem(400,"Deadline must be upcoming and within 12 hours of estimated airport arrival")
        destination=get_enum(body["destination"],ROUTES[r["airport"]],"destination")
        max_wait=integer(body["max_wait_min"],0,180,"max_wait_min")
        cost=integer(body["vehicle_cost_cents_per_mile"],0,300,"vehicle_cost_cents_per_mile")
        time_value=integer(body["time_value_cents_per_hour"],0,30000,"time_value_cents_per_hour")
        min_value=integer(body["min_incremental_value_cents"],0,100000,"min_incremental_value_cents")
        hypothetical=integer(body["hypothetical_driver_fare_cents"],0,100000,"hypothetical_driver_fare_cents")
        itinerary=self._itinerary(uid)
        # No speculative recommendations if any confirmed ride has pending changes,
        # overdue pickup, safety review or conflict.
        if conflicts(itinerary,now) or any(x.get("pickup_change_pending") or x.get("no_show_reported") or
            x.get("schedule_status") not in (None,"FEASIBLE") or self._return_candidate_blocked(x) or not self._eligible(uid,x)
            for x in itinerary if x["status"] in ACTIVE):
            raise Problem(409,"Resolve confirmed-trip conflict or safety review first")
        candidates=[]
        for x in itinerary:
            if x["status"]=="ASSIGNED" and x.get("driver")==uid and self._eligible(uid,x):
                lp=x["locked_pricing"]
                candidates.append({"ride":x,"certainty":"CONFIRMED","payout":lp["driver_payout_cents"],
                                   "fare":lp["driver_fare_cents"],"collection":lp.get("collection")})
        seen=set()
        for iid,inv in self._invites.items():
            if inv["driver"]!=uid:continue
            try:
                _,x=self._active_invite(uid,iid)
            except Problem:continue
            if x["id"] in seen or self._return_candidate_blocked(x):continue
            offers=[o for o in self._offers.values() if o["invitation"]==iid]
            # No reviewed/rejected/pending anomalies are presented as available.
            if any(o["status"] in ("REVIEW_REQUIRED","REJECTED") for o in offers):continue
            if x["status"]=="RECOVERY_PENDING":
                p=x["locked_pricing"]
                certainty="REPLACEMENT_INVITATION"
            else:
                own=next((o for o in offers if o["status"]=="OFFERED" and o["expires_at"]>now),None)
                if not own and hypothetical<REVIEW_UNDER:continue
                # #115: a fare the driver is only trying out is priced exactly as their bid would be
                # (same fee, same way of being paid), so the plan's "you get" matches the real offer.
                p=own["pricing"] if own else breakdown(hypothetical,x["airport"],fair_fares.suggested_fare(x),self._collection_for(uid,x))
                certainty="OWN_OFFER_PENDING" if own else "HYPOTHETICAL_FARE"
            payout=p["driver_payout_cents"]
            # Do not turn a hypothetical price outside existing booking rules
            # into a multi-ride recommendation. Preserve original preview data.
            multi_eligible = certainty != "HYPOTHETICAL_FARE" or (
                p["driver_fare_cents"] <= fair_fares.max_fare(fair_fares.suggested_fare(x))
                and x.get("book_now_fare_cents") in (None,p["driver_fare_cents"]))
            seen.add(x["id"])
            candidates.append({"ride":x,"certainty":certainty,"payout":payout,"fare":p["driver_fare_cents"],"collection":p.get("collection"),
                               "invitation_id":iid,"expires_at":inv["expires_at"].isoformat(),"multi_eligible":multi_eligible})
        from .schedule_policy import derive_schedule_policy
        return return_advisory(anchor=r,now=now,destination=destination,deadline=deadline,max_wait=max_wait,
                               min_value=min_value,cost_rate=cost,time_rate=time_value,itinerary=itinerary,candidates=candidates,matrix=matrix,
                               schedule_policy_factory=lambda ready: derive_schedule_policy(
                                   self,uid,r,now=now,ready=ready,deadline=deadline))

    def dispatch(self,method,path,actor,body):
        # Team members go through the admin console's permission gate and audit log.
        with self._lock:
            if actor and actor[1]=="reviewer" and self._role(actor[0])=="reviewer":
                return self.staff_dispatch(method,path,actor[0],body,lambda:self._route(method,path,actor,body))
            return self._route(method,path,actor,body)

    def _route(self,method,path,actor,body):
        # Intentionally only called from community_local.py, never AWS handler.
        with self._lock:
            if path=="/health" and method=="GET":
                return 200,{"status":"ok","mode":"synthetic-community-only","policy":POLICY_VERSION}
            if path=="/public/ledger" and method=="GET":
                self._refresh()
                return 200,self.public_ledger()
            if path=="/public/rates" and method=="GET":
                return 200,rate_cards.public(self.clock())
            if path=="/public/service-policy" and method=="GET":
                return 200,self.public_service_policy()
            if path.startswith("/public/trip/") and method=="GET":
                self._refresh()
                return self.public_trip(path[len("/public/trip/"):])
            if not actor or self._role(actor[0])!=actor[1] or actor[1] not in ("passenger","driver","reviewer"):
                raise Problem(401,"Synthetic identity required")
            uid,role=actor
            self._refresh()
            if path=="/safety-cases" and method=="GET":
                return 200,self.case_list(uid,role)
            if path=="/trip-history" and role=="driver" and method=="GET":
                # Past trips keep the areas, not the rider's exact pickup and drop-off points.
                past=self._archived().rides(driver=uid,status="COMPLETED")
                done=past+[r for r in self._requests.values() if r.get("driver")==uid and r["status"]=="COMPLETED"]
                with self._with_history(past):
                    return 200,[{k:v for k,v in self._request_view(self._requests.get(r["id"],r)).items()
                                 if k not in ("pickup_point","dropoff_point")} for r in done]
            if path=="/sos-alerts" and role=="reviewer" and method=="GET":
                return 200,self.staff_alerts()
            m=re.fullmatch(r"/sos-alerts/([a-f0-9-]{36})/close",path)
            if m and role=="reviewer" and method=="POST":
                return 200,self.staff_close_alert(uid,m.group(1),body)
            if path=="/ride-extras" and method=="GET":return 200,self.ride_extra_rules()
            m=re.fullmatch(r"/requests/([a-f0-9-]{36})/tolls(/answer)?",path)
            if m and method=="POST":
                if role=="driver" and not m.group(2):return 200,self.report_tolls(uid,m.group(1),body)
                if role=="passenger" and m.group(2):return 200,self.answer_tolls(uid,m.group(1),body)
            if role=="passenger":
                if path=="/blocked-drivers" and method=="GET":return 200,self.blocked_drivers(uid)
                m=re.fullmatch(r"/requests/([a-f0-9-]{36})/block-driver",path)
                if m and method=="POST":return 200,self.block_driver(uid,m.group(1),body)
                m=re.fullmatch(r"/blocked-drivers/([a-f0-9-]{36})/unblock",path)
                if m and method=="POST":return 200,self.unblock_driver(uid,m.group(1),body)
            if role in ("passenger","driver"):
                if path=="/emergency-contacts" and method=="GET":return 200,self.emergency_contacts(uid)
                if path=="/emergency-contacts" and method=="POST":return 201,self.add_contact(uid,body)
                m=re.fullmatch(r"/emergency-contacts/([a-f0-9-]{36})/delete",path)
                if m and method=="POST":return 200,self.remove_contact(uid,m.group(1),body)
                m=re.fullmatch(r"/requests/([a-f0-9-]{36})/sos",path)
                if m and method=="POST":return self.raise_sos(uid,role,m.group(1),body)
                if path=="/sos" and method=="GET":return 200,self.my_alerts(uid)
                # #135: the reporter's own cases, with status, next step and RideGuru's messages.
                if path=="/my-cases" and method=="GET":return 200,self.my_cases(uid)
                m=re.fullmatch(r"/my-cases/([a-f0-9-]{36})/reply",path)
                if m and method=="POST":return 200,self.reply_case(uid,m.group(1),body)
                m=re.fullmatch(r"/sos/([a-f0-9-]{36})/safe",path)
                if m and method=="POST":return 200,self.mark_safe(uid,m.group(1),body)
            case_match=re.fullmatch(r"/safety-cases/([a-f0-9-]{36})/decision",path)
            if case_match and role=="reviewer" and method=="POST":
                return 200,self.case_decision(uid,case_match.group(1),body)
            if path=="/subscription" and role=="driver" and method=="GET":
                return 200,self.subscription(uid)
            if path=="/availability" and role=="driver":
                if method=="GET":return 200,self.availability(uid)
                if method=="POST":return 200,self.availability(uid,body)
            if path=="/ops-status" and role=="reviewer" and method=="GET":
                return 200,{"persistence":"memory","audit_events":len(self._events),"open_requests":sum(r["status"] in OPEN for r in self._requests.values())}
            if path=="/dispatch-cycle" and role=="reviewer" and method=="POST":
                fields(body,())
                return 200,self.dispatch_cycle()
            if path=="/quotes" and role=="passenger" and method=="POST":
                return 200,self.quote(uid,body)
            if path=="/itineraries" and role=="passenger" and method=="POST":
                return itineraries.submit(self,uid,body)
            # #133: book for another consenting adult.
            if path=="/guest-bookings" and role=="passenger":
                if method=="GET":return 200,self.guest_bookings(uid)
                if method=="POST":return self.propose_guest_booking(uid,body)
            m=re.fullmatch(r"/guest-bookings/([a-f0-9-]{36})/(answer|revoke|sharing)",path)
            if m and role=="passenger" and method=="POST":
                gid,action=m.groups()
                return 200,{"answer":self.answer_guest_booking,"revoke":self.revoke_guest_booking,"sharing":self.guest_sharing}[action](uid,gid,body)
            if path=="/requests" and role=="passenger":
                if method=="POST": return 201,self.create(uid,body)
                if method=="GET":
                    past=self._archived().rides(passenger=uid)
                    mine=past+[r for r in self._requests.values() if r["passenger"]==uid]
                    with self._with_history(past):
                        return 200,[self._booked_by(r,itineraries.private_view(self,self._requests.get(r["id"],r))) for r in mine]
            if path=="/return-anchors" and role=="driver" and method=="GET":
                return 200,self.return_anchors(uid)
            if path=="/return-plan" and role=="driver" and method=="POST":
                return 200,self.return_plan(uid,body)
            if path=="/payment-settings" and role=="driver" and method in ("GET","POST"):
                return 200,self.payment_settings(uid,body if method=="POST" else None)
            if path=="/collections" and role=="driver" and method=="GET":
                return 200,self.collections(uid)
            if path=="/feedback" and method=="GET" and role in ("passenger","driver"):
                return 200,self.demo_feedback_list(uid,role)
            m=re.fullmatch(r"/requests/([a-f0-9-]{36})/dropoff-change(?:/(answer|withdraw))?",path)
            if m and method=="POST":
                which=m.group(2)
                if role=="passenger" and which is None:return 200,self.propose_dropoff(uid,m.group(1),body)
                if role=="passenger" and which=="withdraw":return 200,self.withdraw_dropoff(uid,m.group(1),body)
                if role=="driver" and which=="answer":return 200,self.answer_dropoff(uid,m.group(1),body)
            m=re.fullmatch(r"/requests/([a-f0-9-]{36})/pickup-note",path)
            if m and role=="passenger" and method=="POST":return self.pickup_note(uid,m.group(1),body)
            if path=="/saved-places" and role=="passenger":
                if method=="GET":return 200,self.saved_places(uid)
                if method=="POST":return self.save_place(uid,body)
            m=re.fullmatch(r"/saved-places/([a-f0-9-]{36})/(update|delete)",path)
            if m and role=="passenger" and method=="POST":
                return self.update_place(uid,m.group(1),body) if m.group(2)=="update" else self.delete_place(uid,m.group(1),body)
            if path=="/travel-profiles" and role=="passenger" and method=="GET":
                return 200,self.travel_profiles(uid)
            if path=="/travel-profiles/business" and role=="passenger" and method=="POST":
                return self.save_business_profile(uid,body)
            if path=="/travel-profiles/business/remove" and role=="passenger" and method=="POST":
                return self.remove_business_profile(uid,body)
            m=re.fullmatch(r"/travel-profiles/statement/([A-Za-z0-9-]{1,40})",path)
            if m and role=="passenger" and method=="GET":
                return 200,self.business_statement(uid,m.group(1))
            m=re.fullmatch(r"/requests/([a-f0-9-]{36})/trip-profile",path)
            if m and method=="POST" and role=="passenger":
                return self.tag_ride(uid,m.group(1),body)
            m=re.fullmatch(r"/requests/([a-f0-9-]{36})/rider-ready",path)
            if m and method=="POST" and role=="passenger":
                return self.rider_ready(uid,m.group(1),body)
            m=re.fullmatch(r"/requests/([a-f0-9-]{36})/feedback",path)
            if m and method=="POST" and role in ("passenger","driver"):
                return self.demo_feedback(uid,role,m.group(1),body)
            if path=="/driver/today" and role=="driver" and method=="GET":
                return 200,self.driver_today(uid)
            m=re.fullmatch(r"/driver/statement/([A-Za-z0-9-]{1,40})",path)
            if m and role=="driver" and method=="GET":
                return 200,self.driver_statement(uid,m.group(1))
            if role=="driver" and path=="/verification" and method=="GET":return 200,self.verification(uid)
            if path=="/vehicle-rules" and method=="GET":return 200,self.vehicle_rules(self.clock().date())
            if role=="driver" and path=="/vehicles" and method=="GET":
                self._refresh()
                return 200,self.vehicle_list(uid)
            if role=="driver" and path=="/vehicles" and method=="POST":return self.vehicle_add(uid,body)
            if role=="driver" and path=="/vehicles/preview" and method=="POST":return 200,self.vehicle_preview(body)
            m=re.fullmatch(r"/vehicles/vin/([A-Za-z0-9-]{1,40})",path)
            if m and role=="driver" and method=="GET":return 200,self.vehicle_vin(m.group(1))
            m=re.fullmatch(r"/vehicles/([A-Za-z0-9-]{1,40})/(activate|update|retire)",path)
            if m and role=="driver" and method=="POST":
                return {"activate":self.vehicle_activate,"update":self.vehicle_update,"retire":self.vehicle_retire}[m.group(2)](uid,m.group(1),body)
            m=re.fullmatch(r"/requests/([a-f0-9-]{36})/car-report",path)
            if m and role=="passenger" and method=="POST":return self.car_report(uid,m.group(1),body)
            if role=="driver" and path=="/verification/scan" and method=="POST":return 200,self.scan(uid,body)
            if role=="driver" and path=="/verification/work-status" and method=="POST":return 200,self.set_work_status(uid,body)
            if role=="driver" and path=="/verification/dispute" and method=="POST":return 200,self.dispute(uid,body)
            if role=="passenger" and path=="/flights/lookup" and method=="POST":
                if not self.FLIGHT_TRACKING:raise Problem(409,"In signed-in mode, link the flight from the ride after booking")
                return 200,self.flight_lookup(body)
            routed=self._business_route(uid,role,method,path,body)
            if routed is not None:
                return routed
            if path=="/empty-legs" and method=="GET":
                return 200,self.empty_legs(rider=uid if role=="passenger" else None)
            if path=="/empty-legs/mine" and role=="driver" and method=="GET":
                return 200,self.my_empty_legs(uid)
            if path=="/empty-legs" and role=="driver" and method=="POST":
                return 201,self.post_empty_leg(uid,body)
            leg=re.fullmatch(r"/empty-legs/([a-f0-9-]{36})/end",path)
            if leg and role=="driver" and method=="POST":
                return 200,self.end_empty_leg(uid,leg.group(1),body)
            if path=="/shared-trips" and role=="driver" and method=="GET":
                return 200,self.shared_trips(uid)
            shared=re.fullmatch(r"/shared-trips/([a-f0-9-]{36})/take",path)
            if shared and role=="driver" and method=="POST":
                return 200,self.take_shared_trip(uid,shared.group(1),body)
            if path=="/invitations" and role=="driver" and method=="GET":
                return 200,self.invitations(uid)
            if path=="/assignments" and role=="driver" and method=="GET":
                hints=self._guidance(uid)
                rows=[]
                for ride in self._driver_rides(uid):
                    row=itineraries.private_view(self,ride)
                    if ride["id"] in hints:
                        row["connection_plan"]=hints[ride["id"]]
                    rows.append(row)
                return 200,rows
            if path=="/reviews" and role=="reviewer" and method=="GET":
                return 200,self.reviews()
            if path=="/recovery-desk" and role=="reviewer" and method=="GET":
                return 200,[self._request_view(r,share_readiness=False) for r in self._requests.values()
                            if r["status"] in OPEN|ACTIVE]
            match=re.fullmatch(r"/(requests|invitations|reviews)/([a-f0-9-]{36})/(offers|accept|bid|withdraw|decision|release|replacement|flight|pickup|delay|start|complete|no-show|cancel|retry|ack-pickup|rider-stage|driver-stage|issue-pin|safety-report|search-again|messages|call|share|share-stop|share-ride|share-answer|collected|request-payment|pay|tip|flight-change)",path)
            if match:
                area,rid,action=match.groups()
                if area=="requests" and action=="safety-report" and role in ("passenger","driver") and method=="POST":
                    return 201,self.safety_report(uid,role,rid,body)
                if area=="requests" and action=="messages" and role in ("passenger","driver"):
                    if method=="GET":return 200,self.trip_messages(uid,role,rid)
                    if method=="POST":return self.send_message(uid,role,rid,body)
                if area=="requests" and action=="call" and role in ("passenger","driver") and method=="POST":
                    return self.masked_call(uid,role,rid,body)
                if area=="requests" and action=="share" and role=="passenger":
                    if method=="GET":return 200,self.share_status(uid,role,rid)
                    if method=="POST":return self.share_trip(uid,role,rid,body)
                if area=="requests" and action=="share-stop" and role=="passenger" and method=="POST":
                    return self.stop_sharing_trip(uid,role,rid,body)
                if area=="requests" and action=="collected" and role=="driver" and method=="POST":
                    return 200,self.mark_collected(uid,rid,body)
                if area=="requests" and action=="request-payment" and role=="driver" and method=="POST":
                    return 200,self.request_payment(uid,rid,body)
                if area=="requests" and action=="pay" and role=="passenger" and method=="POST":
                    return 200,self.pay_in_app(uid,rid,body)
                if area=="requests" and action=="tip" and role=="passenger" and method=="POST":
                    return 200,self.add_tip(uid,rid,body)
                if area=="requests" and action=="flight-change" and role=="passenger" and method=="POST":
                    if not self.FLIGHT_TRACKING:raise Problem(409,"In signed-in mode, change the flight from the flight plan")
                    return 200,self.change_flight(uid,rid,body)
                if area=="requests" and action=="share-ride" and role=="passenger" and method=="POST":
                    return 200,self.opt_in_sharing(uid,rid,body)
                if area=="requests" and action=="share-answer" and role=="passenger" and method=="POST":
                    return 200,self.answer_sharing(uid,rid,body)
                if area=="requests" and role=="passenger":
                    if action=="offers" and method=="GET":return 200,self.passenger_offers(rid,uid)
                    if action=="accept" and method=="POST":return 200,self.accept(rid,uid,body)
                    if action=="cancel" and method=="POST":return 200,self.cancel(uid,rid,body)
                    if action=="pickup" and method=="POST":return 200,self.change_pickup(uid,rid,body)
                    if action=="rider-stage" and method=="POST":return 200,self.rider_stage(uid,rid,body)
                    if action=="issue-pin" and method=="POST":return 200,self.issue_pin(uid,rid,body)
                    if action=="search-again" and method=="POST":return 200,self.search_again(uid,rid,body)
                if area=="requests" and role=="driver" and method=="POST":
                    if action=="release": return 200,self.release(uid,rid,body)
                    if action=="start":return self.start_verified(uid,rid,body)
                    if action=="driver-stage":return 200,self.driver_stage(uid,rid,body)
                    if action in ("delay","complete","no-show","ack-pickup"):return 200,self.progress(uid,rid,action,body)
                if area=="requests" and role=="reviewer" and method=="POST":
                    if action=="flight":return 200,self.change_pickup(uid,rid,body,flight=True)
                    if action=="retry":return 200,self.retry_recovery(uid,rid,body)
                if area=="invitations" and role=="driver" and action=="replacement" and method=="POST":
                    return 200,self.replacement(uid,rid,body)
                if area=="invitations" and role=="driver" and action=="bid" and method=="POST":
                    return 201,self.bid(uid,rid,body)
                if area=="invitations" and role=="driver" and action=="withdraw" and method=="POST":
                    return 200,self.withdraw(uid,rid,body)
                if area=="reviews" and role=="reviewer" and action=="decision" and method=="POST":
                    return 200,self.review(uid,rid,body)
            raise Problem(404,"Endpoint unavailable for this demo identity")
