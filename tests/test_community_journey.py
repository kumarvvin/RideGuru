# SPDX-License-Identifier: AGPL-3.0-only
from datetime import datetime,timedelta,timezone
from pathlib import Path
import concurrent.futures
import json
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from backend.app import Problem
from backend.community_market import DEMO_ACTORS
from backend.community_store import SQLiteMarket

class JourneyTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/"journey.sqlite3"
        self.now=datetime(2026,12,17,12,tzinfo=timezone.utc)
        self.market=self.reopen()
        self.n=0
        self.r=self.create()
        self.assign()
    def reopen(self):return SQLiteMarket(self.path,lambda:self.now)
    def token(self):
        self.n+=1;return f"action-{self.n:06d}"
    def result(self,actor,method,path,body=None,market=None):
        return (market or self.market).dispatch(method,path,DEMO_ACTORS[actor],body or {})
    def call(self,actor,method,path,body=None):
        code,value=self.result(actor,method,path,body)
        self.assertLess(code,400,value)
        return value
    def get(self,actor,path):return self.call(actor,"GET",path)
    def post(self,actor,path,body):return self.call(actor,"POST",path,body)
    def create(self):
        return self.post("rider-a","/requests",dict(request_id=self.token(),airport="IAH",zone="Katy",direction="FROM_AIRPORT",
            pickup_at=(self.now+timedelta(hours=1)).isoformat(),vehicle="SEDAN",seats=2,bags=2))
    def assign(self):
        i=self.get("driver-a","/invitations")[0]["invitation_id"]
        o=self.post("driver-a",f"/invitations/{i}/bid",{"request_id":self.token(),"driver_fare_cents":7500})
        self.post("rider-a",self.route("accept"),{"offer_id":o["offer_id"]})
    def route(self,action):return f"/requests/{self.r['id']}/{action}"
    def current(self):return self.get("rider-a","/requests")[0]
    def body(self,**kw):return dict(request_id=self.token(),expected_version=self.current()["version"],**kw)
    def action(self,actor,action,**kw):return self.post(actor,self.route(action),self.body(**kw))
    def bad(self,status,fn):
        with self.assertRaises(Problem) as err:fn()
        self.assertEqual(err.exception.status,status)
    def arrive(self,driver="driver-a"):
        self.now+=timedelta(hours=1)
        self.action(driver,"driver-stage",stage="EN_ROUTE")
        self.action(driver,"driver-stage",stage="ARRIVED")
    def issue(self):
        with patch("backend.community_journey.secrets.randbelow",return_value=42718):
            return self.action("rider-a","issue-pin",identity_matched=True)["pin"]

    def test_start_requires_arrival_and_pin_then_history(self):
        self.bad(409,lambda:self.action("rider-a","issue-pin",identity_matched=True))
        self.arrive()
        self.bad(409,lambda:self.action("rider-a","issue-pin",identity_matched=False))
        self.bad(409,lambda:self.action("driver-a","start",pin="042718"))
        self.bad(400,lambda:self.action("driver-a","start"))
        code=self.issue()
        self.assertEqual(code,"042718")
        self.market=self.reopen()
        self.assertEqual(self.action("driver-a","start",pin=code)["status"],"IN_PROGRESS")
        self.action("driver-a","complete")
        self.assertEqual(self.get("driver-a","/trip-history")[0]["pin_status"],"VERIFIED")
        self.assertEqual(self.get("driver-b","/trip-history"),[])

    def test_pin_never_leaked_to_driver_or_reviewer_or_database(self):
        self.arrive();body=self.body(identity_matched=True)
        with patch("backend.community_journey.secrets.randbelow",return_value=42718):
            generated=self.post("rider-a",self.route("issue-pin"),body)
        self.assertEqual(generated["pin"],"042718")
        self.assertIsNone(self.post("rider-a",self.route("issue-pin"),body)["pin"])
        self.bad(404,lambda:self.action("rider-b","issue-pin",identity_matched=True))
        self.bad(404,lambda:self.action("driver-a","issue-pin",identity_matched=True))
        for who,path in (("driver-a","/assignments"),("reviewer","/recovery-desk"),("rider-a","/requests")):
            data=json.dumps(self.get(who,path));self.assertNotIn("042718",data);self.assertNotIn("pin_hash",data);self.assertNotIn("pin_salt",data)
        with sqlite3.connect(self.path) as db:
            contents=[v for (v,) in db.execute("SELECT payload FROM entities UNION ALL SELECT payload FROM audit")]
        self.assertFalse(any('"042718"' in v for v in contents))
        self.action("driver-a","start",pin="042718")
        with sqlite3.connect(self.path) as db:
            self.assertFalse(any('"042718"' in v for (v,) in db.execute("SELECT payload FROM entities UNION ALL SELECT payload FROM audit")))

    def test_failed_pin_attempts_commit_persist_and_replay(self):
        self.arrive();correct=self.issue()
        for n in range(5):
            body=self.body(pin="012345")
            code,result=self.result("driver-a","POST",self.route("start"),body)
            self.assertEqual(code,409);self.assertEqual(result["verification"],"REJECTED")
            self.market=self.reopen()
            self.assertEqual(self.result("driver-a","POST",self.route("start"),body),(code,result))
        self.assertEqual(self.current()["pin_status"],"LOCKED")
        self.bad(409,lambda:self.action("driver-a","start",pin=correct))
        self.bad(409,lambda:self.action("rider-a","issue-pin",identity_matched=True))

    def test_expired_and_rotated_pin(self):
        self.arrive();old=self.issue()
        self.now+=timedelta(seconds=31)
        with patch("backend.community_journey.secrets.randbelow",return_value=139925):
            new=self.action("rider-a","issue-pin",identity_matched=True)["pin"]
        self.assertEqual(self.result("driver-a","POST",self.route("start"),self.body(pin=old))[0],409)
        self.now+=timedelta(minutes=10)
        self.bad(409,lambda:self.action("driver-a","start",pin=new))
        self.assertEqual(self.current()["status"],"ASSIGNED")
        self.assertEqual(self.current()["pin_status"],"NOT_ACTIVE")

    def test_pin_generation_request_limit(self):
        self.arrive()
        for _ in range(3):
            self.issue();self.now+=timedelta(seconds=31)
        self.bad(409,lambda:self.action("rider-a","issue-pin",identity_matched=True))

    def test_wrong_driver_cannot_verify_and_release_rotates_assignment(self):
        self.arrive();pin=self.issue()
        self.bad(404,lambda:self.action("driver-b","start",pin=pin))
        # Before pickup passes use a future pickup update to allow replacement.
        # A changed pickup resets arrival and invalidates issued code.
        self.action("rider-a","pickup",observed_at=self.now.isoformat(),ready_at=(self.now+timedelta(hours=1)).isoformat())
        self.action("driver-a","release",reason="VEHICLE_ISSUE")
        i=self.get("driver-b","/invitations")[0]
        self.post("driver-b",f"/invitations/{i['invitation_id']}/replacement",{
            "request_id":self.token(),"expected_version":i["expected_version"],"driver_fare_cents":7500})
        self.assertEqual(self.current()["driver_stage"],"ASSIGNED")
        self.assertEqual(self.current()["pin_status"],"NOT_ACTIVE")
        self.assertEqual(self.get("driver-a","/assignments"),[])
        self.bad(404,lambda:self.action("driver-a","start",pin=pin))
        self.bad(409,lambda:self.action("driver-b","start",pin=pin))

    def test_readiness_opt_in_expiry_and_withdrawal(self):
        self.bad(404,lambda:self.action("rider-b","rider-stage",stage="IMMIGRATION"))
        self.action("rider-a","rider-stage",stage="IMMIGRATION")
        self.assertEqual(self.get("driver-a","/assignments")[0]["passenger_stage"],"IMMIGRATION")
        self.assertNotIn("passenger_stage",self.get("reviewer","/recovery-desk")[0])
        self.assertEqual(self.get("driver-b","/assignments"),[])
        self.now+=timedelta(minutes=16)
        self.assertIsNone(self.current()["passenger_stage"]);self.assertTrue(self.current()["passenger_stage_stale"])
        self.action("rider-a","rider-stage",stage="BAGGAGE_CLAIM")
        self.action("rider-a","rider-stage",stage="HIDDEN")
        self.assertIsNone(self.get("driver-a","/assignments")[0]["passenger_stage"])
        self.bad(400,lambda:self.action("rider-a","rider-stage",stage="PRECISE_GPS"))

    def test_arrival_and_no_show_grace_from_actual_report(self):
        self.bad(409,lambda:self.action("driver-a","driver-stage",stage="ARRIVED"))
        self.now+=timedelta(minutes=75)
        self.bad(409,lambda:self.action("driver-a","no-show",contact_attempted=True))
        self.action("driver-a","driver-stage",stage="EN_ROUTE")
        self.action("driver-a","driver-stage",stage="ARRIVED")
        self.bad(409,lambda:self.action("driver-a","no-show",contact_attempted=True))
        self.now+=timedelta(minutes=15)
        self.action("driver-a","no-show",contact_attempted=True)
        self.assertTrue(self.current()["no_show_reported"])
        self.assertEqual(self.current()["status"],"ASSIGNED")

    def test_safety_report_isolated_and_pre_start_hold(self):
        self.arrive();pin=self.issue()
        case=self.post("rider-a",self.route("safety-report"),{"request_id":self.token(),"category":"IDENTITY_MISMATCH"})
        self.assertEqual(self.get("driver-a","/safety-cases"),[])
        self.assertEqual(self.get("rider-b","/safety-cases"),[])
        self.assertTrue(self.current()["safety_review_required"])
        self.bad(409,lambda:self.action("driver-a","start",pin=pin))
        path=f"/safety-cases/{case['id']}/decision"
        b={"request_id":self.token(),"expected_version":1,"decision":"ACKNOWLEDGE","reason":"REVIEW_IN_PROGRESS"}
        self.bad(404,lambda:self.post("driver-a",path,b))
        c=self.post("reviewer",path,b)
        self.assertEqual(c["status"],"ACKNOWLEDGED")
        c=self.post("reviewer",path,{"request_id":self.token(),"expected_version":2,"decision":"RESOLVE","reason":"SYNTHETIC_CHECK_COMPLETE"})
        self.assertEqual(c["status"],"RESOLVED")
        self.assertFalse(self.current()["safety_review_required"])
        self.bad(409,lambda:self.action("driver-a","start",pin=pin))
        self.now+=timedelta(seconds=31)
        new_pin=self.issue()
        self.action("driver-a","start",pin=new_pin)

    def test_active_ride_report_does_not_force_cancellation(self):
        self.arrive();pin=self.issue();self.action("driver-a","start",pin=pin)
        self.post("driver-a",self.route("safety-report"),{"request_id":self.token(),"category":"EMERGENCY"})
        self.assertEqual(self.current()["status"],"IN_PROGRESS")
        self.action("driver-a","complete")
        self.assertEqual(self.get("reviewer","/safety-cases")[0]["status"],"OPEN")

    def test_concurrent_start_only_one_verification(self):
        self.arrive();pin=self.issue();bodies=[self.body(pin=pin),self.body(pin=pin)]
        markets=[self.reopen(),self.reopen()]
        def attempt(i):
            try:return self.result("driver-a","POST",self.route("start"),bodies[i],markets[i])[0]
            except Problem as e:return e.status
        with concurrent.futures.ThreadPoolExecutor(2) as ex:
            self.assertEqual(sorted(ex.map(attempt,range(2))),[200,409])

    def test_v1_migration_preserves_booking_and_requires_verification(self):
        with sqlite3.connect(self.path) as db:
            db.execute("DELETE FROM entities WHERE bucket IN ('_journeys','_cases')")
            db.execute("DROP TABLE market_meta")
            db.execute("PRAGMA user_version=1")
        self.market=self.reopen()
        self.assertEqual(self.current()["id"],self.r["id"])
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0],7)
        self.arrive()
        self.bad(409,lambda:self.action("driver-a","start",pin="123456"))

