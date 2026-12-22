# SPDX-License-Identifier: AGPL-3.0-only
import concurrent.futures
import unittest
from datetime import datetime, timedelta, timezone
from backend.app import Problem
from backend.community_market import CommunityMarket, DEMO_ACTORS, breakdown

class CommunityMarketTests(unittest.TestCase):
    def setUp(self):
        self.now=datetime(2026,12,16,18,tzinfo=timezone.utc)
        self.market=CommunityMarket(lambda:self.now)
        self.payload=dict(request_id="request-0001",airport="IAH",zone="Katy",direction="TO_AIRPORT",
                          pickup_at=(self.now+timedelta(hours=2)).isoformat(),vehicle="SEDAN",seats=2,bags=2)
    def call(self,actor,method,path,body=None):
        return self.market.dispatch(method,path,DEMO_ACTORS.get(actor),body or {})[1]
    def ride(self,actor="rider-a",**kwargs):
        return self.call(actor,"POST","/requests",{**self.payload,**kwargs})
    def invite(self,d="driver-a"):
        return self.call(d,"GET","/invitations")[0]
    def bid(self,d="driver-a",fare=10000,**kwargs):
        i=self.invite(d)
        return self.call(d,"POST","/invitations/"+i["invitation_id"]+"/bid",
                         {"request_id":"offer-0001","driver_fare_cents":fare,**kwargs})
    def accept(self,r,o,actor="rider-a"):
        return self.call(actor,"POST","/requests/"+r["id"]+"/accept",{"offer_id":o["offer_id"]})
    def assert_status(self,status,call):
        with self.assertRaises(Problem) as e:call()
        self.assertEqual(e.exception.status,status)
    def test_money(self):
        p=breakdown(10000,"IAH")
        self.assertEqual(p["driver_payout_cents"],10000)
        self.assertEqual(p["commission_cents"],0)
        self.assertEqual(p["total_cents"],sum(p[k] for k in ["driver_fare_cents","operating_fee_cents","insurance_cents","external_fee_cents","estimated_processing_cents","tax_cents"]))
        self.assertEqual(p["operating_fee_cents"],0)  # v5: no platform fee per ride
        self.assertEqual(p["estimated_processing_cents"],(p["total_cents"]*290+9999)//10000+30)
    def test_fare_values_and_fee_rounding(self):
        for f in (0,1,100,499,500,12345,100000):
            p=breakdown(f,"HOU")
            self.assertEqual(p["driver_payout_cents"],f)
            self.assertEqual(p["estimated_processing_cents"],(p["total_cents"]*290+9999)//10000+30)
    def test_request_replay_and_mismatch(self):
        a=self.ride();self.assertEqual(a,self.ride())
        self.assert_status(409,lambda:self.ride(zone="Galveston"))
        self.assertEqual(len(self.call("rider-a","GET","/requests")),1)
    def test_input_validation(self):
        self.assert_status(400,lambda:self.ride(seats=True))
        self.assert_status(400,lambda:self.ride(seats=4,bags=4))
        self.assert_status(400,lambda:self.ride(fare=200))
        self.assert_status(400,lambda:self.ride(airport=[]))
    def test_unauthenticated(self):
        self.assert_status(401,lambda:self.call("unknown","GET","/requests"))
    def test_scoped_invites_and_privacy(self):
        r=self.ride();i=self.invite()
        self.assertNotIn("passenger",i);self.assertNotIn("pickup_at",i);self.assertNotIn("request_id",i);self.assertNotIn("id",i)
        self.assertEqual(self.call("driver-unverified","GET","/invitations"),[])
        self.assert_status(404,lambda:self.call("driver-b","POST","/invitations/"+i["invitation_id"]+"/bid",
              {"request_id":"offer-0001","driver_fare_cents":5000}))
        self.assert_status(404,lambda:self.call("rider-b","GET","/requests/"+r["id"]+"/offers"))
    def test_assignment_and_locked_price(self):
        r=self.ride();o=self.bid(fare=7500)
        assigned=self.accept(r,o)
        self.assertEqual(assigned["status"],"ASSIGNED")
        self.assertEqual(assigned["locked_pricing"]["driver_fare_cents"],7500)
        fee=assigned["locked_pricing"]["app_fee_cents"]
        self.assertEqual((assigned["locked_pricing"]["collection"],assigned["locked_pricing"]["driver_payout_cents"]),("IN_APP",7500-fee))
        self.assertEqual(assigned,self.accept(r,o))
        self.assertEqual(self.call("driver-b","GET","/assignments"),[])
        self.assertEqual(self.call("driver-a","GET","/assignments"),[assigned])
        self.assertEqual(self.call("driver-b","GET","/invitations"),[])
    def test_low_fare_hold_and_review(self):
        r=self.ride();o=self.bid(fare=100)
        self.assertEqual(o["status"],"REVIEW_REQUIRED")
        self.assertEqual(self.call("rider-a","GET","/requests/"+r["id"]+"/offers"),[])
        self.assert_status(409,lambda:self.accept(r,o))
        self.assert_status(404,lambda:self.call("driver-a","POST","/reviews/"+o["offer_id"]+"/decision",{"reason":"demo review","decision":"APPROVE"}))
        self.call("reviewer","POST","/reviews/"+o["offer_id"]+"/decision",{"reason":"Synthetic independently checked offer","decision":"APPROVE"})
        self.assertEqual(self.accept(r,o)["locked_pricing"]["driver_fare_cents"],100)
    def test_rejected_offer_stays_unavailable(self):
        r=self.ride();o=self.bid(fare=100)
        self.call("reviewer","POST","/reviews/"+o["offer_id"]+"/decision",{"reason":"Synthetic failed review","decision":"REJECT"})
        self.assert_status(409,lambda:self.accept(r,o))
    def test_no_competitor_offers_in_driver_view(self):
        r=self.ride();a=self.bid();b=self.bid("driver-b",fare=9000)
        self.assertEqual(len(self.call("rider-a","GET","/requests/"+r["id"]+"/offers")),2)
        self.assert_status(404,lambda:self.call("driver-a","GET","/requests/"+r["id"]+"/offers"))
        self.assert_status(404,lambda:self.accept(r,b,"rider-b"))
        self.accept(r,a)
        self.assert_status(409,lambda:self.accept(r,b))
    def test_expired(self):
        r=self.ride();o=self.bid();self.now+=timedelta(minutes=11)
        self.assertEqual(self.call("rider-a","GET","/requests/"+r["id"]+"/offers"),[])
        self.assert_status(409,lambda:self.accept(r,o))
    def test_recheck_eligibility_at_assignment(self):
        r=self.ride();o=self.bid();self.market._profiles["driver-a"]["safety_hold"]=True
        self.assert_status(409,lambda:self.accept(r,o))
        self.assertEqual(self.call("driver-a","GET","/assignments"),[])
    def test_conflict_blocks_second_offer_accept(self):
        a=self.ride();b=self.ride("rider-b",request_id="request-0002")
        invites=self.call("driver-a","GET","/invitations")
        first=self.call("driver-a","POST","/invitations/"+invites[0]["invitation_id"]+"/bid",{"request_id":"offer-0001","driver_fare_cents":7500})
        second=self.call("driver-a","POST","/invitations/"+invites[1]["invitation_id"]+"/bid",{"request_id":"offer-0002","driver_fare_cents":8000})
        self.accept(a,first)
        self.assert_status(409,lambda:self.accept(b,second,"rider-b"))
    def test_concurrent_accepts_only_one(self):
        r=self.ride();a=self.bid();b=self.bid("driver-b",fare=9000)
        def try_accept(o):
            try:self.accept(r,o);return True
            except Problem:return False
        with concurrent.futures.ThreadPoolExecutor(2) as ex:
            self.assertEqual(sum(ex.map(try_accept,[a,b])),1)
    def test_bid_replay(self):
        self.ride();o=self.bid(fare=7500)
        self.assertEqual(o,self.bid(fare=7500))
        self.assert_status(409,lambda:self.bid(fare=7400))
    def test_invitation_retries_reach_new_eligible_drivers_without_bypassing_hold(self):
        from backend.community_market import synthetic_profile,MAX_INVITES
        # Existing two and ten additional reviewed profiles, one held.
        for n in range(10):
            uid=f"driver-test-{n:02d}"
            self.market._profiles[uid]=synthetic_profile(self.now)
            self.market._availability[uid]={"available":True,"until":(self.now+timedelta(days=1)).isoformat(),"version":1}
        held="driver-test-09";self.market._profiles[held]["safety_hold"]=True
        self.ride()
        active=lambda:{i["driver"] for i in self.market._invites.values() if i["active"]}
        first=active();self.assertEqual(len(first),MAX_INVITES);self.assertNotIn(held,first)
        self.now+=timedelta(minutes=11);self.market.dispatch_cycle()
        # Every sedan-approved profile except the held one (demo SUV and Premium drivers aren't sedan-eligible).
        sedans={d for d,p in self.market._profiles.items() if "SEDAN" in p["vehicle"]["approved_classes"]}
        second=active();eligible=sedans-{held}
        self.assertEqual(len(second),MAX_INVITES);self.assertEqual(first|second,eligible)
        self.assertNotIn(held,second)

if __name__=="__main__": unittest.main()
