# SPDX-License-Identifier: AGPL-3.0-only
"""Authenticated *local* first-ride pilot, entirely synthetic.
Real payments, actual screening, identity verification and public deployment disabled.
"""
from copy import deepcopy
from datetime import timedelta
import re
from .app import Problem, dt, integer
from .community_market import CommunityMarket, fields, request_id, get_enum, new_id, synthetic_profile
from . import itineraries
from . import pilot_accounts as accounts, pilot_finance as finance, community_experience as experience
from .community_recovery import OPEN
from .pilot_safety import SafetyContinuity
from .pilot_support import SupportDesk
from .pilot_flight import FlightContinuity
from .pilot_return_watch import ReturnWatch
from .phone_sign_in import PhoneSignIn
from .provider_sign_in import ProviderSignIn

PILOT_MAPS=("_accounts","_sessions","_login_guard","_phone_codes","_onboarding","_payments","_journal","_refund_requests","_feedback","_support_cases","_support_assignments","_flight_plans","_inbox","_return_watches","_identities","_provider_attempts","_used_tokens","_synthetic_grants")

from .account_deletion import AccountDeletion

class PilotMarket(AccountDeletion, ProviderSignIn, PhoneSignIn, ReturnWatch, FlightContinuity, SupportDesk, SafetyContinuity, CommunityMarket):
    DEMO_FIXTURE_DRIVERS = ()  # signed-in drivers keep their real renewal path
    def __init__(self,clock):
        super().__init__(clock)
        # No fabricated preapproved actors in authenticated mode.
        self._profiles={};self._availability={}
        self.location_buffer=None
        for key in PILOT_MAPS:setattr(self,key,{})
    def _role(self,uid):
        return self._accounts.get(uid,{}).get("role")

    def _account_by_name(self,name):
        return next((a for a in self._accounts.values() if a["username"]==name and a.get("status")!="DELETED"),None)

    def create_account(self,name,secret,role):
        name=accounts.username(name);accounts.password(secret)
        if role not in ("passenger","driver","reviewer"):raise Problem(400,"Invalid role")
        if self._account_by_name(name):raise Problem(409,"Username already exists")
        if len(self._accounts)>=accounts.MAX_ACCOUNTS:raise Problem(409,"Local account capacity reached")
        prefix="rider" if role=="passenger" else role
        uid=prefix+"-"+new_id()
        self._accounts[uid]={"id":uid,"username":name,"role":role,**accounts.credentials(secret)}
        if role=="reviewer" and not self._staff_accounts()[:-1] and not any(r.get("founding") for r in self._staff.values()):
            # #137: the first staff account set up on the server is the founding operations lead.
            self._staff[uid]={"role":"LEAD","status":"ACTIVE","founding":True,"version":1,"updated_by":"local-bootstrap",
                              "reason":"Founding staff account","updated_at":self.clock().isoformat(),"joined_at":self.clock().isoformat()}
        self._event("LOCAL_ACCOUNT_CREATED",uid,"local-bootstrap" if role=="reviewer" else uid)
        return accounts.account_view(self._accounts[uid])

    def login(self,body):
        fields(body,("username","password"))
        name=accounts.username(body["username"]);secret=accounts.password(body["password"]);now=self.clock()
        if not accounts.login_budget(self._login_guard,name,now):
            return 429,{"error":"Login temporarily rate limited"}
        a=self._account_by_name(name)
        if not accounts.matches(secret,a):
            accounts.failed_login(self._login_guard,name,now)
            return 401,{"error":"Invalid username or password"}
        self._login_guard.pop(name,None)
        return self._issue_session(a,now,"LOCAL_LOGIN")

    def _issue_session(self,a,now,event):
        accounts.prune_sessions(self._sessions,now)
        # Bound active sessions per user. New login revokes oldest.
        active=sorted((s["created_at"],key) for key,s in self._sessions.items() if s["uid"]==a["id"])
        while len(active)>=3:del self._sessions[active.pop(0)[1]]
        token=accounts.new_session()
        self._sessions[accounts.token_digest(token)]={"uid":a["id"],"created_at":now.isoformat(),"expires_at":(now+accounts.SESSION_TTL).isoformat()}
        self._event(event,a["id"],a["id"])
        return 200,{"token":token,"account":accounts.account_view(a),"expires_in_seconds":int(accounts.SESSION_TTL.total_seconds())}

    def session(self,token):
        digest=accounts.token_digest(token)
        row=self._sessions.get(digest)
        if not row or dt(row["expires_at"])<=self.clock() or row["uid"] not in self._accounts or self._deleted(row["uid"]):
            raise Problem(401,"Sign in required")
        return self._accounts[row["uid"]],digest

    def _once(self,uid,subject,action,body,operation):
        key=(uid,subject,action,request_id(body["request_id"]))
        prior=self._action_keys.get(key)
        if prior:
            if prior[0]!=body:raise Problem(409,"Request ID reused with different details")
            return tuple(deepcopy(prior[1]))
        self._admit_action(uid,action)
        code,value=operation()
        self._action_keys[key]=(deepcopy(body),[code,deepcopy(value)])
        return code,value

    def _request_details(self,passenger,body):
        required=("request_id","airport","zone","direction","pickup_at","vehicle","seats","bags")
        fields(body,required+("experience",) if isinstance(body,dict) and "experience" in body else required)
        saved=list(self._accounts[passenger].get("favorites",[]))
        # Historical idempotent retries remain valid if the favorite was since removed.
        prior=self._request_keys.get((passenger,request_id(body["request_id"])))
        if prior:
            previous=self._original_requests[prior].get("preferred_driver_id")
            if previous:saved.append(previous)
        return experience.request_details(body,saved)

    def _preference_consent(self,driver):
        return self._accounts.get(driver,{}).get("preference_consent") is True

    def _available(self,driver,ride):
        if self._deleted(driver):return False  # #89
        preferred=ride.get("preferred_driver_id")
        if ride.get("preferred_policy")=="PREFERRED_ONLY" and driver!=preferred:return False
        if preferred==driver and not self._preference_consent(driver):return False
        return super()._available(driver,ride)

    def _invitation_candidates(self,ride,round_number):
        candidates=super()._invitation_candidates(ride,round_number)
        preferred=ride.get("preferred_driver_id")
        if (ride.get("preferred_policy")=="PREFERRED_FIRST" and ride["status"]=="REQUESTED"
            and round_number==1 and preferred in candidates):
            return [preferred]
        return candidates

    def favorites(self,uid):
        return [{"driver_id":d,"accepts_preference":self._preference_consent(d)}
                for d in self._accounts[uid].get("favorites",[])]

    def save_favorite(self,uid,body):
        fields(body,("request_id","ride_id","save"))
        if not isinstance(body["ride_id"],str) or type(body["save"]) is not bool:raise Problem(400,"Invalid favorite action")
        r=self.owner(body["ride_id"],uid)
        if r["status"]!="COMPLETED":raise Problem(409,"Completed ride required")
        driver=r["driver"]
        def operation():
            saved=self._accounts[uid].setdefault("favorites",[])
            if body["save"] and driver not in saved:
                if len(saved)>=20:raise Problem(409,"Saved driver limit reached")
                saved.append(driver)
            elif not body["save"] and driver in saved:saved.remove(driver)
            self._event("PREFERENCE_SAVED" if body["save"] else "PREFERENCE_REMOVED",r["id"],uid)
            return 200,self.favorites(uid)
        return self._once(uid,r["id"],"favorite",body,operation)

    def preference_consent(self,uid,body):
        fields(body,("request_id","enabled"))
        if type(body["enabled"]) is not bool:raise Problem(400,"Boolean consent required")
        def operation():
            if uid not in self._profiles:raise Problem(403,"Reviewed profile required")
            self._accounts[uid]["preference_consent"]=body["enabled"]
            self._expire_market()
            self._event("PREFERENCE_CONSENT_CHANGED",uid,uid)
            return 200,{"enabled":self._preference_consent(uid)}
        return self._once(uid,uid,"preference-consent",body,operation)

    def allow_fallback(self,uid,rid,body):
        fields(body,("request_id","expected_version"))
        self.owner(rid,uid)
        def operation():
            r=self.owner(rid,uid)
            if r["status"] not in OPEN or r.get("preferred_policy")!="PREFERRED_ONLY":
                raise Problem(409,"Exclusive search is not open")
            if integer(body["expected_version"],1,1000000,"expected_version")!=r["version"]:
                raise Problem(409,"Ride changed; refresh")
            self._close_market(rid)
            r.update(preferred_policy="ANY",preferred_driver_id=None,version=r["version"]+1)
            self._invite(r)
            self._refresh_recovery(r)
            self._event("PREFERENCE_FALLBACK_ALLOWED",rid,uid)
            return 200,self._request_view(r)
        return self._once(uid,rid,"preference-fallback",body,operation)

    def repeat(self,uid,rid,body):
        fields(body,("request_id","pickup_at"))
        r=self.owner(rid,uid)
        if r["status"]!="COMPLETED":raise Problem(409,"Completed ride required")
        fresh={k:r[k] for k in ("airport","zone","direction","vehicle","seats","bags")}
        if r["direction"] == "CITY":
            fresh["destination_zone"] = r["destination_zone"]
        fresh.update(request_id=body["request_id"],pickup_at=body["pickup_at"])
        fresh["experience"]={k:deepcopy(r.get(k,default)) for k,default in (
            ("stops",[]),("child_seats",0),("wheelchair_accessible",False))}
        fresh["experience"].update(preferred_policy="ANY",preferred_driver_id=None)
        def create_repeat():
            points = self._trip_points.get(rid)
            if not points:
                return 201,self.create(uid,fresh)
            command = {k:fresh[k] for k in ("vehicle","seats","bags","experience","pickup_at")}
            command.update(request_id=new_id(),return_at=None)
            if r.get("comfort"):
                command["comfort"] = deepcopy(r["comfort"])
            if r.get("pickup_point"):
                command.update(origin=dict(r["pickup_point"]),destination=dict(r["dropoff_point"]))
            else:
                command.update(origin_id=points["origin_id"],destination_id=points["destination_id"])
            _, receipt = itineraries.submit(self,uid,command)
            return 201,itineraries.private_view(self,self._requests[receipt["ride_ids"][0]])
        return self._once(uid,rid,"repeat",body,create_repeat)

    def passenger_offers(self,rid,uid):
        rows=super().passenger_offers(rid,uid)
        saved=self._accounts[uid].get("favorites",[])
        ratings=self._driver_ratings()
        for o in rows:
            o["saved_driver"]=o["driver_label"] in saved
            o["driver_rating"]=ratings.get(o["driver_label"])
        return rows

    MIN_RATINGS_SHOWN=3  # fewer than this and one rider's score could be picked out

    def _driver_ratings(self):
        """Average rider rating per driver (in tenths), only once a driver has MIN_RATINGS_SHOWN ratings."""
        totals={}
        for row in self._feedback.values():
            ride=self._requests.get(row["ride_id"])
            if row["author_role"]!="passenger" or not ride or not ride.get("driver"):continue
            t=totals.setdefault(ride["driver"],[0,0]);t[0]+=row["rating"];t[1]+=1
        return {d:{"average10":(10*total+count//2)//count,"count":count}
                for d,(total,count) in totals.items() if count>=self.MIN_RATINGS_SHOWN}

    def onboarding_submit(self,uid,body):
        extended=isinstance(body,dict) and "vehicle" in body
        fields(body,("request_id","fixture","vehicle","child_seats","wheelchair_accessible") if extended else ("request_id","fixture"))
        vehicle=get_enum(body["vehicle"],experience.CAPACITY,"test vehicle") if extended else "SEDAN"
        child,wheelchair=experience.equipment(body) if extended else (0,False)
        if wheelchair and vehicle not in ("XL","SUV"):raise Problem(400,"Test wheelchair fixture requires XL or SUV")
        fixture=get_enum(body["fixture"],("VALID_TEST_DOCUMENTS","EXPIRED_TEST_DOCUMENTS"),"sample document set")
        def operation():
            old=self._onboarding.get(uid)
            if old and old["status"] in ("PENDING","APPROVED"):
                raise Problem(409,"Existing pending or approved test application")
            row={"driver_id":uid,"username":self._accounts[uid]["username"],"fixture":fixture,"status":"PENDING",
                 "version":(old["version"]+1 if old else 1),"submitted_at":self.clock().isoformat(),"synthetic":True}
            if extended:row.update(vehicle=vehicle,child_seats=child,wheelchair_accessible=wheelchair)
            self._onboarding[uid]=row
            self._event("TEST_ONBOARDING_SUBMITTED",uid,uid)
            return 201,deepcopy(row)
        return self._once(uid,uid,"onboarding-submit",body,operation)

    def onboarding_decide(self,reviewer,uid,body):
        fields(body,("request_id","expected_version","decision","reason"))
        decision=get_enum(body["decision"],("APPROVE","REJECT"),"decision")
        reason=get_enum(body["reason"],("SYNTHETIC_DOCUMENT_CHECKED","EXPIRED_OR_INVALID","NEEDS_REVIEW"),"reason")
        def operation():
            row=self._onboarding.get(uid)
            if not row:raise Problem(404,"Application not found")
            if row["status"]!="PENDING" or row["version"]!=integer(body["expected_version"],1,1000,"expected_version"):
                raise Problem(409,"Application changed")
            if decision=="APPROVE":
                if row["fixture"]!="VALID_TEST_DOCUMENTS" or reason!="SYNTHETIC_DOCUMENT_CHECKED":
                    raise Problem(409,"Test evidence fails approval")
                self._profiles[uid]=experience.fixture_profile(synthetic_profile(self.clock()),row.get("vehicle","SEDAN"),row.get("child_seats",0),row.get("wheelchair_accessible",False))
                self._profiles[uid]["test_only"]=True
                self._availability[uid]={"available":False,"until":None,"version":1}
            row.update(status="APPROVED" if decision=="APPROVE" else "REJECTED",version=row["version"]+1,
                       reason=reason,decided_at=self.clock().isoformat())
            self._event("TEST_ONBOARDING_"+decision,uid,reviewer)
            return 200,deepcopy(row)
        return self._once(reviewer,uid,"onboarding-decision",body,operation)

    def checkout(self,uid,rid,body):
        fields(body,("request_id","offer_id","scenario"))
        scenario=get_enum(body["scenario"],("APPROVE_TEST","DECLINE_TEST"),"simulator scenario")
        self.owner(rid,uid)
        def operation():
            r=self.owner(rid,uid)
            oid=body["offer_id"]
            if not isinstance(oid,str):raise Problem(400,"Invalid offer ID")
            o=self._offers.get(oid)
            if r["status"]!="REQUESTED" or rid in self._payments or not o or o["request"]!=rid or o["status"]!="OFFERED" or o["expires_at"]<=self.clock():
                raise Problem(409,"Offer not eligible for checkout")
            self._active_invite(o["driver"],o["invitation"])
            if not self._return_offer_valid(o):raise Problem(409,"Return offer no longer fits; choose another offer")
            finance.locked_total(o["pricing"])
            if scenario=="DECLINE_TEST":
                self._event("TEST_AUTHORIZATION_DECLINED",rid,uid)
                return 402,{"error":"Simulated payment declined; ride not assigned","synthetic":True}
            # In this local adapter, authorization and assignment commit together.
            super(PilotMarket,self).accept(rid,uid,{"offer_id":oid})
            self._payments[rid]=finance.authorize(self._requests[rid],self.clock())
            self._event("TEST_AUTHORIZED",rid,uid)
            return 200,self._request_view(self._requests[rid])
        return self._once(uid,rid,"checkout",body,operation)

    def _after_reprice(self,r):
        # #93: an accepted drop-off change moves the test authorization to the new locked total.
        p=self._payments.get(r["id"])
        if not p or p["state"]!="AUTHORIZED":
            raise Problem(409,"Test authorization required")
        p.update(quote=deepcopy(r["locked_pricing"]),amount_cents=finance.locked_total(r["locked_pricing"]),
                 reauthorized_at=self.clock().isoformat())
        self._event("TEST_REAUTHORIZED",r["id"],r.get("driver"))

    def _collect_extras(self,r):
        # #95: captured right after the fare, like a tip added during the ride.
        x=r.get("extras")
        p=self._payments.get(r["id"])
        if not x or x.get("status")!="DUE" or not p or p["state"]!="CAPTURED":
            return
        finance.capture_extras(p,x,self._journal,self.clock())
        x.update(status="PAID",paid_at=self.clock().isoformat())
        self._event("TEST_EXTRAS_CAPTURED",r["id"],r["passenger"])

    def _tip_card_cost(self,cents,ride):
        # Signed-in checkout prices card processing at an illustrative 2.9% (community_market.breakdown);
        # the tip rides on the same card payment, so no second fixed fee.
        return (cents*290+9999)//10000

    def _settle_tip(self,r):
        tip=r.get("tip")
        p=self._payments.get(r["id"])
        if not tip or r["status"]!="COMPLETED" or tip["status"]=="PAID" or not p or p["state"] not in ("CAPTURED","REFUNDED"):
            return
        finance.capture_tip(p,tip,self._journal,self.clock())
        tip.update(status="PAID",paid_at=self.clock().isoformat())
        self._event("TEST_TIP_CAPTURED",r["id"],r["passenger"])

    def _request_view(self,ride,share_readiness=True):
        result=super()._request_view(ride,share_readiness)
        p=self._payments.get(ride["id"])
        if p:result["payment_status"]=p["state"]
        return result

    def start_verified(self,uid,rid,body):
        r=self._requests.get(rid)
        if r and r.get("driver")==uid and r["status"]=="ASSIGNED" and self._payments.get(rid,{}).get("state")!="AUTHORIZED":
            raise Problem(409,"Test authorization required")
        return super().start_verified(uid,rid,body)

    def progress(self,uid,rid,action,body):
        r=self._requests.get(rid)
        active=bool(r and r.get("driver")==uid and r["status"]=="IN_PROGRESS")
        if action=="complete" and active and self._payments.get(rid,{}).get("state")!="AUTHORIZED":
            raise Problem(409,"Missing test authorization")
        result=super().progress(uid,rid,action,body)
        if action=="complete" and active and self._requests[rid]["status"]=="COMPLETED":
            p=self._payments[rid]
            finance.capture(p,self._requests[rid],self._journal,self.clock())
            self._settle_tip(self._requests[rid])  # a tip added during the ride is captured right after the fare
            self._collect_extras(self._requests[rid])  # #95: waiting and approved tolls
            if self.location_buffer:self.location_buffer.clear(rid)
            self._event("TEST_CAPTURED",rid,uid)
        return result

    def cancel(self,uid,rid,body):
        result=super().cancel(uid,rid,body)
        p=self._payments.get(rid)
        if p and self._requests[rid]["status"]=="CANCELLED" and p["state"]=="AUTHORIZED":
            # No unapproved cancellation fee charged; flag review retained.
            finance.void(p,self.clock())
            if self.location_buffer:self.location_buffer.clear(rid)
            self._event("TEST_AUTHORIZATION_VOIDED",rid,uid)
        return result

    def release(self,uid,rid,body):
        r=self._requests.get(rid)
        current=bool(r and r.get("driver")==uid and r["status"]=="ASSIGNED")
        result=super().release(uid,rid,body)
        if current and self.location_buffer:self.location_buffer.clear(rid)
        return result

    # Book now assigns the first accepting driver without the rider's checkout step,
    # so it stays in the quick demo until payment holds exist (payments lane).
    BOOK_NOW_ALLOWED = False
    SIMULATE_CAR = False   # real shared points only (trip_live)
    # Driver businesses (#116): off unless the synthetic pilot is started with RIDEGURU_PILOT_BUSINESS=1.
    # When on, codes are random, joining needs consent and owner-proposed rides go through checkout.
    BUSINESS = False
    RANDOM_CODES = True
    CONSENT_REQUIRED = True
    CHECKOUT_PROPOSALS = True
    FLIGHT_TRACKING = False  # signed-in mode links flights through flight plans
    # Driver checks (#127): off unless the synthetic pilot starts with RIDEGURU_PILOT_VERIFICATION=1.
    # When on, every driver needs a reviewer's approval of their (sample) documents as well as onboarding.
    VERIFICATION = False
    AUTO_APPROVE = False
    LEGACY_PASS = False
    PROFILE_FROM_VERIFICATION = False
    PAYMENT_CHOICE = False  # signed-in checkout stays as is until real payments support the choice
    QUOTE_VEHICLES = ("SEDAN", "COMFORT", "XL", "SUV", "PREMIUM")

    def opt_in_sharing(self,uid,rid,body):
        # Shared trips skip per-rider checkout, so they stay in the quick demo until
        # payment holds for each rider of a shared trip exist (payments lane).
        if body.get("max_stops"):
            raise Problem(409,"Shared rides are in the quick demo for now")
        return super().opt_in_sharing(uid,rid,body)

    def _shared_point(self,r):
        # The driver's live point, only while they share it during the trip.
        if not self.location_buffer or not r.get("driver") or self._safety_block(r["id"]):return None
        view=self.location_buffer.view(r["id"],r["passenger"],r["driver"],self.clock())
        point=view["peer_location"]
        return {"lat":round(point["lat"],4),"lon":round(point["lon"],4),"age_seconds":view["peer_age_seconds"]} if point else None

    def change_pickup(self,uid,rid,body,flight=False):
        if flight:
            raise Problem(409,"Link a test flight and use normalized flight observation")
        result=super().change_pickup(uid,rid,body,flight)
        if self.location_buffer and self._requests[rid].get("pickup_change_pending"):self.location_buffer.clear(rid)
        return result

    def location_context(self,uid,role,rid,active=True):
        r=self._requests.get(rid)
        if not r or role not in ("passenger","driver") or (role=="passenger" and r["passenger"]!=uid) or (role=="driver" and r.get("driver")!=uid):
            raise Problem(404,"Ride not found")
        if active and (r["status"] not in ("ASSIGNED","IN_PROGRESS") or r.get("pickup_change_pending")):
            raise Problem(409,"Location requires current confirmed assignment")
        return r

    def location(self,uid,role,rid,action,method,body):
        withdrawing=action=="location-consent" and method=="POST" and isinstance(body,dict) and body.get("share") is False
        r=self.location_context(uid,role,rid,active=not withdrawing)
        if self.location_buffer is None:raise Problem(503,"Local location service unavailable")
        if not withdrawing and (self._safety_block(rid) or self._held_cases(r["driver"]) or self._coordination_locked(r)):
            self.location_buffer.clear(rid)
            raise Problem(409,"Location unavailable during pickup or safety review")
        if action=="location-snapshot" and method=="POST":
            fields(body,("expected_version","share","lat","lon","accuracy_m","observed_at","source"))
            version=integer(body["expected_version"],1,1000000000,"expected_version")
            if version!=r["version"]:raise Problem(409,"Ride changed. Refresh before sharing")
            if body["share"] is not True:raise Problem(400,"Explicit consent required")
            point={k:v for k,v in body.items() if k not in ("expected_version","share")}
            result=self.location_buffer.publish(rid,uid,self.clock(),point,snapshot=True)
            self._event("LOCATION_SNAPSHOT_SHARED",rid,uid)
            return 200,result
        peer=r.get("driver") if role=="passenger" else r["passenger"]
        now=self.clock()
        if action=="location" and method=="GET":return 200,self.location_buffer.view(rid,uid,peer,now)
        if action=="location-consent" and method=="POST":
            fields(body,("share",))
            result=self.location_buffer.consent(rid,uid,now,body["share"])
            self._event("LOCATION_CONSENT_ENABLED" if body["share"] else "LOCATION_CONSENT_WITHDRAWN",rid,uid)
            return 200,result
        if action=="location" and method=="POST":return 200,self.location_buffer.publish(rid,uid,now,body)
        raise Problem(404,"Unknown location action")

    def payment(self,uid,rid):
        self.owner(rid,uid)
        p=self._payments.get(rid)
        if not p:raise Problem(404,"No payment")
        result=finance.rider_view(p)
        result["refund_request"]=deepcopy(self._refund_requests.get(rid))
        return result

    def refund_request(self,uid,rid,body):
        fields(body,("request_id","reason"))
        reason=get_enum(body["reason"],("SERVICE_ISSUE","FARE_DISPUTE","OTHER"),"refund reason")
        self.owner(rid,uid)
        def operation():
            p=self._payments.get(rid)
            if not p or p["state"]!="CAPTURED" or rid in self._refund_requests:
                raise Problem(409,"No refundable captured ride or request already exists")
            row={"ride_id":rid,"status":"REQUESTED","reason":reason,"created_at":self.clock().isoformat(),"synthetic":True}
            self._refund_requests[rid]=row
            self._event("TEST_REFUND_REQUESTED",rid,uid)
            return 201,deepcopy(row)
        return self._once(uid,rid,"refund-request",body,operation)

    def finance_decision(self,uid,rid,action,body):
        fields(body,("request_id","decision"))
        choice=get_enum(body["decision"],("PAY_TEST",) if action=="payout" else ("REFUND_TEST","REJECT_TEST"),"finance decision")
        def operation():
            p=self._payments.get(rid)
            if not p:raise Problem(404,"Payment not found")
            req=self._refund_requests.get(rid)
            if action=="payout":
                if req and req["status"]=="REQUESTED":raise Problem(409,"Refund review pending; payout on hold")
                tip_due=p.get("tip_payout_status")=="AVAILABLE"
                if p["payout_status"]=="AVAILABLE" or not tip_due:
                    finance.payout(p,self._journal,self.clock())
                    self._event("TEST_PAYOUT",rid,uid)
                if tip_due:  # the tip goes out with the fare, or on its own if the fare was paid out already
                    finance.tip_payout(p,self._journal,self.clock())
                    self._event("TEST_TIP_PAYOUT",rid,uid)
            else:
                if not req or req["status"]!="REQUESTED":raise Problem(409,"Refund request not pending")
                if choice=="REFUND_TEST":
                    finance.refund(p,self._journal,self.clock())
                    req["status"]="REFUNDED"
                    self._event("TEST_REFUNDED",rid,uid)
                else:
                    req["status"]="REJECTED"
                    self._event("TEST_REFUND_REJECTED",rid,uid)
            return 200,{"ride_id":rid,"state":p["state"],"payout_status":p["payout_status"],"refund_request":deepcopy(req),"synthetic":True}
        return self._once(uid,rid,action,body,operation)

    def driver_wallet(self,uid):
        rows=[{"ride_id":p["ride_id"],"driver_earnings_cents":p["quote"]["driver_payout_cents"]+p.get("extras_cents",0),
               "state":p["state"],"payout_status":p["payout_status"],
               "tip_cents":p.get("tip_cents",0),"tip_payout_status":p.get("tip_payout_status")}
              for p in [v for _,v in self._archived().entities("_payments",person=uid)]+list(self._payments.values()) if p.get("driver")==uid]
        for r in rows:
            r["refund_hold"]=self._refund_requests.get(r["ride_id"],{}).get("status")=="REQUESTED"
        return {"rides":rows,"available_cents":sum(r["driver_earnings_cents"] for r in rows if r["payout_status"]=="AVAILABLE" and not r["refund_hold"]),
                "held_cents":sum(r["driver_earnings_cents"] for r in rows if r["payout_status"]=="AVAILABLE" and r["refund_hold"]),
                "simulated_paid_cents":sum(r["driver_earnings_cents"] for r in rows if r["payout_status"]=="SIMULATED_PAID"),
                # Tips: the driver's in full (issue #88); a fare refund doesn't take them back.
                "tips_available_cents":sum(r["tip_cents"] for r in rows if r["tip_payout_status"]=="AVAILABLE"),
                "tips_paid_cents":sum(r["tip_cents"] for r in rows if r["tip_payout_status"]=="SIMULATED_PAID"),"synthetic":True}

    def finance_desk(self):
        past=self._archived()
        refunds=dict(past.entities("_refund_requests"))
        return [{**finance.rider_view(p),"refund_request":deepcopy(self._refund_requests.get(rid,refunds.get(rid)))}
                for rid,p in past.entities("_payments")+list(self._payments.items())]

    def pilot_dispatch(self,method,path,token,body):
        if path=="/health" and method=="GET":return 200,{"status":"ok","mode":"authenticated-local-pilot","synthetic":True}
        if path=="/auth/register" and method=="POST":
            fields(body,("username","password","role"))
            role=get_enum(body["role"],("passenger","driver"),"role")
            return 201,self.create_account(body["username"],body["password"],role)
        if path=="/auth/login" and method=="POST":return self.login(body)
        if path=="/public/ledger" and method=="GET":return 200,self.public_ledger()
        if path=="/public/rates" and method=="GET":
            from . import rate_cards
            return 200,rate_cards.public(self.clock())
        if path=="/public/service-policy" and method=="GET":
            return 200,self.public_service_policy()
        if path.startswith("/public/trip/") and method=="GET":return self.public_trip(path[len("/public/trip/"):])
        if path=="/auth/phone/start" and method=="POST":return self.phone_start(body)
        if path=="/auth/phone/verify" and method=="POST":return self.phone_verify(body)
        if path=="/auth/providers" and method=="GET":return 200,self.providers()
        if path=="/auth/provider/start" and method=="POST":return self.provider_start(body)
        if path=="/auth/provider/synthetic" and method=="POST":return self.provider_synthetic(body)
        if path=="/auth/provider/exchange" and method=="POST":return self.provider_exchange(body)
        actor,digest=self.session(token);uid,role=actor["id"],actor["role"]
        if path=="/auth/me" and method=="GET":return 200,accounts.account_view(actor)
        if path=="/auth/methods" and method=="GET":return 200,self.sign_in_methods(actor)
        if path=="/auth/provider/link" and method=="POST":return self.provider_link(actor,digest,body)
        if path=="/auth/provider/unlink" and method=="POST":return self.provider_unlink(actor,digest,body)
        if path=="/auth/profile" and method=="POST":return self.set_display_name(actor,body)
        if path=="/auth/logout" and method=="POST":
            fields(body,());self._sessions.pop(digest)
            if self.location_buffer:self.location_buffer.clear_user(uid)
            return 200,{"status":"LOGGED_OUT"}
        if role=="reviewer":
            # #137: every signed-in staff request, pilot routes included, goes through the team gate
            # (role, membership status, audit). Before, pilot-only staff routes skipped it.
            with self._lock:
                return self.staff_dispatch(method,path,uid,body,lambda:self._pilot_routes(method,path,uid,role,body,gated=True))
        return self._pilot_routes(method,path,uid,role,body)

    def _pilot_routes(self,method,path,uid,role,body,gated=False):
        if path=="/return-watch" and role=="driver":
            self._refresh()
            if method=="GET":return 200,self.watch_view(uid)
            if method=="POST":return self.save_watch(uid,body)
        if path=="/return-impact" and role=="reviewer" and method=="GET":
            self._refresh()
            return 200,self.return_impact()
        m=re.fullmatch(r"/invitations/([a-f0-9-]{36})/return-offer",path)
        if m and role=="driver" and method=="POST":
            self._refresh()
            return self.submit_return_offer(uid,m.group(1),body)
        if path=="/flight-plans" and method=="GET":
            return 200,self.flight_plans(uid,role)
        if path=="/notifications" and method=="GET":
            self._refresh()
            return 200,self.notices(uid)
        m=re.fullmatch(r"/notifications/([a-f0-9]{64})/read",path)
        if m and method=="POST":
            self._refresh()
            return 200,self.read_notice(uid,m.group(1),body)
        m=re.fullmatch(r"/requests/([a-f0-9-]{36})/(flight-plan|flight-observation|flight-decision)",path)
        if m and method=="POST":
            rid,action=m.groups()
            self._refresh()
            if role=="passenger" and action=="flight-plan":return 200,self.link_flight(uid,rid,body)
            if role=="reviewer" and action=="flight-observation":return 200,self.observe_flight(uid,rid,body)
            if role=="passenger" and action=="flight-decision":return 200,self.decide_flight(uid,rid,body)
            raise Problem(404,"Endpoint unavailable")
        if path=="/feedback" and method=="GET":
            return 200,self.feedback_list(uid,role)
        if path=="/support-cases" and method=="GET":
            return 200,self.support_list(uid,role)
        if path=="/support-prior-rides" and role=="driver" and method=="GET":
            return 200,self.prior_support_rides(uid)
        m=re.fullmatch(r"/requests/([a-f0-9-]{36})/(feedback|support)",path)
        if m and role in ("passenger","driver") and method=="POST":
            rid,action=m.groups()
            return self.submit_feedback(uid,role,rid,body) if action=="feedback" else self.open_support(uid,role,rid,body)
        m=re.fullmatch(r"/support-cases/([a-f0-9-]{36})/(decision|reopen|withdraw|share|respond)",path)
        if m and method=="POST":
            return self.support_action(uid,role,*m.groups(),body)
        if path=="/eligibility" and role=="driver" and method=="GET":
            return 200,self.eligibility_status(uid)
        if path=="/eligibility/renewal" and role=="driver" and method=="POST":
            return self.renewal_submit(uid,body)
        m=re.fullmatch(r"/eligibility/([a-z0-9-]{1,80})/decision",path)
        if m and role=="reviewer" and method=="POST":
            return self.renewal_decide(uid,m.group(1),body)
        if path=="/safety-restrictions" and role=="driver" and method=="GET":
            return 200,self.driver_holds(uid)
        m=re.fullmatch(r"/safety-restrictions/([a-f0-9-]{36})/(decision|appeal)",path)
        if m and method=="POST":
            cid,action=m.groups()
            if role=="reviewer" and action=="decision":return self.hold_decide(uid,cid,body)
            if role=="driver" and action=="appeal":return self.appeal_hold(uid,cid,body)
        m=re.fullmatch(r"/requests/([a-f0-9-]{36})/(request-reset|review-reset|review-recovery)",path)
        if m and method=="POST":
            rid,action=m.groups()
            self._refresh()
            if role=="passenger" and action=="request-reset":return 200,self.request_reset(uid,rid,body)
            if role=="reviewer" and action=="review-reset":return 200,self.reset_coordination(uid,rid,body)
            if role=="reviewer" and action=="review-recovery":return 200,self.review_recovery(uid,rid,body)
        if path=="/favorites" and role=="passenger":
            if method=="GET":return 200,self.favorites(uid)
            if method=="POST":return self.save_favorite(uid,body)
        if path=="/preference-consent" and role=="driver":
            if method=="GET":return 200,{"enabled":self._preference_consent(uid)}
            if method=="POST":return self.preference_consent(uid,body)
        m=re.fullmatch(r"/requests/([a-f0-9-]{36})/(repeat|allow-fallback)",path)
        if m and role=="passenger" and method=="POST":
            self._refresh()
            rid,action=m.groups()
            return self.repeat(uid,rid,body) if action=="repeat" else self.allow_fallback(uid,rid,body)
        if path=="/onboarding" and role=="driver":
            if method=="GET":return 200,deepcopy(self._onboarding.get(uid,{"status":"NOT_SUBMITTED","synthetic":True}))
            if method=="POST":return self.onboarding_submit(uid,body)
        if path=="/onboarding-queue" and role=="reviewer" and method=="GET":return 200,deepcopy(list(self._onboarding.values()))
        if path=="/wallet" and role=="driver" and method=="GET":return 200,self.driver_wallet(uid)
        if path=="/account/delete" and method=="POST":return 200,self.delete_account(uid,role,body)
        if path=="/finance-desk" and role=="reviewer" and method=="GET":return 200,self.finance_desk()
        if path=="/finance-journal" and role=="reviewer" and method=="GET":
            return 200,deepcopy([v for _,v in self._archived().entities("_journal")]+list(self._journal.values()))
        m=re.fullmatch(r"/onboarding/([a-z0-9-]{1,80})/decision",path)
        if m and role=="reviewer" and method=="POST":return self.onboarding_decide(uid,m.group(1),body)
        m=re.fullmatch(r"/requests/([a-f0-9-]{36})/(location|location-consent|location-snapshot|route-preview)",path)
        if m:
            rid,action=m.groups()
            if action=="route-preview" and method=="GET":
                r=self.location_context(uid,role,rid,active=False)
                return 200,{k:r[k] for k in ("zone","airport","direction","destination_zone","distance_miles10","duration_min","stop_extra_minutes","stop_extra_miles10") if k in r}
            return self.location(uid,role,rid,action,method,body)
        m=re.fullmatch(r"/requests/([a-f0-9-]{36})/(checkout|accept|payment|refund-request)",path)
        if m:
            rid,action=m.groups()
            if role=="passenger":
                if action=="accept":raise Problem(409,"Use simulated checkout to authorize and reserve")
                if action=="checkout" and method=="POST":return self.checkout(uid,rid,body)
                if action=="payment" and method=="GET":return 200,self.payment(uid,rid)
                if action=="refund-request" and method=="POST":return self.refund_request(uid,rid,body)
            raise Problem(404,"Endpoint unavailable")
        m=re.fullmatch(r"/finance/([a-f0-9-]{36})/(payout|refund)",path)
        if m and role=="reviewer" and method=="POST":return self.finance_decision(uid,*m.groups(),body)
        if gated:   # already through the team gate: don't gate and audit twice
            with self._lock:
                return self._route(method,path,(uid,role),body)
        return super().dispatch(method,path,(uid,role),body)
