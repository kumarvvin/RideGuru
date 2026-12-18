# SPDX-License-Identifier: AGPL-3.0-only
import concurrent.futures
import unittest
from datetime import datetime,timedelta,timezone
from backend.app import Problem
from backend.community_market import CommunityMarket, DEMO_ACTORS, synthetic_profile
from unittest.mock import patch

class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.now=datetime(2026,12,17,12,tzinfo=timezone.utc)
        self.market=CommunityMarket(lambda:self.now)
        self.counter=0
    def token(self):
        self.counter+=1
        return f"request-{self.counter:06d}"
    def call(self,actor,method,path,body=None):
        return self.market.dispatch(method,path,DEMO_ACTORS[actor],body or {})[1]
    def at(self,minutes):
        return (self.now+timedelta(minutes=minutes)).isoformat()
    def create(self,rider,direction,minutes,zone="Katy"):
        return self.call(rider,"POST","/requests",dict(request_id=self.token(),airport="IAH",zone=zone,direction=direction,
                    pickup_at=self.at(minutes),vehicle="SEDAN",seats=2,bags=2))
    def current(self,r,actor="rider-a"):
        return next(x for x in self.call(actor,"GET","/requests") if x["id"]==r["id"])
    def invite(self,driver):
        return self.call(driver,"GET","/invitations")[-1]
    def assign(self,r,rider="rider-a",driver="driver-a",fare=7500):
        i=self.invite(driver)
        o=self.call(driver,"POST",f"/invitations/{i['invitation_id']}/bid",dict(request_id=self.token(),driver_fare_cents=fare))
        return self.call(rider,"POST",f"/requests/{r['id']}/accept",dict(offer_id=o["offer_id"]))
    def change(self,r,rider,actor,action,**kwargs):
        r=self.current(r,rider)
        return self.call(actor,"POST",f"/requests/{r['id']}/{action}",dict(request_id=self.token(),expected_version=r["version"],**kwargs))
    def pair(self):
        a=self.assign(self.create("rider-a","TO_AIRPORT",60))
        b=self.assign(self.create("rider-b","FROM_AIRPORT",150),"rider-b")
        return a,b
    def assert_problem(self,code,fn):
        with self.assertRaises(Problem) as e:fn()
        self.assertEqual(e.exception.status,code)
    def test_coarse_return_hint_and_private_buffer(self):
        a=self.assign(self.create("rider-a","TO_AIRPORT",60))
        b=self.create("rider-b","FROM_AIRPORT",150)
        invite=self.invite("driver-a")
        self.assertEqual(invite["connection"],"RETURN")
        self.assertNotIn("connection",self.invite("driver-b"))
        self.assertNotIn("pickup_at",invite)
        self.assign(b,"rider-b")
        rows=self.call("driver-a","GET","/assignments")
        plan=next(r for r in rows if r["id"]==b["id"])["connection_plan"]
        self.assertEqual(plan["advice"],"FITS")
        self.assertEqual(plan["margin_min"],90-a["duration_min"]-20)
        self.assertNotIn(a["id"],str(plan))
        self.assertNotIn("connection_plan",self.current(b,"rider-b"))
        self.assert_problem(409,lambda:self.change(b,"rider-b","driver-a","release",
            reason="SCHEDULE_CONFLICT",only_if_conflict=True))

    def test_city_return_and_mixed_transfer(self):
        from backend.community_recovery import connection_label,driver_guidance
        first=dict(id="a",status="ASSIGNED",direction="CITY",zone="Katy",destination_zone="Downtown",
                   pickup_at=self.at(60),duration_min=50)
        second=dict(first,id="b",zone="Downtown",destination_zone="Katy",pickup_at=self.at(130))
        self.assertEqual(connection_label([first],second,self.now+timedelta(hours=2)),"RETURN")
        self.assertEqual(driver_guidance([first,second],self.now)["b"]["margin_min"],0)
        second.update(direction="TO_AIRPORT",airport="IAH",pickup_at=self.at(129.5))
        self.assertEqual(connection_label([first],second,self.now+timedelta(hours=2)),"SAME_AREA")
        plan=driver_guidance([first,second],self.now)["b"]
        self.assertEqual((plan["advice"],plan["margin_min"]),("RECOVER_NEXT",-1))

    def test_late_start_and_stale_eta_never_suggest_releasing_running_trip(self):
        from backend.community_recovery import driver_guidance
        first=dict(id="a",status="IN_PROGRESS",direction="TO_AIRPORT",zone="Katy",airport="IAH",
                   started_at=self.at(-5),pickup_at=self.at(-90),duration_min=50)
        second=dict(first,id="b",direction="FROM_AIRPORT",pickup_at=self.at(-10),status="ASSIGNED")
        second.pop("started_at")
        advice=driver_guidance([first,second],self.now)
        self.assertEqual(list(advice),["b"])
        self.assertEqual(advice["b"]["advice"],"REVIEW")
        first["started_at"]=self.at(-60)
        second["pickup_at"]=self.at(10)
        plan=driver_guidance([first,second],self.now)["b"]
        self.assertEqual((plan["advice"],plan["reason"],plan["margin_min"]),("REVIEW","ETA_STALE",None))

    def test_guarded_recovery_rechecks_replays_and_preserves_fare(self):
        a,b=self.pair()
        self.now+=timedelta(minutes=60)
        for stage in ("EN_ROUTE","ARRIVED"):
            self.change(a,"rider-a","driver-a","driver-stage",stage=stage)
        pin=self.change(a,"rider-a","rider-a","issue-pin",identity_matched=True)["pin"]
        self.change(a,"rider-a","driver-a","start",pin=pin)
        def report(minutes):
            self.now+=timedelta(seconds=1)
            self.change(a,"rider-a","driver-a","delay",observed_at=self.at(0),estimated_end_at=self.at(minutes))
        def command():
            row=next(r for r in self.call("driver-a","GET","/assignments") if r["id"]==b["id"])
            self.assertEqual(row["connection_plan"]["advice"],"RECOVER_NEXT")
            return dict(request_id=self.token(),expected_version=row["version"],
                        reason="SCHEDULE_CONFLICT",only_if_conflict=True)
        def send(body):
            return self.call("driver-a","POST",f"/requests/{b['id']}/release",body)
        report(105)
        old=command()
        report(50)
        self.assert_problem(409,lambda:send(old))
        self.assertEqual(self.current(b,"rider-b")["status"],"ASSIGNED")
        report(105)
        latest=command()
        out=send(latest)
        self.assertEqual(out["status"],"RECOVERY_PENDING")
        self.assertEqual(send(latest),out)
        self.assertEqual(self.current(a)["status"],"IN_PROGRESS")
        self.assertEqual(self.current(b,"rider-b")["locked_pricing"],b["locked_pricing"])
        self.assertEqual(self.invite("driver-b")["replacement_driver_fare_cents"],7500)

    def test_45_min_delay_conflict_release_replacement_locked(self):
        a,b=self.pair()
        self.change(a,"rider-a","rider-a","pickup",observed_at=self.at(0),ready_at=self.at(105))
        self.assertEqual(self.current(b,"rider-b")["schedule_status"],"CONFLICT")
        self.assertTrue(self.current(a)["pickup_change_pending"])
        self.assert_problem(409,lambda:self.change(a,"rider-a","driver-a","ack-pickup"))
        out=self.change(b,"rider-b","driver-a","release",reason="SCHEDULE_CONFLICT")
        self.assertEqual(out["status"],"RECOVERY_PENDING")
        self.assertEqual(self.current(a)["schedule_status"],"FEASIBLE")
        self.change(a,"rider-a","driver-a","ack-pickup")
        i=self.invite("driver-b")
        self.assertEqual(i["replacement_driver_fare_cents"],7500)
        for field in ("passenger","pickup_at","locked_pricing","driver","id"):
            self.assertNotIn(field,i)
        out=self.call("driver-b","POST",f"/invitations/{i['invitation_id']}/replacement",dict(request_id=self.token(),expected_version=i["expected_version"],driver_fare_cents=7500))
        self.assertEqual(out["status"],"ASSIGNED")
        updated=self.current(b,"rider-b")
        self.assertEqual(updated["locked_pricing"],b["locked_pricing"])
        self.assertEqual(updated["driver"],"driver-b")
        self.assertEqual([x["id"] for x in self.call("driver-a","GET","/assignments")],[a["id"]])
    def test_delay_but_still_feasible(self):
        a,b=self.pair()
        self.change(b,"rider-b","reviewer","flight",observed_at=self.at(0),ready_at=self.at(195))
        self.assertEqual(self.current(a)["schedule_status"],"FEASIBLE")
        self.assertEqual(self.current(b,"rider-b")["schedule_status"],"FEASIBLE")
    def test_early_arrival_keeps_confirmed_pickup(self):
        a,b=self.pair()
        self.change(b,"rider-b","reviewer","flight",observed_at=self.at(0),ready_at=self.at(130))
        self.assertEqual(self.current(b,"rider-b")["pickup_at"],b["pickup_at"])
    def test_stale_update_and_unauthorized(self):
        a,b=self.pair()
        self.assert_problem(409,lambda:self.change(b,"rider-b","reviewer","flight",observed_at=self.at(-31),ready_at=self.at(200)))
        self.assert_problem(404,lambda:self.change(b,"rider-b","rider-a","pickup",observed_at=self.at(0),ready_at=self.at(200)))
        self.change(b,"rider-b","reviewer","flight",observed_at=self.at(0),ready_at=self.at(200))
        self.assert_problem(409,lambda:self.change(b,"rider-b","reviewer","flight",observed_at=self.at(0),ready_at=self.at(180)))
    def test_release_idempotent_and_expiry_support(self):
        a=self.assign(self.create("rider-a","TO_AIRPORT",60))
        body=dict(request_id=self.token(),expected_version=a["version"],reason="VEHICLE_ISSUE")
        out=self.call("driver-a","POST",f"/requests/{a['id']}/release",body)
        self.assertEqual(out,self.call("driver-a","POST",f"/requests/{a['id']}/release",body))
        self.assertEqual(self.call("driver-a","GET","/invitations"),[])
        self.now+=timedelta(minutes=11)
        self.assertEqual(self.current(a)["recovery_status"],"SUPPORT_REQUIRED")
        self.change(a,"rider-a","reviewer","retry")
        self.assertEqual(self.current(a)["recovery_status"],"SEARCHING")
    def test_no_backup_and_late_release(self):
        a=self.assign(self.create("rider-a","TO_AIRPORT",60))
        self.market._profiles["driver-b"]["safety_hold"]=True
        self.now+=timedelta(minutes=61)
        out=self.change(a,"rider-a","driver-a","release",reason="CANNOT_FULFILL")
        self.assertEqual(out["recovery_status"],"SUPPORT_REQUIRED")
        self.assertEqual(self.call("driver-b","GET","/invitations"),[])
    def test_replacement_wrong_fare_ineligible_and_concurrent(self):
        a=self.assign(self.create("rider-a","TO_AIRPORT",60))
        self.change(a,"rider-a","driver-a","release",reason="CANNOT_FULFILL")
        i=self.invite("driver-b")
        path=f"/invitations/{i['invitation_id']}/replacement"
        body=dict(request_id=self.token(),expected_version=i["expected_version"],driver_fare_cents=7500)
        self.assert_problem(409,lambda:self.call("driver-b","POST",path,{**body,"driver_fare_cents":7400}))
        # Distinct requests race; only one may accept.
        def attempt(n):
            try:self.call("driver-b","POST",path,{**body,"request_id":f"race-{n:04d}"});return True
            except Problem:return False
        with concurrent.futures.ThreadPoolExecutor(2) as ex:self.assertEqual(sum(ex.map(attempt,range(2))),1)
    def test_two_distinct_replacements_race(self):
        with patch.dict(DEMO_ACTORS,{"driver-c":("driver-c","driver")}):
            self.market._profiles["driver-c"]=synthetic_profile(self.now)
            self.market._availability["driver-c"]={"available":True,"until":(self.now+timedelta(days=1)).isoformat(),"version":1}
            a=self.assign(self.create("rider-a","TO_AIRPORT",60))
            self.change(a,"rider-a","driver-a","release",reason="VEHICLE_ISSUE")
            invitations={d:self.invite(d) for d in ("driver-b","driver-c")}
            def attempt(d):
                i=invitations[d]
                try:
                    self.call(d,"POST",f"/invitations/{i['invitation_id']}/replacement",
                              {"request_id":"race-"+d,"expected_version":i["expected_version"],"driver_fare_cents":7500})
                    return 1
                except Problem:return 0
            with concurrent.futures.ThreadPoolExecutor(2) as ex:
                self.assertEqual(sum(ex.map(attempt,invitations)),1)
            self.assertEqual(len(self.call("driver-b","GET","/assignments"))+len(self.call("driver-c","GET","/assignments")),1)
    def test_unusual_locked_fare_requires_new_review(self):
        r=self.create("rider-a","TO_AIRPORT",60)
        i=self.invite("driver-a")
        o=self.call("driver-a","POST",f"/invitations/{i['invitation_id']}/bid",{"request_id":self.token(),"driver_fare_cents":100})
        self.call("reviewer","POST",f"/reviews/{o['offer_id']}/decision",{"decision":"APPROVE","reason":"Synthetic original driver review"})
        a=self.call("rider-a","POST",f"/requests/{r['id']}/accept",{"offer_id":o["offer_id"]})
        self.change(a,"rider-a","driver-a","release",reason="VEHICLE_ISSUE")
        self.assertEqual(self.current(a)["recovery_status"],"SUPPORT_REQUIRED")
        self.assertEqual(self.call("driver-b","GET","/invitations"),[])
    def test_unauthorized_mutation_hides_ride(self):
        a=self.assign(self.create("rider-a","TO_AIRPORT",60))
        self.assert_problem(404,lambda:self.call("rider-b","POST",f"/requests/{a['id']}/cancel",{"request_id":self.token(),"expected_version":1}))
        self.assert_problem(404,lambda:self.call("driver-b","POST",f"/requests/{a['id']}/release",{"request_id":self.token(),"expected_version":1,"reason":"VEHICLE_ISSUE"}))
    def test_running_ride_cannot_release_or_cancel_and_delay(self):
        a,b=self.pair()
        self.now+=timedelta(minutes=60)
        self.change(a,"rider-a","driver-a","driver-stage",stage="EN_ROUTE")
        self.change(a,"rider-a","driver-a","driver-stage",stage="ARRIVED")
        pin=self.change(a,"rider-a","rider-a","issue-pin",identity_matched=True)["pin"]
        self.change(a,"rider-a","driver-a","start",pin=pin)
        self.change(a,"rider-a","driver-a","delay",observed_at=self.at(0),estimated_end_at=self.at(105))
        self.assertEqual(self.current(b,"rider-b")["schedule_status"],"CONFLICT")
        self.assert_problem(409,lambda:self.change(a,"rider-a","driver-a","release",reason="SCHEDULE_CONFLICT"))
        self.assert_problem(409,lambda:self.change(a,"rider-a","rider-a","cancel"))
        self.change(b,"rider-b","driver-a","release",reason="SCHEDULE_CONFLICT")
        self.assertEqual(self.current(a)["status"],"IN_PROGRESS")
    def test_cancel_and_no_show_no_actual_fee(self):
        a=self.assign(self.create("rider-a","TO_AIRPORT",60))
        self.assert_problem(409,lambda:self.change(a,"rider-a","driver-a","no-show",contact_attempted=True))
        self.now+=timedelta(minutes=60)
        self.change(a,"rider-a","driver-a","driver-stage",stage="EN_ROUTE")
        self.change(a,"rider-a","driver-a","driver-stage",stage="ARRIVED")
        self.now+=timedelta(minutes=15)
        self.change(a,"rider-a","driver-a","no-show",contact_attempted=True)
        self.assertTrue(self.current(a)["no_show_reported"])
        result=self.change(a,"rider-a","rider-a","cancel")
        self.assertEqual(result["cancellation_fee_status"],"POLICY_REVIEW_REQUIRED")
        self.assertEqual(self.call("driver-a","GET","/assignments"),[])
    def test_replacement_eligibility_rechecked(self):
        a=self.assign(self.create("rider-a","TO_AIRPORT",60))
        self.change(a,"rider-a","driver-a","release",reason="VEHICLE_ISSUE")
        i=self.invite("driver-b")
        self.market._profiles["driver-b"]["safety_hold"]=True
        self.assert_problem(409,lambda:self.call("driver-b","POST",f"/invitations/{i['invitation_id']}/replacement",dict(request_id=self.token(),expected_version=i["expected_version"],driver_fare_cents=7500)))
        self.assertEqual(self.current(a)["recovery_status"],"SUPPORT_REQUIRED")

if __name__=="__main__":unittest.main()
