# SPDX-License-Identifier: AGPL-3.0-only
from datetime import datetime,timedelta,timezone
from pathlib import Path
import concurrent.futures
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from backend.app import Problem
from backend.community_store import SCHEMA_VERSION, SQLiteMarket

SECRET="synthetic-test-password-123"

class PilotTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/"pilot.sqlite3";self.now=datetime(2026,12,17,12,tzinfo=timezone.utc)
        self.market=self.reopen();self.market.bootstrap_reviewer("review-test",SECRET)
        self.tokens={};self.actors={};self.n=0
        self.login("review-test")
        self.register("rider-test","passenger");self.register("driver-test","driver")
    def reopen(self):return SQLiteMarket(self.path,lambda:self.now,mode="pilot")
    def token(self):
        self.n+=1;return f"pilot-action-{self.n:06d}"
    def result(self,who,method,path,body=None,market=None):
        return (market or self.market).pilot_dispatch(method,path,self.tokens.get(who),body or {})
    def call(self,who,method,path,body=None,expected=200):
        code,res=self.result(who,method,path,body)
        self.assertEqual(code,expected,res);return res
    def post(self,who,path,body,expected=200):return self.call(who,"POST",path,body,expected)
    def get(self,who,path):return self.call(who,"GET",path)
    def login(self,name):
        res=self.post(None,"/auth/login",{"username":name,"password":SECRET})
        self.tokens[name]=res["token"];self.actors[name]=res["account"]["id"]
        return res
    def register(self,name,role):
        self.post(None,"/auth/register",{"username":name,"password":SECRET,"role":role},201);self.login(name)
    def bad(self,status,fn):
        with self.assertRaises(Problem) as err:fn()
        self.assertEqual(err.exception.status,status)
    def approve(self,driver="driver-test"):
        row=self.post(driver,"/onboarding",{"request_id":self.token(),"fixture":"VALID_TEST_DOCUMENTS"},201)
        self.post("review-test",f"/onboarding/{row['driver_id']}/decision",{"request_id":self.token(),"expected_version":row["version"],"decision":"APPROVE","reason":"SYNTHETIC_DOCUMENT_CHECKED"})
        a=self.get(driver,"/availability")
        self.post(driver,"/availability",{"available":True,"until":(self.now+timedelta(days=1)).isoformat(),"expected_version":a["version"],"request_id":self.token()})
    def request(self,who="rider-test",minutes=60):
        return self.post(who,"/requests",dict(request_id=self.token(),airport="IAH",zone="Katy",direction="TO_AIRPORT",
            pickup_at=(self.now+timedelta(minutes=minutes)).isoformat(),vehicle="SEDAN",seats=2,bags=2),201)
    def bid(self,driver="driver-test"):
        i=self.get(driver,"/invitations")[0]
        return self.post(driver,f"/invitations/{i['invitation_id']}/bid",{"request_id":self.token(),"driver_fare_cents":7500},201)
    def checkout(self,r,o,scenario="APPROVE_TEST",expected=200):
        return self.post("rider-test",f"/requests/{r['id']}/checkout",{"request_id":self.token(),"offer_id":o["offer_id"],"scenario":scenario},expected)
    def assigned(self):
        self.approve();r=self.request();o=self.bid();self.checkout(r,o);return r
    def current(self,r):
        return next(x for x in self.get("rider-test","/requests") if x["id"]==r["id"])
    def action(self,r,who,action,**details):
        return self.post(who,f"/requests/{r['id']}/{action}",{"request_id":self.token(),"expected_version":self.current(r)["version"],**details})
    def complete(self,r,driver="driver-test"):
        self.now+=timedelta(hours=1)
        self.action(r,driver,"driver-stage",stage="EN_ROUTE")
        self.action(r,driver,"driver-stage",stage="ARRIVED")
        pin=self.action(r,"rider-test","issue-pin",identity_matched=True)["pin"]
        self.action(r,driver,"start",pin=pin)
        self.now+=timedelta(minutes=10)
        return self.action(r,driver,"complete")
    def payinfo(self,r):return self.get("rider-test",f"/requests/{r['id']}/payment")

    def inbound(self,minutes=60):
        self.approve()
        r=self.post("rider-test","/requests",dict(request_id=self.token(),airport="IAH",zone="Katy",direction="FROM_AIRPORT",
            pickup_at=(self.now+timedelta(minutes=minutes)).isoformat(),vehicle="SEDAN",seats=2,bags=2),201)
        self.checkout(r,self.bid())
        return r

    def link(self,r,buffer=45,scheduled=None):
        scheduled=scheduled or (datetime.fromisoformat(r["pickup_at"])-timedelta(minutes=buffer))
        self.action(r,"rider-test","flight-plan",flight_ref="TEST-1234",scheduled_at=scheduled.isoformat(),buffer_minutes=buffer)
        return self.get("rider-test","/flight-plans")[0]

    def flight_body(self,r,status,estimated=None,**overrides):
        p=self.get("rider-test","/flight-plans")[0]
        return {"request_id":self.token(),"expected_version":self.current(r)["version"],
                "flight_ref":p["flight_ref"],"airport":p["airport"],"scheduled_at":p["scheduled_at"],"generation":p["generation"],
                "observed_at":self.now.isoformat(),"status":status,"estimated_at":estimated.isoformat() if estimated else None,**overrides}

    def observe(self,r,status,estimated=None,**overrides):
        return self.post("review-test",f"/requests/{r['id']}/flight-observation",self.flight_body(r,status,estimated,**overrides))

    def notice_kinds(self,who):
        return {n["kind"] for n in self.get(who,"/notifications")}

    def test_inbound_delay_suggests_later_pickup_without_cancelling(self):
        r=self.inbound();self.link(r);payment=self.payinfo(r)
        target=self.now+timedelta(minutes=105)
        self.observe(r,"DELAYED",target-timedelta(minutes=45))
        current=self.current(r);f=current["flight_advisory"]
        self.assertEqual(current["pickup_at"],r["pickup_at"])
        self.assertEqual(current["status"],"ASSIGNED")
        self.assertEqual(self.payinfo(r),payment)
        self.assertTrue(f["review_required"])
        self.assertEqual(f["proposed_pickup_at"],target.isoformat())
        self.assertEqual(f["driver_feasibility"],"FEASIBLE_ESTIMATE")
        self.assertIn("FLIGHT_REVIEW_REQUIRED",self.notice_kinds("driver-test"))
        self.action(r,"rider-test","flight-decision",decision="APPLY_LATER_PICKUP")
        current=self.current(r)
        self.assertEqual(current["pickup_at"],target.isoformat())
        self.assertTrue(current["pickup_change_pending"])
        self.assertFalse(current["flight_advisory"]["review_required"])
        self.assertEqual(self.payinfo(r),payment)
        self.action(r,"driver-test","ack-pickup")
        self.assertFalse(self.current(r)["pickup_change_pending"])

    def test_late_arrival_conflict_requires_release_not_auto_reassignment(self):
        r=self.inbound();self.link(r)
        second=self.request(minutes=155);self.checkout(second,self.bid())
        self.observe(r,"DELAYED",self.now+timedelta(minutes=60))
        self.assertEqual(self.current(r)["flight_advisory"]["driver_feasibility"],"CONFLICT_OR_ELIGIBILITY")
        self.action(r,"rider-test","flight-decision",decision="APPLY_LATER_PICKUP")
        self.assertEqual(self.current(r)["schedule_status"],"CONFLICT")
        self.bad(409,lambda:self.action(r,"driver-test","ack-pickup"))
        self.assertEqual(self.current(second)["status"],"ASSIGNED")
        self.action(r,"review-test","review-recovery",reason="SCHEDULE")
        self.assertEqual(self.current(r)["status"],"RECOVERY_PENDING")
        self.assertEqual(self.payinfo(r)["state"],"AUTHORIZED")
        self.assertEqual(self.current(second)["status"],"ASSIGNED")
        self.assertNotIn(r["id"],[n.get("ride_id") for n in self.get("driver-test","/notifications")])
        self.assertIn("BACKUP_SEARCH",self.notice_kinds("rider-test"))

    def test_early_arrival_does_not_move_pickup(self):
        r=self.inbound();self.link(r)
        self.observe(r,"LANDED",self.now-timedelta(minutes=10))
        f=self.current(r)["flight_advisory"]
        self.assertFalse(f["review_required"])
        self.assertIsNone(f["proposed_pickup_at"])
        self.assertEqual(self.current(r)["pickup_at"],r["pickup_at"])
        self.bad(409,lambda:self.action(r,"rider-test","flight-decision",decision="APPLY_LATER_PICKUP"))

    def test_departure_delay_never_postpones_pickup_and_early_departure_warns(self):
        r=self.assigned();scheduled=self.now+timedelta(hours=5)
        self.link(r,120,scheduled)
        self.observe(r,"DELAYED",scheduled+timedelta(hours=2))
        self.assertFalse(self.current(r)["flight_advisory"]["review_required"])
        self.assertEqual(self.current(r)["pickup_at"],r["pickup_at"])
        self.now+=timedelta(seconds=1)
        self.observe(r,"SCHEDULED",self.now+timedelta(hours=2))
        f=self.current(r)["flight_advisory"]
        self.assertEqual(f["reason"],"CHECKIN_TIME_RISK")
        self.assertIsNone(f["proposed_pickup_at"])
        self.action(r,"rider-test","flight-decision",decision="KEEP_PICKUP")
        self.assertEqual(self.current(r)["pickup_at"],r["pickup_at"])

    def test_cancellation_diversion_unknown_stay_held_until_passenger_decision(self):
        r=self.inbound();self.link(r)
        self.observe(r,"CANCELLED")
        self.now+=timedelta(seconds=1);self.observe(r,"DIVERTED")
        self.now+=timedelta(seconds=1);self.observe(r,"UNKNOWN")
        self.now+=timedelta(minutes=75)
        self.action(r,"driver-test","driver-stage",stage="EN_ROUTE")
        self.action(r,"driver-test","driver-stage",stage="ARRIVED")
        self.assertTrue(self.current(r)["flight_advisory"]["stale"])
        self.assertTrue(self.current(r)["flight_advisory"]["review_required"])
        self.bad(409,lambda:self.action(r,"rider-test","issue-pin",identity_matched=True))
        self.bad(409,lambda:self.action(r,"driver-test","no-show",contact_attempted=True))
        self.assertEqual(self.payinfo(r)["state"],"AUTHORIZED")
        self.action(r,"rider-test","flight-decision",decision="KEEP_PICKUP")
        self.assertFalse(self.current(r)["flight_advisory"]["review_required"])
        self.action(r,"rider-test","issue-pin",identity_matched=True)

    def test_flight_cancellation_routes_fee_to_disruption_review_no_charge(self):
        r=self.inbound();self.link(r);self.observe(r,"CANCELLED")
        self.action(r,"rider-test","cancel")
        self.assertEqual(self.current(r)["cancellation_fee_status"],"FLIGHT_DISRUPTION_REVIEW_REQUIRED")
        self.assertEqual(self.payinfo(r)["state"],"VOIDED")
        self.assertEqual(self.get("rider-test","/notifications"),[])

    def test_flight_observations_validate_identity_permission_and_time(self):
        r=self.inbound();p=self.link(r);self.register("other-rider","passenger")
        target=self.now+timedelta(hours=2)
        good=self.flight_body(r,"DELAYED",target)
        path=f"/requests/{r['id']}/flight-observation"
        for who in ("rider-test","driver-test","other-rider"):
            self.bad(404,lambda:self.post(who,path,good))
        for wrong in ({"airport":"HOU"},{"flight_ref":"TEST-9999"},{"generation":p["generation"]+1},
                      {"scheduled_at":(self.now-timedelta(days=2)).isoformat()},
                      {"observed_at":(self.now-timedelta(minutes=31)).isoformat()},
                      {"observed_at":(self.now+timedelta(seconds=1)).isoformat()}):
            self.bad(409,lambda:self.post("review-test",path,{**good,**wrong}))
        self.bad(400,lambda:self.post("review-test",path,{**good,"status":"DEPARTED"}))
        self.bad(400,lambda:self.post("review-test",path,{**good,"status":"CANCELLED"}))
        self.bad(400,lambda:self.post("review-test",path,{**good,"status":"LANDED"}))
        self.bad(409,lambda:self.action(r,"review-test","flight",observed_at=self.now.isoformat(),ready_at=target.isoformat()))
        prior=self.post("review-test",path,good)
        self.market=self.reopen()
        self.assertEqual(self.post("review-test",path,good),prior)
        self.bad(409,lambda:self.post("review-test",path,{**good,"status":"SCHEDULED"}))
        self.bad(409,lambda:self.observe(r,"DELAYED",target))
        self.assertEqual(self.get("other-rider","/flight-plans"),[])
        self.bad(404,lambda:self.get("driver-test","/flight-plans"))
        self.assertNotIn("flight_ref",str(self.get("driver-test","/assignments")))

    def test_stale_recommendation_cannot_apply_and_relink_does_not_bypass_hold(self):
        r=self.inbound();p=self.link(r)
        self.observe(r,"DELAYED",self.now+timedelta(hours=3));self.now+=timedelta(minutes=31)
        self.assertIsNone(self.current(r)["flight_advisory"]["proposed_pickup_at"])
        self.bad(409,lambda:self.action(r,"rider-test","flight-decision",decision="APPLY_LATER_PICKUP"))
        newer=self.link(r)
        self.assertGreater(newer["generation"],p["generation"])
        self.assertTrue(self.current(r)["flight_advisory"]["review_required"])
        self.action(r,"rider-test","flight-decision",decision="UNLINK")
        self.assertNotIn("flight_advisory",self.current(r))
        p2=self.link(r);self.assertGreater(p2["generation"],newer["generation"])
        self.assertEqual(self.get("rider-test","/flight-plans")[0]["observation"],None)

    def test_notifications_privacy_reminders_persistence_and_read_state(self):
        self.approve();r=self.request(minutes=120)
        invitation=self.get("driver-test","/notifications")[0]
        self.assertEqual(invitation["kind"],"RIDE_INVITATION")
        self.assertNotIn("ride_id",invitation)
        self.bad(404,lambda:self.post("rider-test",f"/notifications/{invitation['id']}/read",{}))
        self.checkout(r,self.bid())
        self.assertNotIn("RIDE_INVITATION",self.notice_kinds("driver-test"))
        self.register("other-rider","passenger")
        self.assertEqual(self.get("other-rider","/notifications"),[])
        before=self.get("rider-test","/notifications")
        self.assertEqual({n["kind"] for n in before},{"BOOKING_CONFIRMED","PICKUP_WITHIN_DAY"})
        n=next(x for x in before if x["kind"]=="BOOKING_CONFIRMED")
        read=self.post("rider-test",f"/notifications/{n['id']}/read",{})
        self.market=self.reopen();self.market.tick()
        self.assertEqual(self.post("rider-test",f"/notifications/{n['id']}/read",{}),read)
        self.bad(404,lambda:self.post("driver-test",f"/notifications/{n['id']}/read",{}))
        self.now+=timedelta(hours=1);self.market.tick();self.market.tick()
        after=self.get("rider-test","/notifications")
        self.assertEqual({n["kind"] for n in after},{"BOOKING_CONFIRMED","PICKUP_WITHIN_HOUR"})
        self.assertEqual(len(after),2)
        self.assertEqual(next(x for x in after if x["kind"]=="BOOKING_CONFIRMED"),read)
        self.action(r,"rider-test","cancel")
        self.assertEqual(self.get("rider-test","/notifications"),[])
        self.assertEqual(self.get("driver-test","/notifications"),[])

    def test_v4_upgrade_retains_support_and_adds_flight_inbox(self):
        r=self.assigned();c=self.support(r)
        with sqlite3.connect(self.path) as db:
            db.execute("DELETE FROM entities WHERE bucket='_inbox'")
            db.execute("PRAGMA user_version=4")
        self.market=self.reopen()
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0],SCHEMA_VERSION)
        self.assertEqual(self.get("rider-test","/support-cases"),[c])
        self.assertIn("BOOKING_CONFIRMED",self.notice_kinds("rider-test"))

    def test_flight_hold_rejects_existing_pin_until_explicit_confirmation(self):
        r=self.inbound();self.link(r)
        self.now+=timedelta(hours=1)
        self.action(r,"driver-test","driver-stage",stage="EN_ROUTE")
        self.action(r,"driver-test","driver-stage",stage="ARRIVED")
        pin=self.action(r,"rider-test","issue-pin",identity_matched=True)["pin"]
        self.observe(r,"DIVERTED")
        self.bad(409,lambda:self.action(r,"driver-test","start",pin=pin))
        self.action(r,"rider-test","flight-decision",decision="KEEP_PICKUP")
        self.action(r,"driver-test","start",pin=pin)
        self.action(r,"driver-test","complete")
        self.assertEqual(self.get("rider-test","/flight-plans"),[])
        self.assertEqual(self.get("rider-test","/notifications"),[])
        self.bad(409,lambda:self.action(r,"rider-test","flight-plan",flight_ref="TEST-1",scheduled_at=self.now.isoformat(),buffer_minutes=45))

    def outbound_watch(self,zone="Katy",fare=5500):
        self.approve()
        self.register("other-rider","passenger")
        a=self.post("rider-test","/requests",{"request_id":self.token(),"airport":"IAH","zone":zone,
            "direction":"TO_AIRPORT","pickup_at":(self.now+timedelta(hours=1)).isoformat(),"vehicle":"SEDAN","seats":2,"bags":2},201)
        self.checkout(a,self.bid())
        plan={"anchor_id":a["id"],"destination":zone,"deadline":(self.now+timedelta(hours=9)).isoformat(),
              "max_wait_min":180,"vehicle_cost_cents_per_mile":45,"time_value_cents_per_hour":1000,
              "min_incremental_value_cents":1,"hypothetical_driver_fare_cents":fare,"at_airport_if_completed":False}
        watch=self.post("driver-test","/return-watch",{"request_id":self.token(),"expected_version":0,"enabled":True,"plan":plan})
        return a,watch

    def return_request(self,zone="Katy",minutes=185):
        return self.post("other-rider","/requests",{"request_id":self.token(),"airport":"IAH","zone":zone,
            "direction":"FROM_AIRPORT","pickup_at":(self.now+timedelta(minutes=minutes)).isoformat(),"vehicle":"SEDAN","seats":2,"bags":2},201)

    def return_offer(self,watch=None):
        watch=watch or self.get("driver-test","/return-watch")
        self.assertEqual(len(watch["matches"]),1,watch)
        iid=watch["matches"][0]["invitation_id"]
        body={"request_id":self.token(),"expected_version":watch["version"]}
        return self.post("driver-test",f"/invitations/{iid}/return-offer",body,201)

    def accept_return(self,r,o):
        return self.post("other-rider",f"/requests/{r['id']}/checkout",{"request_id":self.token(),"offer_id":o["offer_id"],"scenario":"APPROVE_TEST"})

    def test_return_watch_notifies_after_new_request_and_creates_no_automatic_bid(self):
        a,w=self.outbound_watch()
        self.assertEqual(w["matches"],[])
        b=self.return_request()
        w=self.get("driver-test","/return-watch")
        self.assertEqual(len(w["matches"]),1,w)
        match=w["matches"][0]
        self.assertEqual(match["kind"],"FULL_RETURN")
        self.assertGreater(match["incremental_value_cents"],0)
        self.assertNotIn(b["id"],str(w))
        self.assertEqual(self.get("other-rider",f"/requests/{b['id']}/offers"),[])
        notices=[n for n in self.get("driver-test","/notifications") if n["kind"]=="RETURN_MATCH_AVAILABLE"]
        self.assertEqual(len(notices),1)
        self.assertNotIn("ride_id",notices[0])
        self.market=self.reopen()
        self.assertEqual(self.get("driver-test","/return-watch"),w)
        o=self.return_offer(w)
        self.assertEqual(o["offer_kind"],"DRIVER_CHOSEN_RETURN")
        self.assertEqual(o["pricing"]["driver_payout_cents"],5500)
        offers=self.get("other-rider",f"/requests/{b['id']}/offers")
        self.assertEqual(len(offers),1)
        self.assertEqual({k:offers[0][k] for k in o},o)
        self.assertNotIn("anchor_id",str(o));self.assertNotIn("incremental_value",str(o))
        self.assertNotIn("RETURN_MATCH_AVAILABLE",self.notice_kinds("driver-test"))
        self.accept_return(b,o)
        self.assertEqual(self.get("other-rider",f"/requests/{b['id']}/payment")["state"],"AUTHORIZED")
        self.assertEqual(self.payinfo(a)["state"],"AUTHORIZED")
        self.assertEqual(self.current(a)["status"],"ASSIGNED")

    def test_return_watch_partial_galveston_and_affordability(self):
        a,w=self.outbound_watch("Galveston",6000)
        b=self.return_request("League City",minutes=245)
        w=self.get("driver-test","/return-watch")
        self.assertEqual(len(w["matches"]),1,w)
        m=w["matches"][0]
        self.assertEqual(m["kind"],"PARTIAL_RETURN")
        self.assertEqual(m["empty_miles_converted10"],490)
        self.assertEqual(m["additional_physical_miles10"],0)
        self.assertGreater(m["incremental_value_cents"],0)
        o=self.return_offer(w)
        self.assertEqual(o["pricing"]["driver_fare_cents"],6000)

    def test_return_offer_stop_preserves_confirmed_ride_and_retires_open_quote(self):
        a,w=self.outbound_watch()
        b=self.return_request();o=self.return_offer()
        self.post("driver-test","/return-watch",{"request_id":self.token(),"expected_version":w["version"],"enabled":False,"plan":None})
        self.assertEqual(self.get("other-rider",f"/requests/{b['id']}/offers"),[])
        self.bad(409,lambda:self.accept_return(b,o))
        self.assertEqual(self.current(a)["status"],"ASSIGNED")
        self.assertEqual(self.payinfo(a)["state"],"AUTHORIZED")
        self.assertEqual(self.get("driver-test","/return-watch")["status"],"STOPPED")

    def test_return_watch_cannot_revoke_accepted_return(self):
        a,w=self.outbound_watch();b=self.return_request();o=self.return_offer()
        self.accept_return(b,o)
        self.post("driver-test","/return-watch",{"request_id":self.token(),"expected_version":w["version"],"enabled":False,"plan":None})
        self.assertEqual(self.get("other-rider","/requests")[0]["status"],"ASSIGNED")
        self.assertEqual(self.get("other-rider",f"/requests/{b['id']}/payment")["state"],"AUTHORIZED")
        self.assertEqual(self.current(a)["status"],"ASSIGNED")
        self.assertEqual(self.get("review-test","/return-impact")["confirmed_or_completed_return_rides"],1)

    def test_return_watch_flight_disruption_closes_quote_without_touching_anchor(self):
        a,w=self.outbound_watch();b=self.return_request();o=self.return_offer()
        self.link(a,120,self.now+timedelta(hours=5))
        self.observe(a,"CANCELLED")
        self.assertEqual(self.get("driver-test","/return-watch")["status"],"SUSPENDED")
        self.assertEqual(self.get("other-rider",f"/requests/{b['id']}/offers"),[])
        self.bad(409,lambda:self.accept_return(b,o))
        self.assertEqual(self.current(a)["status"],"ASSIGNED")
        self.assertEqual(self.payinfo(a)["state"],"AUTHORIZED")

    def test_return_watch_role_version_idempotency_and_invitation_expiry(self):
        a,w=self.outbound_watch()
        self.bad(404,lambda:self.get("rider-test","/return-watch"))
        self.bad(404,lambda:self.get("driver-test","/return-impact"))
        self.register("other-driver","driver");self.approve("other-driver")
        self.assertEqual(self.get("other-driver","/return-watch")["matches"],[])
        self.bad(409,lambda:self.post("driver-test","/return-watch",{"request_id":self.token(),"expected_version":0,"enabled":False,"plan":None}))
        b=self.return_request();w=self.get("driver-test","/return-watch");iid=w["matches"][0]["invitation_id"]
        payload={"request_id":self.token(),"expected_version":w["version"]}
        self.bad(409,lambda:self.post("other-driver",f"/invitations/{iid}/return-offer",payload,201))
        o=self.post("driver-test",f"/invitations/{iid}/return-offer",payload,201)
        self.market=self.reopen()
        self.assertEqual(self.post("driver-test",f"/invitations/{iid}/return-offer",payload,201),o)
        self.now+=timedelta(minutes=11);self.market.tick()
        self.bad(409,lambda:self.accept_return(b,o))
        self.assertEqual(self.get("review-test","/return-impact")["completed_paired_cycles"],0)

    def test_return_watch_does_not_offer_unprofitable_or_unaligned_demand(self):
        a,w=self.outbound_watch(fare=500)
        b=self.return_request()
        self.assertEqual(self.get("driver-test","/return-watch")["matches"],[])
        self.assertNotIn("RETURN_MATCH_AVAILABLE",self.notice_kinds("driver-test"))
        self.assertEqual(self.get("other-rider",f"/requests/{b['id']}/offers"),[])
        other=self.return_request("Galveston",minutes=360)
        self.assertEqual(self.get("driver-test","/return-watch")["matches"],[])

    def test_return_impact_counts_only_both_completed_same_driver(self):
        a,w=self.outbound_watch();b=self.return_request();o=self.return_offer();self.accept_return(b,o)
        self.assertEqual(self.get("review-test","/return-impact")["completed_paired_cycles"],0)
        self.complete(a)
        self.assertEqual(self.get("review-test","/return-impact")["completed_paired_cycles"],0)
        self.now=datetime.fromisoformat(b["pickup_at"])
        route=f"/requests/{b['id']}/"
        def act(who,kind,**extra):
            version=self.get("other-rider","/requests")[0]["version"]
            return self.post(who,route+kind,{"request_id":self.token(),"expected_version":version,**extra})
        act("driver-test","driver-stage",stage="EN_ROUTE");act("driver-test","driver-stage",stage="ARRIVED")
        pin=act("other-rider","issue-pin",identity_matched=True)["pin"]
        act("driver-test","start",pin=pin)
        act("driver-test","complete")
        result=self.get("review-test","/return-impact")
        self.assertEqual(result["completed_paired_cycles"],1)
        self.assertEqual(result["modeled_empty_miles_converted10"],450)
        self.assertEqual(result["modeled_additional_physical_miles10"],0)
        self.assertGreater(result["modeled_incremental_net_cents"],0)
        self.market=self.reopen()
        self.assertEqual(self.get("review-test","/return-impact"),result)

    def test_return_watch_presence_required_after_completion(self):
        a,w=self.outbound_watch()
        self.bad(409,lambda:self.post("driver-test","/return-watch",{"request_id":self.token(),"expected_version":w["version"],"enabled":True,"plan":{**w["plan"],"at_airport_if_completed":True}}))
        self.complete(a)
        self.assertEqual(self.get("driver-test","/return-watch")["status"],"SUSPENDED")
        renewed={**w["plan"],"at_airport_if_completed":True}
        after=self.post("driver-test","/return-watch",{"request_id":self.token(),"expected_version":w["version"],"enabled":True,"plan":renewed})
        self.assertEqual(after["status"],"WATCHING")

    def test_return_watch_stop_vs_checkout_atomic(self):
        a,w=self.outbound_watch();b=self.return_request();o=self.return_offer()
        stop={"request_id":self.token(),"expected_version":w["version"],"enabled":False,"plan":None}
        accept={"request_id":self.token(),"offer_id":o["offer_id"],"scenario":"APPROVE_TEST"}
        markets=[self.reopen(),self.reopen()]
        def run(i):
            try:
                return self.result("driver-test" if i==0 else "other-rider","POST","/return-watch" if i==0 else f"/requests/{b['id']}/checkout",stop if i==0 else accept,markets[i])[0]
            except Problem as err:return err.status
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            states=list(pool.map(run,range(2)))
        self.assertEqual(states[0],200)
        self.assertIn(states[1],(200,409))
        self.assertEqual(self.current(a)["status"],"ASSIGNED")
        r=self.get("other-rider","/requests")[0]
        self.assertEqual(r["status"],"ASSIGNED" if states[1]==200 else "REQUESTED")
        self.assertEqual(self.get("driver-test","/return-watch")["status"],"STOPPED")

    def test_return_watch_schema_upgrade_v5(self):
        a,w=self.outbound_watch()
        with sqlite3.connect(self.path) as db:
            db.execute("DELETE FROM entities WHERE bucket='_return_watches'")
            db.execute("PRAGMA user_version=5")
        self.market=self.reopen()
        self.assertEqual(self.get("driver-test","/return-watch")["version"],0)
        self.assertEqual(self.current(a)["status"],"ASSIGNED")
        with sqlite3.connect(self.path) as db:self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0],SCHEMA_VERSION)


    def test_authenticated_registration_and_isolation(self):
        self.bad(401,lambda:self.get(None,"/requests"))
        self.bad(403,lambda:self.market.dispatch("GET","/requests",("rider-a","passenger"),{}))
        self.bad(400,lambda:self.post(None,"/auth/register",{"username":"fake-admin","password":SECRET,"role":"reviewer"},201))
        self.bad(404,lambda:self.get("driver-test","/requests"))
        self.assertEqual(self.get("driver-test","/invitations"),[])
        self.bad(403,lambda:self.post("driver-test","/availability",{"available":True,"until":(self.now+timedelta(hours=2)).isoformat(),"request_id":self.token(),"expected_version":0}))
        self.market=self.reopen()
        self.assertEqual(self.get("rider-test","/auth/me")["username"],"rider-test")
        self.bad(409,lambda:self.register("rider-test","driver"))

    def test_password_and_tokens_not_persisted_plaintext(self):
        with sqlite3.connect(self.path) as db:
            contents=[x for (x,) in db.execute("SELECT payload FROM entities UNION ALL SELECT payload FROM audit")]
        for value in [SECRET,*self.tokens.values()]:self.assertFalse(any(value in x for x in contents))
        self.post("rider-test","/auth/logout",{})
        self.bad(401,lambda:self.get("rider-test","/requests"))
        self.login("rider-test")
        self.now+=timedelta(hours=9)
        self.bad(401,lambda:self.get("rider-test","/requests"))

    def test_login_limits_persist_after_failure(self):
        for _ in range(5):
            self.post(None,"/auth/login",{"username":"rider-test","password":"incorrect-test-password"},401)
        self.market=self.reopen()
        self.post(None,"/auth/login",{"username":"rider-test","password":SECRET},429)
        self.now+=timedelta(minutes=16)
        self.login("rider-test")

    def test_driver_synthetic_review_requires_role_and_valid_fixture(self):
        row=self.post("driver-test","/onboarding",{"request_id":self.token(),"fixture":"EXPIRED_TEST_DOCUMENTS"},201)
        path=f"/onboarding/{row['driver_id']}/decision"
        b={"request_id":self.token(),"expected_version":row["version"],"decision":"APPROVE","reason":"SYNTHETIC_DOCUMENT_CHECKED"}
        self.bad(404,lambda:self.post("driver-test",path,b))
        self.bad(409,lambda:self.post("review-test",path,b))
        self.post("review-test",path,{**b,"decision":"REJECT","reason":"EXPIRED_OR_INVALID"})
        self.approve()
        self.assertEqual(self.get("driver-test","/onboarding")["status"],"APPROVED")

    def test_declined_checkout_and_successful_capture_payout_restart(self):
        self.approve();r=self.request();o=self.bid()
        self.bad(409,lambda:self.post("rider-test",f"/requests/{r['id']}/accept",{"offer_id":o["offer_id"]}))
        self.checkout(r,o,"DECLINE_TEST",402)
        self.assertEqual(self.current(r)["status"],"REQUESTED")
        self.bad(404,lambda:self.payinfo(r))
        self.checkout(r,o)
        self.assertEqual(self.payinfo(r)["state"],"AUTHORIZED")
        self.market=self.reopen()
        self.complete(r)
        p=self.payinfo(r);self.assertEqual(p["state"],"CAPTURED")
        self.assertEqual(p["receipt"]["paid_cents"],p["amount_cents"])
        w=self.get("driver-test","/wallet");self.assertEqual(w["available_cents"],7500)
        body={"request_id":self.token(),"decision":"PAY_TEST"};path=f"/finance/{r['id']}/payout"
        self.bad(404,lambda:self.post("driver-test",path,body))
        first=self.post("review-test",path,body)
        self.market=self.reopen();self.assertEqual(self.post("review-test",path,body),first)
        self.assertEqual(self.get("driver-test","/wallet")["simulated_paid_cents"],7500)
        self.bad(409,lambda:self.post("review-test",path,{**body,"request_id":self.token()}))
        journal=self.get("review-test","/finance-journal")
        self.assertEqual([j["kind"] for j in journal],["CAPTURE","PAYOUT"])
        self.assert_balanced(journal)

    def assert_balanced(self,entries):
        for j in entries:
            self.assertGreater(len(j["lines"]),1)
            self.assertEqual(sum(x["debit_cents"] for x in j["lines"]),sum(x["credit_cents"] for x in j["lines"]))

    def test_competing_checkout_selects_one_and_no_double_authorization(self):
        self.approve();self.register("driver-other","driver");self.approve("driver-other")
        r=self.request();o1=self.bid();o2=self.bid("driver-other")
        body=[{"request_id":self.token(),"offer_id":o["offer_id"],"scenario":"APPROVE_TEST"} for o in (o1,o2)]
        markets=[self.reopen(),self.reopen()]
        def attempt(i):
            try:return self.result("rider-test","POST",f"/requests/{r['id']}/checkout",body[i],markets[i])[0]
            except Problem as err:return err.status
        with concurrent.futures.ThreadPoolExecutor(2) as pool:self.assertEqual(sorted(pool.map(attempt,range(2))),[200,409])
        self.assertEqual(len(self.get("review-test","/finance-desk")),1)
        self.assertEqual(sum(len(self.get(d,"/assignments")) for d in ("driver-test","driver-other")),1)

    def test_authorization_voided_on_cancellation_no_fee(self):
        r=self.assigned()
        self.action(r,"rider-test","cancel")
        p=self.payinfo(r);self.assertEqual(p["state"],"VOIDED")
        self.assertEqual(self.get("review-test","/finance-journal"),[])
        self.assertEqual(self.current(r)["cancellation_fee_status"],"POLICY_REVIEW_REQUIRED")

    def test_refund_reverses_capture_and_blocks_payout(self):
        r=self.assigned();self.complete(r)
        self.post("rider-test",f"/requests/{r['id']}/refund-request",{"request_id":self.token(),"reason":"SERVICE_ISSUE"},201)
        self.bad(409,lambda:self.post("review-test",f"/finance/{r['id']}/payout",{"request_id":self.token(),"decision":"PAY_TEST"}))
        original=self.payinfo(r)["receipt"]
        path=f"/finance/{r['id']}/refund";b={"request_id":self.token(),"decision":"REFUND_TEST"}
        first=self.post("review-test",path,b);self.assertEqual(self.post("review-test",path,b),first)
        self.assertEqual(self.payinfo(r)["receipt"],original)
        self.assertEqual(self.payinfo(r)["state"],"REFUNDED")
        self.assertEqual(self.get("driver-test","/wallet")["available_cents"],0)
        journal=self.get("review-test","/finance-journal");self.assertEqual([j["kind"] for j in journal],["CAPTURE","REFUND"])
        self.assert_balanced(journal)
        net={}
        for j in journal:
            for x in j["lines"]:net[x["account"]]=net.get(x["account"],0)+x["debit_cents"]-x["credit_cents"]
        self.assertTrue(all(not n for n in net.values()))

    def test_post_payout_refund_requires_reconciliation(self):
        r=self.assigned();self.complete(r)
        self.post("review-test",f"/finance/{r['id']}/payout",{"request_id":self.token(),"decision":"PAY_TEST"})
        self.post("rider-test",f"/requests/{r['id']}/refund-request",{"request_id":self.token(),"reason":"FARE_DISPUTE"},201)
        self.bad(409,lambda:self.post("review-test",f"/finance/{r['id']}/refund",{"request_id":self.token(),"decision":"REFUND_TEST"}))
        self.assertEqual(self.payinfo(r)["state"],"CAPTURED")
        self.assertEqual(self.get("driver-test","/wallet")["simulated_paid_cents"],7500)

    def test_replacement_pays_only_actual_completing_driver(self):
        self.approve();self.register("driver-other","driver");self.approve("driver-other")
        r=self.request();o=self.bid();self.checkout(r,o)
        self.action(r,"driver-test","release",reason="VEHICLE_ISSUE")
        i=self.get("driver-other","/invitations")[0]
        self.post("driver-other",f"/invitations/{i['invitation_id']}/replacement",
                  {"request_id":self.token(),"expected_version":i["expected_version"],"driver_fare_cents":7500})
        self.assertEqual(self.payinfo(r)["state"],"AUTHORIZED")
        self.complete(r,"driver-other")
        self.assertEqual(self.get("driver-test","/wallet")["rides"],[])
        self.assertEqual(self.get("driver-other","/wallet")["available_cents"],7500)

    def test_finance_scope_and_db_mode_separation(self):
        r=self.assigned();self.register("rider-other","passenger")
        self.bad(404,lambda:self.get("rider-other",f"/requests/{r['id']}/payment"))
        self.bad(404,lambda:self.get("rider-test","/finance-journal"))
        with self.assertRaises(RuntimeError):SQLiteMarket(self.path,lambda:self.now,mode="demo")
        demo=Path(self.tmp.name)/"demo.sqlite3";SQLiteMarket(demo,lambda:self.now)
        with self.assertRaises(RuntimeError):SQLiteMarket(demo,lambda:self.now,mode="pilot")

    def test_capture_failure_rolls_back_trip_completion(self):
        r=self.assigned();self.now+=timedelta(hours=1)
        self.action(r,"driver-test","driver-stage",stage="EN_ROUTE")
        self.action(r,"driver-test","driver-stage",stage="ARRIVED")
        pin=self.action(r,"rider-test","issue-pin",identity_matched=True)["pin"]
        self.action(r,"driver-test","start",pin=pin)
        with patch("backend.pilot_finance.capture",side_effect=RuntimeError("simulated transactional fault")):
            with self.assertRaises(RuntimeError):self.action(r,"driver-test","complete")
        self.market=self.reopen()
        self.assertEqual(self.current(r)["status"],"IN_PROGRESS")
        self.assertEqual(self.payinfo(r)["state"],"AUTHORIZED")
        self.action(r,"driver-test","complete")
        self.assertEqual(len(self.get("review-test","/finance-journal")),1)

    def test_underway_map_budget_preserves_safety_and_payment(self):
        r=self.assigned(); path=f"/requests/{r['id']}/location"
        line=[[29.78,-95.82],[29.99,-95.34]]
        with patch("backend.road_routing.shape",return_value=line) as shape:
            self.assertEqual(self.current(r)["route_shape"],line)
            self.assertGreater(shape.call_count,0)
            self.now+=timedelta(hours=1)
            self.action(r,"driver-test","driver-stage",stage="EN_ROUTE")
            self.action(r,"driver-test","driver-stage",stage="ARRIVED")
            pin=self.action(r,"rider-test","issue-pin",identity_matched=True)["pin"]
            self.action(r,"driver-test","start",pin=pin)
            shape.reset_mock()
            underway=self.current(r)
            self.assertEqual(underway["status"],"IN_PROGRESS")
            self.assertNotIn("route_shape",underway)
            self.assertNotIn("pickup_eta_min",underway)
            self.assertGreater(underway["dropoff_eta_min"],0)
            shape.assert_not_called()
            self.assertEqual(self.get("rider-test",path)["peer_status"],"NOT_SHARED")
            point={"lat":29.78,"lon":-95.82,"accuracy_m":10,
                   "observed_at":self.now.isoformat(),"source":"SIMULATOR"}
            self.bad(409,lambda:self.post("driver-test",path,point))
            self.post("driver-test",path+"-consent",{"share":True})
            self.post("driver-test",path,point)
            self.now+=timedelta(seconds=12)
            self.assertIsNotNone(self.get("rider-test",path)["peer_location"])
            self.post("driver-test",path,{**point,"observed_at":self.now.isoformat()})
            self.now+=timedelta(seconds=31)
            self.assertIsNone(self.get("rider-test",path)["peer_location"])
            self.post("driver-test",path+"-consent",{"share":False})
            self.assertEqual(self.get("rider-test",path)["peer_status"],"NOT_SHARED")
            self.now+=timedelta(minutes=10)
            self.action(r,"driver-test","complete")
            self.assertEqual(self.current(r)["status"],"COMPLETED")
            self.assertEqual(self.payinfo(r)["state"],"CAPTURED")
            shape.assert_not_called()

    def test_location_requires_consent_and_only_current_participants(self):
        r=self.assigned();path=f"/requests/{r['id']}/location"
        point={"lat":29.12345678,"lon":-95.98765432,"accuracy_m":5,"observed_at":self.now.isoformat(),"source":"SIMULATOR"}
        self.assertEqual(self.get("rider-test",path)["peer_status"],"NOT_SHARED")
        self.bad(409,lambda:self.post("driver-test",path,point))
        self.post("driver-test",path+"-consent",{"share":True})
        self.bad(403,lambda:self.post("driver-test",path,{**point,"source":"DEVICE_TEST"}))
        self.bad(400,lambda:self.post("driver-test",path,{**point,"lat":10**1000}))
        self.post("driver-test",path,point)
        self.assertEqual(self.get("rider-test",path)["peer_location"]["lat"],point["lat"])
        self.bad(404,lambda:self.get("review-test",path))
        self.register("rider-other","passenger");self.bad(404,lambda:self.get("rider-other",path))
        self.bad(409,lambda:self.post("driver-test",path,point))
        self.bad(429,lambda:self.post("driver-test",path,{**point,"observed_at":(self.now+timedelta(milliseconds=50)).isoformat()}))
        with sqlite3.connect(self.path) as db:
            for (s,) in db.execute("SELECT payload FROM entities UNION ALL SELECT payload FROM audit"):
                self.assertNotIn(str(point["lat"]),s);self.assertNotIn(str(point["lon"]),s)
        self.now+=timedelta(seconds=31);self.market.tick()
        self.assertEqual(self.get("rider-test",path)["peer_status"],"STALE_OR_NOT_YET_SHARED")
        self.bad(409,lambda:self.post("driver-test",path,point))
        self.post("driver-test",path,{**point,"observed_at":self.now.isoformat()})
        self.post("driver-test",path+"-consent",{"share":False})
        self.assertEqual(self.get("rider-test",path)["peer_status"],"NOT_SHARED")
        self.post("driver-test",path+"-consent",{"share":True})
        self.post("driver-test",path,{**point,"observed_at":self.now.isoformat()})
        self.market=self.reopen()
        self.assertEqual(self.get("rider-test",path)["peer_status"],"NOT_SHARED")

    def test_location_release_replay_and_explicit_logout(self):
        self.approve();self.register("driver-other","driver");self.approve("driver-other")
        r=self.request();o=self.bid();self.checkout(r,o)
        path=f"/requests/{r['id']}/location"
        point={"lat":29.1,"lon":-95.1,"accuracy_m":5,"observed_at":self.now.isoformat(),"source":"SIMULATOR"}
        self.post("driver-test",path+"-consent",{"share":True});self.post("driver-test",path,point)
        self.post("rider-test",path+"-consent",{"share":True});self.post("rider-test",path,point)
        release={"request_id":self.token(),"expected_version":self.current(r)["version"],"reason":"VEHICLE_ISSUE"}
        rp=f"/requests/{r['id']}/release";self.post("driver-test",rp,release)
        i=self.get("driver-other","/invitations")[0]
        self.post("driver-other",f"/invitations/{i['invitation_id']}/replacement",{"request_id":self.token(),"expected_version":i["expected_version"],"driver_fare_cents":7500})
        self.bad(404,lambda:self.get("driver-test",path))
        self.assertEqual(self.get("driver-other",path)["peer_status"],"NOT_SHARED")
        self.post("driver-other",path+"-consent",{"share":True});self.post("driver-other",path,point)
        self.post("driver-test",rp,release)
        self.assertEqual(self.get("rider-test",path)["peer_status"],"FRESH")
        self.post("driver-other","/auth/logout",{})
        self.assertEqual(self.get("rider-test",path)["peer_status"],"NOT_SHARED")
        self.action(r,"rider-test","cancel")
        self.bad(409,lambda:self.get("rider-test",path))

    def test_device_source_only_when_explicitly_enabled(self):
        r=self.assigned();self.market=SQLiteMarket(self.path,lambda:self.now,mode="pilot",allow_device_gps=True)
        path=f"/requests/{r['id']}/location"
        self.assertTrue(self.post("driver-test",path+"-consent",{"share":True})["device_enabled"])
        self.post("driver-test",path,{"lat":29.1,"lon":-95.1,"accuracy_m":5,"observed_at":self.now.isoformat(),"source":"DEVICE_TEST"})
        self.assertEqual(self.get("rider-test",path)["peer_location"]["source"],"DEVICE_TEST")

    def test_route_plan_reauthenticates_after_matrix_fetch_and_no_rider_access(self):
        from backend.return_routing import modeled
        anchor=self.assigned()
        body=dict(anchor_id=anchor["id"],destination="Katy",deadline=(self.now+timedelta(hours=5)).isoformat(),
                  max_wait_min=120,vehicle_cost_cents_per_mile=45,time_value_cents_per_hour=2000,
                  min_incremental_value_cents=0,hypothetical_driver_fare_cents=7500,at_airport_if_completed=False)
        calls=[]
        class Cache:
            def get(inner):
                calls.append(1);return modeled(True)
        self.bad(404,lambda:self.market.pilot_route_plan(self.tokens["rider-test"],body,Cache()))
        self.assertEqual(calls,[])
        status,plan=self.market.pilot_route_plan(self.tokens["driver-test"],body,Cache())
        self.assertEqual(status,200)
        self.assertEqual(plan["routing_source"],"MODELED_CORRIDOR_FALLBACK")
        outer=self
        class Revoked:
            def get(inner):
                outer.post("driver-test","/auth/logout",{})
                return modeled()
        self.bad(401,lambda:self.market.pilot_route_plan(self.tokens["driver-test"],body,Revoked()))

    def test_matrix_fetch_cannot_use_stale_booking_snapshot(self):
        from backend.return_routing import modeled
        anchor=self.assigned()
        body=dict(anchor_id=anchor["id"],destination="Katy",deadline=(self.now+timedelta(hours=5)).isoformat(),
                  max_wait_min=120,vehicle_cost_cents_per_mile=45,time_value_cents_per_hour=2000,
                  min_incremental_value_cents=0,hypothetical_driver_fare_cents=7500,at_airport_if_completed=False)
        outer=self
        class Cancels:
            def get(inner):
                outer.action(anchor,"rider-test","cancel")
                return modeled()
        self.bad(404,lambda:self.market.pilot_route_plan(self.tokens["driver-test"],body,Cancels()))
        self.assertEqual(self.current(anchor)["status"],"CANCELLED")

    def experience_request(self, minutes=360, **changes):
        exp=dict(stops=[],child_seats=0,wheelchair_accessible=False,preferred_driver_id=None,preferred_policy="ANY")
        exp.update(changes.pop("experience",{}))
        return {**dict(request_id=self.token(),airport="IAH",zone="Katy",direction="TO_AIRPORT",
                     pickup_at=(self.now+timedelta(minutes=minutes)).isoformat(),vehicle="SEDAN",seats=2,bags=2,experience=exp),**changes}

    def saved_setup(self):
        first=self.assigned();self.complete(first)
        driver=self.actors["driver-test"]
        self.post("rider-test","/favorites",dict(request_id=self.token(),ride_id=first["id"],save=True))
        self.post("driver-test","/preference-consent",dict(request_id=self.token(),enabled=True))
        self.register("driver-other","driver");self.approve("driver-other")
        return first,driver

    def test_preferred_first_after_expiration_and_opt_out(self):
        first,driver=self.saved_setup()
        b=self.experience_request(experience=dict(preferred_driver_id=driver,preferred_policy="PREFERRED_FIRST"))
        r=self.post("rider-test","/requests",b,201)
        self.assertNotIn("preferred_driver_id",r)
        self.assertEqual(len(self.get("driver-test","/invitations")),1)
        self.assertEqual(self.get("driver-other","/invitations"),[])
        offer=self.bid()
        self.assertTrue(self.get("rider-test",f"/requests/{r['id']}/offers")[0]["saved_driver"])
        self.post("driver-test","/preference-consent",dict(request_id=self.token(),enabled=False))
        self.assertEqual(self.get("rider-test",f"/requests/{r['id']}/offers"),[])
        self.bad(409,lambda:self.checkout(r,offer))
        self.now+=timedelta(minutes=11)
        self.market.tick()
        self.assertEqual(len(self.get("driver-other","/invitations")),1)
        self.assertEqual(self.get("driver-test","/invitations"),[])
        self.market=self.reopen()
        self.assertFalse(self.get("rider-test","/favorites")[0]["accepts_preference"])
        self.assertEqual(self.post("rider-test","/requests",b,201)["id"],r["id"])

    def test_preferred_only_explicit_fallback_and_privacy(self):
        first,driver=self.saved_setup()
        self.register("rider-other","passenger")
        self.bad(404,lambda:self.post("rider-other","/favorites",dict(request_id=self.token(),ride_id=first["id"],save=True)))
        self.assertEqual(self.get("rider-other","/favorites"),[])
        self.bad(404,lambda:self.get("driver-test","/favorites"))
        b=self.experience_request(experience=dict(preferred_driver_id=driver,preferred_policy="PREFERRED_ONLY"))
        self.bad(400,lambda:self.post("rider-other","/requests",b,201))
        r=self.post("rider-test","/requests",b,201)
        self.checkout(r,self.bid())
        self.action(r,"driver-test","release",reason="VEHICLE_ISSUE")
        self.assertEqual(self.get("driver-other","/invitations"),[])
        self.assertEqual(self.current(r)["recovery_status"],"SUPPORT_REQUIRED")
        self.bad(404,lambda:self.action(r,"rider-other","allow-fallback"))
        self.action(r,"rider-test","allow-fallback")
        i=self.get("driver-other","/invitations")[0]
        self.assertNotIn("preferred_driver_id",i)
        self.post("driver-other",f"/invitations/{i['invitation_id']}/replacement",dict(request_id=self.token(),expected_version=i["expected_version"],driver_fare_cents=i["replacement_driver_fare_cents"]))
        self.assertEqual(self.current(r)["driver"],self.actors["driver-other"])
        self.assertEqual(self.current(r)["locked_pricing"]["driver_payout_cents"],7500)
        self.assertEqual(self.payinfo(r)["state"],"AUTHORIZED")

    def test_repeat_completed_and_no_stale_assignment_or_price(self):
        first,driver=self.saved_setup()
        b=dict(request_id=self.token(),pickup_at=(self.now+timedelta(hours=6)).isoformat())
        path=f"/requests/{first['id']}/repeat"
        self.register("rider-other","passenger")
        self.bad(404,lambda:self.post("rider-other",path,b,201))
        r=self.post("rider-test",path,b,201)
        self.assertEqual(r["status"],"REQUESTED");self.assertNotEqual(r["id"],first["id"])
        self.assertNotIn("locked_pricing",r);self.assertNotIn("driver",r)
        self.market=self.reopen();self.assertEqual(self.post("rider-test",path,b,201)["id"],r["id"])
        self.bad(409,lambda:self.post("rider-test",path,{**b,"pickup_at":(self.now+timedelta(hours=7)).isoformat()},201))
        self.bad(409,lambda:self.post("rider-test",f"/requests/{r['id']}/repeat",dict(b,request_id=self.token()),201))

    def test_reviewed_vehicle_equipment_and_stop_allowance(self):
        self.approve()
        self.register("driver-xl","driver")
        o=self.post("driver-xl","/onboarding",dict(request_id=self.token(),fixture="VALID_TEST_DOCUMENTS",vehicle="XL",child_seats=1,wheelchair_accessible=True),201)
        self.post("review-test",f"/onboarding/{o['driver_id']}/decision",dict(request_id=self.token(),expected_version=o["version"],decision="APPROVE",reason="SYNTHETIC_DOCUMENT_CHECKED"))
        a=self.get("driver-xl","/availability")
        self.post("driver-xl","/availability",dict(request_id=self.token(),expected_version=a["version"],available=True,until=(self.now+timedelta(days=1)).isoformat()))
        b=self.experience_request(vehicle="XL",seats=4,bags=3,experience=dict(child_seats=1,wheelchair_accessible=True,stops=[dict(kind="FOOD",minutes=20),dict(kind="GROCERY",minutes=10)]))
        self.bad(400,lambda:self.post("rider-test","/requests",dict(b,bags=4),201))
        self.bad(400,lambda:self.post("rider-test","/requests",dict(b,vehicle="SEDAN"),201))
        r=self.post("rider-test","/requests",b,201)
        self.assertEqual((r["duration_min"],r["distance_miles10"]),(110,550))
        self.assertEqual(self.get("driver-test","/invitations"),[])
        i=self.get("driver-xl","/invitations")[0]
        self.assertEqual(i["stops"],b["experience"]["stops"])
        self.checkout(r,self.bid("driver-xl"))
        # 60-minute modeled direct trip would fit; added 50 minutes makes it conflict.
        next_ride=self.experience_request(minutes=450,vehicle="XL",direction="FROM_AIRPORT")
        self.post("rider-test","/requests",next_ride,201)
        self.assertEqual(self.get("driver-xl","/invitations"),[])
        self.assertEqual(self.current(r)["locked_pricing"]["driver_payout_cents"],7500)

    def test_invalid_extensions_and_preference_no_eligibility_bypass(self):
        self.approve()
        for bad in [dict(child_seats=True),dict(wheelchair_accessible="true"),dict(stops=[dict(kind="FOOD",minutes=31)]),dict(stops=[dict(kind="MEDICINE",minutes=5)]),dict(preferred_driver_id=self.actors["driver-test"],preferred_policy="PREFERRED_ONLY")]:
            b=self.experience_request(experience=bad)
            self.bad(400,lambda:self.post("rider-test","/requests",b,201))
        b=self.experience_request(experience=dict(child_seats=1))
        self.post("rider-test","/requests",b,201)
        self.assertEqual(self.get("driver-test","/invitations"),[])

    def test_stop_distance_and_time_in_return_road_estimate(self):
        from backend.community_return import plan
        from backend.return_routing import modeled
        from backend.community_recovery import TURNAROUND_MIN
        pickup=self.now+timedelta(hours=1)
        a=dict(id="a",airport="IAH",zone="Katy",direction="TO_AIRPORT",vehicle="SEDAN",status="ASSIGNED",pickup_at=pickup.isoformat(),
               duration_min=90,distance_miles10=500,stop_extra_minutes=30,stop_extra_miles10=50,locked_pricing=dict(driver_payout_cents=7500))
        b=dict(id="b",airport="IAH",zone="Katy",direction="FROM_AIRPORT",vehicle="SEDAN",status="ASSIGNED",
               pickup_at=(pickup+timedelta(minutes=90+TURNAROUND_MIN+15)).isoformat(),duration_min=90,distance_miles10=500,
               stop_extra_minutes=30,stop_extra_miles10=50)
        p=plan(anchor=a,now=self.now,destination="Katy",deadline=self.now+timedelta(hours=8),max_wait=120,min_value=0,cost_rate=45,time_rate=2000,itinerary=[a,b],candidates=[dict(ride=b,certainty="CONFIRMED",payout=7500)],matrix=modeled())
        self.assertEqual(p["decision"],"KEEP_CONFIRMED")
        self.assertEqual(p["recommended"]["paid_miles10"],500)
        self.assertGreaterEqual(p["recommended"]["total_return_minutes"],105)

    def renew(self,kind="CLEANLINESS",fixture="VALID_TEST_EVIDENCE",driver="driver-test"):
        old=self.get(driver,"/eligibility")["renewal"]
        return self.post(driver,"/eligibility/renewal",{"request_id":self.token(),
            "expected_version":old["version"] if old else 0,"kind":kind,"fixture":fixture},201)

    def renewal_decision(self,row,decision="APPROVE",driver="driver-test",who="review-test"):
        return self.post(who,f"/eligibility/{self.actors[driver]}/decision",
            {"request_id":self.token(),"expected_version":row["version"],"decision":decision})

    def report_and_acknowledge(self,r,category="IDENTITY_MISMATCH"):
        report=self.post("rider-test",f"/requests/{r['id']}/safety-report",
                         {"request_id":self.token(),"category":category},201)
        return self.post("review-test",f"/safety-cases/{report['id']}/decision",
            {"request_id":self.token(),"expected_version":report["version"],"decision":"ACKNOWLEDGE","reason":"REVIEW_IN_PROGRESS"})

    def restriction(self,case,decision="PLACE",who="review-test"):
        return self.post(who,f"/safety-restrictions/{case['id']}/decision",{"request_id":self.token(),
             "expected_version":case["version"],"decision":decision,
             "reason":"PRECAUTIONARY_REVIEW" if decision=="PLACE" else "REVIEWED_AND_CLEARED"})

    def test_cleanliness_expiry_and_reviewed_renewal_restore_committed_ride(self):
        self.approve()
        a=self.get("driver-test","/availability")
        self.post("driver-test","/availability",{"available":True,"until":(self.now+timedelta(days=3)).isoformat(),
             "expected_version":a["version"],"request_id":self.token()})
        r=self.request(minutes=26*60);self.checkout(r,self.bid())
        original=self.payinfo(r)["amount_cents"]
        self.now+=timedelta(hours=25)
        self.login("driver-test");self.login("review-test");self.login("rider-test")
        self.assertFalse(self.get("driver-test","/availability")["effective"])
        self.assertIn("CLEANLINESS_CHECK_STALE",self.get("driver-test","/eligibility")["reasons"])
        self.assertTrue(self.current(r)["driver_eligibility_review"])
        self.bad(409,lambda:self.action(r,"driver-test","driver-stage",stage="EN_ROUTE"))
        x=self.renew();self.bad(404,lambda:self.renewal_decision(x,who="driver-test"))
        self.assertFalse(self.get("driver-test","/availability")["effective"])
        self.market=self.reopen();self.renewal_decision(x)
        self.assertTrue(self.get("driver-test","/availability")["effective"])
        self.assertFalse(self.current(r)["driver_eligibility_review"])
        self.assertEqual(self.payinfo(r)["amount_cents"],original)
        self.complete(r)

    def test_renewal_expired_invalid_concurrent_and_document_expiry(self):
        self.approve()
        old=self.get("driver-test","/eligibility")
        x=self.renew(fixture="INVALID_TEST_EVIDENCE")
        self.bad(409,lambda:self.renew());self.bad(409,lambda:self.renewal_decision(x))
        self.renewal_decision(x,"REJECT")
        self.assertEqual(self.get("driver-test","/eligibility")["cleanliness_checked_at"],old["cleanliness_checked_at"])
        x=self.renew(kind="FULL");self.now+=timedelta(hours=25)
        self.login("driver-test");self.login("review-test")
        self.bad(409,lambda:self.renewal_decision(x));self.renewal_decision(x,"REJECT")
        self.now+=timedelta(days=101);self.login("driver-test");self.login("review-test")
        self.assertIn("LICENSE_UNTIL",self.get("driver-test","/eligibility")["reasons"])
        x=self.renew()
        self.renewal_decision(x)
        self.assertIn("LICENSE_UNTIL",self.get("driver-test","/eligibility")["reasons"])
        x=self.renew(kind="FULL");self.renewal_decision(x)
        self.assertTrue(self.get("driver-test","/eligibility")["eligible_now"])
        self.bad(409,lambda:self.renewal_decision(x))

    def test_case_hold_appeal_and_replacement_preserve_fare_and_isolation(self):
        r=self.assigned()
        self.register("driver-other","driver");self.approve("driver-other")
        before=self.payinfo(r)
        case=self.report_and_acknowledge(r)
        self.assertTrue(self.get("driver-test","/eligibility")["eligible_now"],"Report alone is not a sanction")
        self.assertEqual(self.get("driver-test","/safety-cases"),[])
        self.bad(404,lambda:self.restriction(case,who="driver-test"))
        hold=self.restriction(case)
        self.assertFalse(self.get("driver-test","/availability")["effective"])
        self.assertTrue(self.current(r)["driver_eligibility_review"])
        self.assertEqual(self.current(r)["status"],"ASSIGNED")
        self.bad(409,lambda:self.action(r,"driver-test","driver-stage",stage="EN_ROUTE"))
        self.bad(404,lambda:self.action(r,"driver-test","review-recovery",reason="SAFETY"))
        self.assertEqual(self.get("driver-other","/safety-restrictions"),[])
        private=self.get("driver-test","/safety-restrictions")[0]
        self.assertNotIn("ride_id",private);self.assertNotIn("category",private);self.assertNotIn("reporter",private)
        path=f"/safety-restrictions/{hold['id']}/appeal"
        b={"request_id":self.token(),"expected_version":private["version"]}
        self.bad(404,lambda:self.post("driver-other",path,b))
        first=self.post("driver-test",path,b);self.market=self.reopen()
        self.assertEqual(self.post("driver-test",path,b),first)
        self.renewal_decision(self.renew())
        self.assertFalse(self.get("driver-test","/eligibility")["eligible_now"])
        self.action(r,"review-test","review-recovery",reason="SAFETY")
        self.assertEqual(self.current(r)["status"],"RECOVERY_PENDING")
        self.assertEqual(self.payinfo(r)["amount_cents"],before["amount_cents"])
        i=self.get("driver-other","/invitations")[0]
        self.post("driver-other",f"/invitations/{i['invitation_id']}/replacement",
            {"request_id":self.token(),"expected_version":i["expected_version"],"driver_fare_cents":7500})
        self.assertFalse(self.current(r)["safety_review_required"],"Driver-specific report must not block independently eligible backup")
        self.assertEqual(self.get("driver-other","/safety-cases"),[])
        self.assertEqual(self.get("rider-test","/safety-cases")[0]["id"],case["id"])
        self.assertNotIn("assignment_driver",self.get("rider-test","/safety-cases")[0])
        self.complete(r,"driver-other")
        self.assertEqual(self.payinfo(r)["state"],"CAPTURED")
        self.assertEqual(self.get("driver-other","/wallet")["available_cents"],7500)
        self.assertEqual(self.get("driver-test","/wallet")["rides"],[])
        review=self.get("review-test","/safety-cases")[0]
        self.bad(409,lambda:self.post("review-test",f"/safety-cases/{case['id']}/decision",
            {"request_id":self.token(),"expected_version":review["version"],"decision":"RESOLVE","reason":"SYNTHETIC_CHECK_COMPLETE"}))
        self.restriction(review,"LIFT")
        self.assertTrue(self.get("driver-test","/eligibility")["eligible_now"])

    def test_multiple_holds_and_review_due_no_automatic_unblock(self):
        r=self.assigned()
        a=self.restriction(self.report_and_acknowledge(r,"IDENTITY_MISMATCH"))
        b=self.restriction(self.report_and_acknowledge(r,"HARASSMENT"))
        self.restriction(a,"LIFT")
        self.assertFalse(self.get("driver-test","/eligibility")["eligible_now"])
        self.now+=timedelta(hours=25);self.login("driver-test");self.login("review-test")
        active=[x for x in self.get("driver-test","/safety-restrictions") if x["status"]=="ACTIVE"]
        self.assertEqual(len(active),1);self.assertTrue(active[0]["review_due"])
        self.renewal_decision(self.renew())
        self.assertFalse(self.get("driver-test","/eligibility")["eligible_now"])
        self.restriction(b,"LIFT")
        self.assertTrue(self.get("driver-test","/eligibility")["eligible_now"])

    def test_active_trip_not_reassigned_after_safety_report(self):
        r=self.assigned();self.now+=timedelta(hours=1)
        self.action(r,"driver-test","driver-stage",stage="EN_ROUTE")
        self.action(r,"driver-test","driver-stage",stage="ARRIVED")
        pin=self.action(r,"rider-test","issue-pin",identity_matched=True)["pin"]
        self.action(r,"driver-test","start",pin=pin)
        self.restriction(self.report_and_acknowledge(r,"UNSAFE_DRIVING"))
        self.bad(409,lambda:self.action(r,"review-test","review-recovery",reason="SAFETY"))
        self.action(r,"driver-test","complete")
        self.assertEqual(self.payinfo(r)["state"],"CAPTURED")

    def test_no_show_disputed_reset_requires_consent_fresh_arrival_and_pin(self):
        r=self.assigned();self.now+=timedelta(hours=1)
        self.action(r,"driver-test","driver-stage",stage="EN_ROUTE")
        self.action(r,"driver-test","driver-stage",stage="ARRIVED")
        old_pin=self.action(r,"rider-test","issue-pin",identity_matched=True)["pin"]
        self.now+=timedelta(minutes=15)
        self.action(r,"driver-test","no-show",contact_attempted=True)
        self.assertTrue(self.current(r)["pickup_reset_available"])
        self.bad(409,lambda:self.action(r,"review-test","review-reset"))
        self.bad(404,lambda:self.action(r,"driver-test","request-reset"))
        self.action(r,"rider-test","request-reset")
        self.market=self.reopen()
        self.action(r,"review-test","review-reset")
        self.assertTrue(self.current(r)["coordination_reset_used"])
        self.assertFalse(self.current(r).get("no_show_reported",False))
        self.assertEqual(self.current(r)["driver_stage"],"ASSIGNED")
        self.bad(409,lambda:self.action(r,"driver-test","start",pin=old_pin))
        self.bad(409,lambda:self.action(r,"rider-test","issue-pin",identity_matched=True))
        self.action(r,"driver-test","driver-stage",stage="EN_ROUTE")
        self.action(r,"driver-test","driver-stage",stage="ARRIVED")
        pin=self.action(r,"rider-test","issue-pin",identity_matched=True)["pin"]
        self.action(r,"driver-test","start",pin=pin);self.action(r,"driver-test","complete")
        self.assertEqual(self.payinfo(r)["state"],"CAPTURED")

    def test_pin_lock_reset_bounded_and_safety_block_cannot_be_overridden(self):
        r=self.assigned();self.now+=timedelta(hours=1)
        self.action(r,"driver-test","driver-stage",stage="EN_ROUTE")
        self.action(r,"driver-test","driver-stage",stage="ARRIVED")
        pin=self.action(r,"rider-test","issue-pin",identity_matched=True)["pin"]
        bad="111111" if pin!="111111" else "222222"
        for _ in range(5):
            self.post("driver-test",f"/requests/{r['id']}/start",{"request_id":self.token(),
                "expected_version":self.current(r)["version"],"pin":bad},409)
        self.assertEqual(self.current(r)["pin_status"],"LOCKED")
        self.action(r,"rider-test","request-reset")
        case=self.report_and_acknowledge(r)
        self.bad(409,lambda:self.action(r,"review-test","review-reset"))
        self.post("review-test",f"/safety-cases/{case['id']}/decision",
            {"request_id":self.token(),"expected_version":case["version"],"decision":"RESOLVE","reason":"SYNTHETIC_CHECK_COMPLETE"})
        self.action(r,"review-test","review-reset")
        self.bad(409,lambda:self.action(r,"review-test","review-reset"))
        self.bad(409,lambda:self.action(r,"rider-test","request-reset"))

    def test_late_review_recovery_keeps_booking_and_requires_new_pickup(self):
        r=self.assigned();self.now+=timedelta(hours=1)
        self.action(r,"driver-test","driver-stage",stage="EN_ROUTE")
        self.action(r,"driver-test","driver-stage",stage="ARRIVED")
        self.now+=timedelta(minutes=31)
        self.action(r,"driver-test","no-show",contact_attempted=True)
        self.action(r,"rider-test","request-reset")
        self.bad(409,lambda:self.action(r,"review-test","review-reset"))
        self.action(r,"review-test","review-recovery",reason="COORDINATION")
        self.assertEqual(self.current(r)["recovery_status"],"SUPPORT_REQUIRED")
        self.assertEqual(self.payinfo(r)["state"],"AUTHORIZED")
        self.register("driver-other","driver");self.approve("driver-other")
        self.action(r,"rider-test","pickup",ready_at=(self.now+timedelta(hours=1)).isoformat(),observed_at=self.now.isoformat())
        i=self.get("driver-other","/invitations")[0]
        self.post("driver-other",f"/invitations/{i['invitation_id']}/replacement",
            {"request_id":self.token(),"expected_version":i["expected_version"],"driver_fare_cents":7500})
        self.assertEqual(self.current(r)["status"],"ASSIGNED")
        self.assertFalse(self.current(r).get("coordination_reset_requested",False))
        self.assertEqual(self.payinfo(r)["state"],"AUTHORIZED")

    def test_review_reset_never_breaks_next_confirmed_ride(self):
        r=self.assigned()
        # Katy outbound duration 60, plus 80 minutes to return to Katy.
        # First pickup +60, second +205: only 5 minutes of spare time.
        next_ride=self.request(minutes=205)
        self.checkout(next_ride,self.bid())
        self.now+=timedelta(hours=1)
        self.action(r,"driver-test","driver-stage",stage="EN_ROUTE")
        self.action(r,"driver-test","driver-stage",stage="ARRIVED")
        self.now+=timedelta(minutes=15)
        self.action(r,"driver-test","no-show",contact_attempted=True)
        self.action(r,"rider-test","request-reset")
        self.bad(409,lambda:self.action(r,"review-test","review-reset"))
        self.action(r,"review-test","review-recovery",reason="COORDINATION")
        self.assertEqual(self.current(next_ride)["status"],"ASSIGNED")
        self.assertEqual(self.payinfo(next_ride)["state"],"AUTHORIZED")

    def test_report_retry_after_replacement_cannot_retarget_restriction(self):
        r=self.assigned();self.register("driver-other","driver");self.approve("driver-other")
        path=f"/requests/{r['id']}/safety-report"
        b={"request_id":self.token(),"category":"IDENTITY_MISMATCH"}
        case=self.post("rider-test",path,b,201)
        self.action(r,"review-test","review-recovery",reason="SAFETY")
        i=self.get("driver-other","/invitations")[0]
        self.post("driver-other",f"/invitations/{i['invitation_id']}/replacement",
            {"request_id":self.token(),"expected_version":i["expected_version"],"driver_fare_cents":7500})
        self.market=self.reopen()
        self.assertEqual(self.post("rider-test",path,b,201),case)
        c=self.get("review-test","/safety-cases")[0]
        self.assertEqual(c["assignment_driver"],self.actors["driver-test"])
        self.assertFalse(self.current(r)["safety_review_required"])

    def feedback(self,r,who="rider-test",rating=5,tags=None,body=None,expected=201):
        return self.post(who,f"/requests/{r['id']}/feedback",body or {
            "request_id":self.token(),"rating":rating,"tags":tags or []},expected)

    def support(self,r,kind="BOOKING",who="rider-test",item=None,share=False,body=None,expected=201):
        return self.post(who,f"/requests/{r['id']}/support",body or {
            "request_id":self.token(),"kind":kind,"item_category":item,"share_with_counterpart":share},expected)

    def support_action(self,c,who,action,body=None,**extra):
        return self.post(who,f"/support-cases/{c['id']}/{action}",body or {
            "request_id":self.token(),"expected_version":c["version"],**extra})

    def test_feedback_private_both_sides_completed_only_and_idempotent(self):
        r=self.assigned()
        self.bad(409,lambda:self.feedback(r))
        self.bad(409,lambda:self.feedback(r,"driver-test"))
        self.complete(r)
        payment=self.payinfo(r)
        self.register("rider-other","passenger");self.register("driver-other","driver")
        self.bad(404,lambda:self.feedback(r,"rider-other"))
        self.bad(404,lambda:self.feedback(r,"driver-other"))
        self.bad(404,lambda:self.feedback(r,"review-test"))
        for rating,tags in [(0,[]),(6,[]),(True,[]),(4,["private phone"]),(4,["PUNCTUAL","PUNCTUAL"]),(4,["READY_AT_PICKUP"]),(4,[{}])]:
            self.bad(400,lambda:self.feedback(r,rating=rating,tags=tags))
        body={"request_id":self.token(),"rating":1,"tags":["COURTEOUS"]}
        first=self.feedback(r,body=body)
        self.market=self.reopen()
        self.assertEqual(self.feedback(r,body=body),first)
        self.bad(409,lambda:self.feedback(r,body={**body,"rating":2}))
        self.bad(409,lambda:self.feedback(r))
        self.assertEqual(self.get("driver-test","/feedback"),[])
        d=self.feedback(r,"driver-test",4,["READY_AT_PICKUP"])
        self.assertEqual(self.get("rider-test","/feedback"),[first])
        self.assertEqual(self.get("driver-test","/feedback"),[d])
        self.assertEqual(self.get("rider-other","/feedback"),[])
        self.assertEqual(self.get("driver-other","/feedback"),[])
        self.assertEqual(len(self.get("review-test","/feedback")),2)
        self.assertNotIn("author",first)
        self.assertNotIn("rating",self.current(r))
        self.assertEqual(self.get("driver-test","/safety-restrictions"),[])
        self.assertEqual(self.payinfo(r),payment)
        self.assertTrue(self.get("driver-test","/eligibility")["eligible_now"])

    def test_support_private_review_and_one_appeal_no_finance_effect(self):
        r=self.assigned();before=self.payinfo(r)
        self.register("rider-other","passenger")
        c=self.support(r,"PAYMENT")
        self.assertEqual(self.get("driver-test","/support-cases"),[])
        self.assertEqual(self.get("rider-other","/support-cases"),[])
        self.assertEqual(self.get("review-test","/support-cases")[0]["access"],"REVIEWER")
        self.assertNotIn("reporter",c)
        self.bad(409,lambda:self.support(r,"PAYMENT"))
        self.bad(404,lambda:self.support_action(c,"rider-other","withdraw"))
        self.bad(404,lambda:self.support_action(c,"rider-test","decision",decision="ACKNOWLEDGE",reason="REVIEW_IN_PROGRESS"))
        self.bad(409,lambda:self.support_action(c,"review-test","decision",decision="RESOLVE",reason="REFERRED_TO_FINANCE"))
        a=self.support_action(c,"review-test","decision",decision="ACKNOWLEDGE",reason="REVIEW_IN_PROGRESS")
        self.bad(409,lambda:self.support_action(c,"review-test","decision",decision="RESOLVE",reason="REFERRED_TO_FINANCE"))
        self.bad(400,lambda:self.support_action(a,"review-test","decision",decision="RESOLVE",reason="REFUND"))
        res=self.support_action(a,"review-test","decision",decision="RESOLVE",reason="REFERRED_TO_FINANCE")
        self.market=self.reopen()
        self.assertEqual(self.get("rider-test","/support-cases")[0]["resolution"],"REFERRED_TO_FINANCE")
        re=self.support_action(res,"rider-test","reopen")
        self.assertTrue(re["appeal_used"])
        a=self.support_action(re,"review-test","decision",decision="ACKNOWLEDGE",reason="REVIEW_IN_PROGRESS")
        res=self.support_action(a,"review-test","decision",decision="RESOLVE",reason="INFORMATION_PROVIDED")
        self.bad(409,lambda:self.support_action(res,"rider-test","reopen"))
        self.assertEqual(self.payinfo(r),before)
        self.assertEqual(self.get("review-test","/finance-journal"),[])
        self.assertEqual(self.get("review-test","/safety-cases"),[])

    def test_lost_item_opt_in_scope_response_revocation_and_reopen(self):
        r=self.assigned()
        self.bad(409,lambda:self.support(r,"LOST_ITEM",item="BAG",share=True))
        self.complete(r)
        self.register("rider-other","passenger");self.register("driver-other","driver")
        c=self.support(r,"LOST_ITEM",item="BAG")
        self.assertFalse(c["shared"])
        self.assertEqual(self.get("driver-test","/support-cases"),[])
        self.bad(404,lambda:self.support_action(c,"driver-test","respond",response="POSSIBLE_MATCH"))
        c=self.support_action(c,"rider-test","share",enabled=True)
        self.assertTrue(c["shared"])
        self.assertEqual(self.get("driver-other","/support-cases"),[])
        self.assertEqual(self.get("rider-other","/support-cases"),[])
        visible=self.get("driver-test","/support-cases")[0]
        self.assertEqual(visible["access"],"COUNTERPART")
        for key in ("reporter","counterpart","driver","passenger","username","address","phone"):self.assertNotIn(key,visible)
        self.bad(404,lambda:self.support_action(c,"rider-test","respond",response="POSSIBLE_MATCH"))
        self.bad(404,lambda:self.support_action(c,"driver-other","respond",response="POSSIBLE_MATCH"))
        b={"request_id":self.token(),"expected_version":visible["version"],"response":"POSSIBLE_MATCH"}
        response=self.support_action(visible,"driver-test","respond",body=b)
        self.assertEqual(self.support_action(visible,"driver-test","respond",body=b),response)
        report=self.get("rider-test","/support-cases")[0]
        self.assertEqual(report["response"],"POSSIBLE_MATCH")
        c=self.support_action(report,"rider-test","share",enabled=False)
        self.assertEqual(self.get("driver-test","/support-cases"),[])
        self.bad(404,lambda:self.support_action(visible,"driver-test","respond",body=b))
        c=self.support_action(c,"rider-test","share",enabled=True)
        a=self.support_action(c,"review-test","decision",decision="ACKNOWLEDGE",reason="REVIEW_IN_PROGRESS")
        res=self.support_action(a,"review-test","decision",decision="RESOLVE",reason="EXTERNAL_COORDINATION_REQUIRED")
        self.assertFalse(res["shared"])
        self.assertEqual(self.get("driver-test","/support-cases"),[])
        reopen=self.support_action(res,"rider-test","reopen")
        self.assertFalse(reopen["shared"])
        self.assertEqual(self.get("driver-test","/support-cases"),[])
        reopen=self.support_action(reopen,"rider-test","share",enabled=True)
        self.assertTrue(reopen["shared"])
        withdrawn=self.support_action(reopen,"rider-test","withdraw")
        self.assertEqual(withdrawn["status"],"WITHDRAWN")
        self.assertEqual(self.get("driver-test","/support-cases"),[])

    def test_found_item_driver_sharing_expires_and_no_direct_contact(self):
        r=self.assigned();self.complete(r)
        c=self.support(r,"FOUND_ITEM",who="driver-test",item="ELECTRONICS",share=True)
        self.assertEqual(self.get("rider-test","/support-cases")[0]["access"],"COUNTERPART")
        a=self.support_action(c,"rider-test","respond",response="UNSURE")
        self.assertEqual(a["response"],"UNSURE")
        self.now+=timedelta(days=7);self.login("rider-test");self.login("driver-test");self.login("review-test")
        self.assertEqual(self.get("rider-test","/support-cases"),[])
        c=self.get("driver-test","/support-cases")[0]
        self.assertFalse(c["shared"])
        self.assertEqual(c["status"],"OPEN")
        self.bad(404,lambda:self.support_action(c,"rider-test","respond",response="POSSIBLE_MATCH"))
        c=self.support_action(c,"driver-test","share",enabled=False)
        self.bad(409,lambda:self.support_action(c,"driver-test","share",enabled=True))
        self.assertFalse(self.get("review-test","/support-cases")[0]["shared"])

    def test_support_rejects_free_text_invalid_categories_and_sharing_nonitems(self):
        r=self.assigned()
        for b in [
            {"request_id":self.token(),"kind":"BOOKING","item_category":None,"share_with_counterpart":True},
            {"request_id":self.token(),"kind":"BOOKING","item_category":"BAG","share_with_counterpart":False},
            {"request_id":self.token(),"kind":"SAFETY","item_category":None,"share_with_counterpart":False},
            {"request_id":self.token(),"kind":"BOOKING","item_category":None,"share_with_counterpart":"true"},
            {"request_id":self.token(),"kind":"BOOKING","item_category":None,"share_with_counterpart":False,"note":"PII-DO-NOT-STORE"}]:
            self.bad(400,lambda:self.support(r,body=b))
        self.bad(400,lambda:self.support(r,"FOUND_ITEM",item="BAG",share=True))
        self.bad(400,lambda:self.support(r,"LOST_ITEM",who="driver-test",item="BAG"))
        self.assertEqual(self.get("review-test","/support-cases"),[])
        with sqlite3.connect(self.path) as db:
            data=[s for s, in db.execute("SELECT payload FROM entities UNION ALL SELECT payload FROM audit")]
        self.assertFalse(any("PII-DO-NOT-STORE" in s for s in data))

    def test_prior_driver_private_support_only_after_replacement_and_cancel(self):
        r=self.assigned();self.register("driver-other","driver");self.approve("driver-other")
        self.register("driver-stranger","driver");self.approve("driver-stranger")
        self.action(r,"driver-test","release",reason="VEHICLE_ISSUE")
        i=self.get("driver-other","/invitations")[0]
        self.post("driver-other",f"/invitations/{i['invitation_id']}/replacement",
            {"request_id":self.token(),"expected_version":i["expected_version"],"driver_fare_cents":7500})
        self.assertEqual(self.get("driver-test","/support-prior-rides"),[{"id":r["id"]}])
        self.assertEqual(self.get("driver-stranger","/support-prior-rides"),[])
        self.bad(404,lambda:self.support(r,"BOOKING",who="driver-stranger"))
        c=self.support(r,"BOOKING",who="driver-test")
        self.assertEqual(self.get("rider-test","/support-cases"),[])
        self.assertEqual(self.get("driver-other","/support-cases"),[])
        self.bad(404,lambda:self.feedback(r,"driver-test"))
        self.bad(404,lambda:self.support(r,"FOUND_ITEM",who="driver-test",item="BAG"))
        self.action(r,"rider-test","cancel")
        self.market=self.reopen()
        self.assertEqual(self.get("driver-other","/support-prior-rides"),[{"id":r["id"]}])
        self.assertEqual(self.get("driver-test","/support-cases"),[c])
        self.support(r,"PAYMENT",who="driver-other")
        self.assertEqual(self.get("rider-test","/support-cases"),[])
        self.assertEqual(self.get("driver-stranger","/support-cases"),[])

    def test_concurrent_support_creation_and_feedback_once(self):
        r=self.assigned();self.complete(r)
        for action,data in [("support",{"kind":"SERVICE","item_category":None,"share_with_counterpart":False}),
                            ("feedback",{"rating":4,"tags":[]})]:
            bodies=[{**data,"request_id":self.token()} for _ in range(2)]
            markets=[self.reopen(),self.reopen()]
            def submit(i):
                try:return self.result("rider-test","POST",f"/requests/{r['id']}/{action}",bodies[i],markets[i])[0]
                except Problem as err:return err.status
            with concurrent.futures.ThreadPoolExecutor(2) as pool:
                self.assertEqual(sorted(pool.map(submit,range(2))),[201,409])
        self.assertEqual(len(self.get("rider-test","/feedback")),1)
        self.assertEqual(len(self.get("rider-test","/support-cases")),1)

    def test_concurrent_support_actions_only_one_wins(self):
        r=self.assigned();c=self.support(r)
        bodies=[{"request_id":self.token(),"expected_version":c["version"],
                 "decision":"ACKNOWLEDGE","reason":"REVIEW_IN_PROGRESS"} for _ in range(2)]
        markets=[self.reopen(),self.reopen()]
        def submit(i):
            try:return self.result("review-test","POST",f"/support-cases/{c['id']}/decision",bodies[i],markets[i])[0]
            except Problem as err:return err.status
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            self.assertEqual(sorted(pool.map(submit,range(2))),[200,409])
        self.assertEqual(self.get("rider-test","/support-cases")[0]["version"],2)

    def test_v3_pilot_migration_preserves_active_booking_and_mode(self):
        r=self.assigned();payment=self.payinfo(r)
        with sqlite3.connect(self.path) as db:
            db.execute("PRAGMA user_version=3")
        with self.assertRaises(RuntimeError):SQLiteMarket(self.path,lambda:self.now,mode="demo")
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0],3)
        self.market=self.reopen()
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0],SCHEMA_VERSION)
        self.assertEqual(self.current(r)["status"],"ASSIGNED")
        self.assertEqual(self.payinfo(r),payment)
        self.assertEqual(self.get("rider-test","/support-cases"),[])
        c=self.support(r)
        self.market=self.reopen()
        self.assertEqual(self.get("rider-test","/support-cases"),[c])

    def test_support_open_replay_preserves_one_case_after_restart(self):
        r=self.assigned()
        b={"request_id":self.token(),"kind":"SERVICE","item_category":None,"share_with_counterpart":False}
        c=self.support(r,body=b)
        self.market=self.reopen()
        self.assertEqual(self.support(r,body=b),c)
        self.bad(409,lambda:self.support(r,body={**b,"kind":"PAYMENT"}))
        self.assertEqual(len(self.get("rider-test","/support-cases")),1)


class AcceptedPilotFixes(PilotTests):
    """Regression tests for issues #45–#48, run on top of the pilot fixtures.

    Inherits PilotTests' helpers; only the tests below are run for this class.
    """

    def test_one_rider_cannot_lock_out_others(self):  # 45
        self.register("other-rider","passenger")
        made=0
        while made<25:
            try:
                self.result("rider-test","POST","/requests",dict(request_id=self.token(),airport="IAH",zone="Katy",
                    direction="TO_AIRPORT",pickup_at=(self.now+timedelta(hours=3)).isoformat(),vehicle="SEDAN",seats=1,bags=1))
            except Problem as err:
                self.assertEqual(err.status,409)
                break
            made+=1
        self.assertEqual(made,20)
        r=self.post("other-rider","/requests",dict(request_id=self.token(),airport="IAH",zone="Katy",direction="TO_AIRPORT",
            pickup_at=(self.now+timedelta(hours=3)).isoformat(),vehicle="SEDAN",seats=1,bags=1),201)
        self.assertEqual(r["status"],"REQUESTED")
        first=self.get("rider-test","/requests")[0]
        self.action(first,"rider-test","cancel")
        self.post("rider-test","/requests",dict(request_id=self.token(),airport="IAH",zone="Katy",direction="TO_AIRPORT",
            pickup_at=(self.now+timedelta(hours=3)).isoformat(),vehicle="SEDAN",seats=1,bags=1),201)

    def test_return_offer_pauses_at_outbound_pickup_instead_of_closing(self):  # 46
        self.approve();self.register("other-rider","passenger")
        a=self.post("rider-test","/requests",{"request_id":self.token(),"airport":"IAH","zone":"Katy","direction":"TO_AIRPORT",
            "pickup_at":(self.now+timedelta(minutes=5)).isoformat(),"vehicle":"SEDAN","seats":2,"bags":2},201)
        self.checkout(a,self.bid())
        plan={"anchor_id":a["id"],"destination":"Katy","deadline":(self.now+timedelta(hours=9)).isoformat(),"max_wait_min":180,
              "vehicle_cost_cents_per_mile":45,"time_value_cents_per_hour":1000,"min_incremental_value_cents":1,
              "hypothetical_driver_fare_cents":5500,"at_airport_if_completed":False}
        self.post("driver-test","/return-watch",{"request_id":self.token(),"expected_version":0,"enabled":True,"plan":plan})
        b=self.return_request(minutes=125);o=self.return_offer()
        mine=lambda:[i.get("my_offer",{}).get("status") for i in self.get("driver-test","/invitations")]
        self.now+=timedelta(minutes=5)  # outbound pickup is due: the return no longer provably fits
        self.assertEqual(self.get("other-rider",f"/requests/{b['id']}/offers"),[])
        self.bad(409,lambda:self.accept_return(b,o))
        self.assertEqual(mine(),["OFFERED"])  # paused, not closed for good
        self.action(a,"driver-test","driver-stage",stage="EN_ROUTE");self.action(a,"driver-test","driver-stage",stage="ARRIVED")
        pin=self.action(a,"rider-test","issue-pin",identity_matched=True)["pin"];self.action(a,"driver-test","start",pin=pin)
        self.assertEqual([x["offer_id"] for x in self.get("other-rider",f"/requests/{b['id']}/offers")],[o["offer_id"]])
        self.assertEqual(self.accept_return(b,o)["status"],"ASSIGNED")

    def test_withdrawn_support_case_can_be_restored_once(self):  # 47
        r=self.assigned();self.complete(r)
        c=self.support(r,"LOST_ITEM",item="ELECTRONICS",share=True)
        w=self.support_action(c,"rider-test","withdraw")
        self.assertEqual(w["status"],"WITHDRAWN")
        again=self.support(r,"LOST_ITEM",item="ELECTRONICS",share=False,expected=200)
        self.assertEqual((again["id"],again["status"],again["shared"]),(c["id"],"OPEN","False"=="True"))
        self.assertEqual(len(self.get("rider-test","/support-cases")),1)
        w=self.support_action(again,"rider-test","withdraw")
        self.bad(409,lambda:self.support(r,"LOST_ITEM",item="ELECTRONICS"))
        self.bad(409,lambda:self.support_action(w,"rider-test","reopen"))

    def test_withdrawn_case_reopens_without_sharing(self):  # 47
        r=self.assigned();self.complete(r)
        c=self.support(r,"LOST_ITEM",item="ELECTRONICS",share=True)
        w=self.support_action(c,"rider-test","withdraw")
        back=self.support_action(w,"rider-test","reopen")
        self.assertEqual((back["status"],back["shared"]),("OPEN",False))
        self.assertEqual(self.get("driver-test","/support-cases"),[])

    def test_manual_later_pickup_supersedes_flight_suggestion(self):  # 48
        r=self.inbound();self.link(r)
        suggested=self.now+timedelta(minutes=105)
        self.observe(r,"DELAYED",suggested-timedelta(minutes=45))
        self.assertEqual(self.current(r)["flight_advisory"]["proposed_pickup_at"],suggested.isoformat())
        later=suggested+timedelta(minutes=45)
        self.action(r,"rider-test","pickup",observed_at=self.now.isoformat(),ready_at=later.isoformat())
        self.assertIsNone(self.current(r)["flight_advisory"]["proposed_pickup_at"])
        self.bad(409,lambda:self.action(r,"rider-test","flight-decision",decision="APPLY_LATER_PICKUP"))


def load_tests(loader, tests, pattern):
    """Run PilotTests once, and only the new tests from AcceptedPilotFixes."""
    suite = unittest.TestSuite()
    suite.addTests(loader.loadTestsFromTestCase(PilotTests))
    suite.addTests(AcceptedPilotFixes(name) for name in loader.getTestCaseNames(AcceptedPilotFixes)
                   if name in AcceptedPilotFixes.__dict__)
    return suite
