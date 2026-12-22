# SPDX-License-Identifier: AGPL-3.0-only
import unittest
from datetime import datetime,timedelta,timezone
from backend.community_market import CommunityMarket, DEMO_ACTORS
from backend.app import Problem

class ReturnTests(unittest.TestCase):
    def setUp(self):
        self.now=datetime(2026,12,17,12,tzinfo=timezone.utc)
        self.market=CommunityMarket(lambda:self.now)
        self.counter=0
    def token(self):
        self.counter+=1
        return f"return-test-{self.counter}"
    def call(self,actor,path,body=None):
        return self.market.dispatch("POST" if body is not None else "GET",path,DEMO_ACTORS[actor],body or {})[1]
    def at(self,m):
        return (self.now+timedelta(minutes=m)).isoformat()
    def create(self,rider,direction,minutes,zone="Galveston",airport="IAH"):
        return self.call(rider,"/requests",dict(request_id=self.token(),airport=airport,zone=zone,direction=direction,
                         pickup_at=self.at(minutes),vehicle="SEDAN",seats=2,bags=2))
    def invite(self,driver,zone,dir):
        return next(x for x in self.call(driver,"/invitations") if x["zone"]==zone and x["direction"]==dir)
    def bid(self,driver,inv,fare):
        return self.call(driver,"/invitations/"+inv["invitation_id"]+"/bid",dict(request_id=self.token(),driver_fare_cents=fare))
    def assign(self,r,driver="driver-a",rider="rider-a",fare=10000):
        inv=self.invite(driver,r["zone"],r["direction"])
        # Fair fares (v5): an offer may not exceed the published cap over the suggested fare.
        offer=self.bid(driver,inv,min(fare,inv["max_fare_cents"]))
        return self.call(rider,"/requests/"+r["id"]+"/accept",dict(offer_id=offer["offer_id"]))
    def anchor(self,zone="Galveston",airport="IAH"):
        return self.assign(self.create("rider-a","TO_AIRPORT",60,zone,airport))
    def body(self,r,**changes):
        b=dict(anchor_id=r["id"],destination=r["zone"],deadline=self.at(420),max_wait_min=120,
               vehicle_cost_cents_per_mile=45,time_value_cents_per_hour=2000,
               min_incremental_value_cents=0,hypothetical_driver_fare_cents=8500,at_airport_if_completed=False)
        b.update(changes);return b
    def plan(self,r,actor="driver-a",**changes):
        return self.call(actor,"/return-plan",self.body(r,**changes))
    def bad(self,code,fn):
        with self.assertRaises(Problem) as e:fn()
        self.assertEqual(e.exception.status,code)
    def test_no_requests_means_no_speculative_wait(self):
        a=self.anchor();p=self.plan(a)
        self.assertEqual(p["decision"],"LEAVE_IF_NO_MATCH")
        self.assertEqual(p["recommended"]["empty_miles10"],710)
        self.assertEqual(len(p["options"]),1)
        self.assertFalse(p["bookable"])
    def test_full_return_private_advisory_and_independent_bid(self):
        a=self.anchor();b=self.create("rider-b","FROM_AIRPORT",190)
        p=self.plan(a);x=p["recommended"]
        self.assertEqual(p["decision"],"CONSIDER_RETURN_OFFER")
        self.assertEqual(x["kind"],"FULL_RETURN");self.assertEqual(x["paid_miles10"],710)
        self.assertEqual(x["empty_miles10"],0);self.assertEqual(x["physical_miles10"],710)
        self.assertEqual(x["certainty"],"HYPOTHETICAL_FARE")
        # #115: the fare tried out is 8500; the driver nets it less the in-app fee, as a real bid would.
        self.assertEqual(x["projected_driver_fare_cents"],8500)
        self.assertEqual(x["projected_driver_payout_cents"],8500-x["app_fee_cents"])
        self.assertGreater(x["app_fee_cents"],0)
        self.assertEqual(x["wait_min_range"],[10,70])
        self.assertEqual(x["pickup_window_start"],self.at(180))
        self.assertNotIn("pickup_at",x);self.assertNotIn("booking_id",x);self.assertNotIn("passenger",x)
        self.assertEqual(self.call("rider-b","/requests")[0]["status"],"REQUESTED")
        o=self.bid("driver-a",{"invitation_id":x["invitation_id"]},7200)
        self.assertEqual(o["pricing"]["driver_fare_cents"],7200)
        self.assertEqual(self.plan(a)["recommended"]["certainty"],"OWN_OFFER_PENDING")
        assigned=self.call("rider-b","/requests/"+b["id"]+"/accept",{"offer_id":o["offer_id"]})
        p=self.plan(a)
        self.assertEqual(p["decision"],"KEEP_CONFIRMED")
        self.assertEqual(p["recommended"]["assignment_id"],assigned["id"])
        self.assertEqual(p["recommended"]["projected_driver_payout_cents"],o["pricing"]["driver_payout_cents"])
    def test_partial_corridor_and_same_physical_distance(self):
        a=self.anchor();self.create("rider-b","FROM_AIRPORT",190,"Clear Lake")
        x=self.plan(a)["recommended"]
        self.assertEqual(x["kind"],"PARTIAL_RETURN")
        self.assertEqual(x["paid_miles10"],430)
        self.assertEqual(x["empty_miles10"],280)
        self.assertEqual(x["physical_miles10"],710)
        self.assertEqual(x["empty_miles_converted10"],430)
    def test_no_unverified_partial_or_cross_airport(self):
        a=self.anchor()
        self.create("rider-b","FROM_AIRPORT",190,"Katy")
        self.create("rider-b","FROM_AIRPORT",190,"Galveston","HOU")
        self.assertEqual(self.plan(a)["decision"],"LEAVE_IF_NO_MATCH")
    def test_houston_hobby_full_route(self):
        a=self.anchor("Katy","HOU");self.create("rider-b","FROM_AIRPORT",180,"Katy","HOU")
        x=self.plan(a)["recommended"]
        self.assertEqual(x["kind"],"FULL_RETURN");self.assertEqual(x["paid_miles10"],410)
    def test_whole_coarse_window_must_fit(self):
        a=self.anchor();self.create("rider-b","FROM_AIRPORT",190)
        self.assertEqual(self.plan(a,max_wait_min=60)["decision"],"LEAVE_IF_NO_MATCH")
        self.assertEqual(self.plan(a,deadline=self.at(290))["decision"],"LEAVE_IF_NO_MATCH")
        self.assertEqual(self.plan(a,min_incremental_value_cents=100000)["decision"],"LEAVE_IF_NO_MATCH")
    def test_commitment_wins_even_if_low_value_and_window_not_fit(self):
        a=self.anchor();b=self.create("rider-b","FROM_AIRPORT",190)
        self.assign(b,rider="rider-b",fare=600)
        self.assertEqual(self.plan(a,time_value_cents_per_hour=30000)["decision"],"KEEP_CONFIRMED")
        self.assertEqual(self.plan(a,max_wait_min=0)["decision"],"COMMITMENT_REVIEW")
        self.assertEqual(self.call("rider-b","/requests")[0]["status"],"ASSIGNED")
    def test_no_other_driver_inventory(self):
        a=self.anchor();b=self.create("rider-b","FROM_AIRPORT",190)
        self.assign(b,"driver-b","rider-b")
        self.assertEqual(self.plan(a)["decision"],"LEAVE_IF_NO_MATCH")
    def test_invitation_expired_and_no_other_prices_seen(self):
        a=self.anchor();self.create("rider-b","FROM_AIRPORT",190)
        inv=self.invite("driver-b","Galveston","FROM_AIRPORT")
        self.bid("driver-b",inv,inv["max_fare_cents"])  # another driver's highest allowed price stays private
        self.assertEqual(self.plan(a)["recommended"]["projected_driver_fare_cents"],8500)   # #115: fare tried out; payout is net of the fee
        self.now+=timedelta(minutes=11)
        self.assertEqual(self.plan(a)["decision"],"LEAVE_IF_NO_MATCH")
    def test_hold_and_eligibility(self):
        a=self.anchor();self.create("rider-b","FROM_AIRPORT",190)
        inv=self.invite("driver-a","Galveston","FROM_AIRPORT")
        self.bid("driver-a",inv,100)
        self.assertEqual(self.plan(a)["decision"],"LEAVE_IF_NO_MATCH")
        self.market._profiles["driver-a"]["safety_hold"]=True
        self.bad(409,lambda:self.plan(a))
    def test_pickup_delay_invalidates_plan_until_ack(self):
        a=self.anchor();self.create("rider-b","FROM_AIRPORT",190)
        self.assertEqual(self.plan(a)["decision"],"CONSIDER_RETURN_OFFER")
        self.call("rider-a","/requests/"+a["id"]+"/pickup",dict(request_id=self.token(),
                  expected_version=a["version"],observed_at=self.at(0),ready_at=self.at(105)))
        self.bad(409,lambda:self.plan(a))
    def test_later_commitment_blocks_worst_case_return(self):
        a=self.anchor()
        self.create("rider-b","FROM_AIRPORT",190)
        later=self.create("rider-a","TO_AIRPORT",330)
        # Pick the later outbound offer explicitly; original anchor invite is closed.
        self.assign(later)
        self.assertEqual(self.plan(a)["decision"],"LEAVE_IF_NO_MATCH")
        self.assertEqual(len(self.call("driver-a","/assignments")),2)
    def test_replacement_is_locked_not_hypothetical_price(self):
        a=self.anchor()
        b=self.create("rider-b","FROM_AIRPORT",190)
        assigned=self.assign(b,"driver-b","rider-b",fare=6500)
        self.call("driver-b","/requests/"+b["id"]+"/release",dict(request_id=self.token(),
                  expected_version=assigned["version"],reason="VEHICLE_ISSUE"))
        x=self.plan(a)["recommended"]
        self.assertEqual(x["certainty"],"REPLACEMENT_INVITATION")
        self.assertEqual(x["projected_driver_payout_cents"],self.call("rider-b","/requests")[0]["locked_pricing"]["driver_payout_cents"])
        self.assertEqual(self.call("rider-b","/requests")[0]["status"],"RECOVERY_PENDING")
    def test_impossible_deadline_is_not_a_departure_recommendation(self):
        a=self.anchor()
        p=self.plan(a,deadline=self.at(200))
        self.assertEqual(p["decision"],"DEADLINE_UNREACHABLE")
        self.assertIsNone(p["recommended"])
    def test_role_scope_and_bad_inputs(self):
        a=self.anchor()
        self.bad(404,lambda:self.plan(a,actor="driver-b"));self.bad(404,lambda:self.plan(a,actor="rider-a"))
        self.bad(403,lambda:self.plan(a,actor="driver-unverified"))
        self.bad(400,lambda:self.plan(a,max_wait_min=True))
        self.bad(400,lambda:self.plan(a,destination="Other"))
    def test_completed_anchor_needs_presence_confirmation(self):
        a=self.anchor()
        self.now+=timedelta(minutes=60)
        a=self.call("driver-a","/assignments")[0]
        for stage in ("EN_ROUTE","ARRIVED"):
            a=self.call("driver-a","/assignments")[0]
            self.call("driver-a","/requests/"+a["id"]+"/driver-stage",dict(request_id=self.token(),expected_version=a["version"],stage=stage))
        a=self.call("driver-a","/assignments")[0]
        pin=self.call("rider-a","/requests/"+a["id"]+"/issue-pin",dict(request_id=self.token(),expected_version=a["version"],identity_matched=True))["pin"]
        a=self.call("driver-a","/assignments")[0]
        self.call("driver-a","/requests/"+a["id"]+"/start",dict(request_id=self.token(),expected_version=a["version"],pin=pin))
        self.now+=timedelta(minutes=90)
        a=self.call("driver-a","/assignments")[0]
        self.call("driver-a","/requests/"+a["id"]+"/complete",dict(request_id=self.token(),expected_version=a["version"]))
        self.bad(409,lambda:self.plan(a))
        self.assertEqual(self.plan(a,at_airport_if_completed=True)["decision"],"LEAVE_IF_NO_MATCH")
        self.now+=timedelta(minutes=31)
        self.bad(409,lambda:self.plan(a,at_airport_if_completed=True))


    def road_matrix(self, *, unavailable=False, detour=False, slow_outbound=False):
        from backend.return_routing import Matrix
        legs={("Katy","IAH"):(450,120 if slow_outbound else 60),("IAH","Katy"):(450,60),
              ("IAH","West Houston"):(330,45),("West Houston","Katy"):(400 if detour else 130,70 if detour else 20),
              ("IAH","IAH"):(0,0),("Katy","Katy"):(0,0),("West Houston","West Houston"):(0,0)}
        if unavailable:legs.pop(("IAH","Katy"))
        return Matrix("OSRM_LOCAL_MATRIX",legs,"Synthetic OSRM fixture")

    def test_road_matrix_enables_partial_return_beyond_fixed_corridor(self):
        a=self.anchor("Katy");self.create("rider-b","FROM_AIRPORT",190,"West Houston")
        self.assertEqual(self.plan(a)["decision"],"LEAVE_IF_NO_MATCH")
        p=self.market.return_plan("driver-a",self.body(a),matrix=self.road_matrix())
        self.assertEqual(p["decision"],"CONSIDER_RETURN_OFFER")
        x=p["recommended"]
        self.assertEqual((x["kind"],x["paid_miles10"],x["empty_miles10"],x["additional_physical_miles10"]),("PARTIAL_RETURN",330,130,10))
        self.assertEqual(p["routing_source"],"OSRM_LOCAL_MATRIX")
        self.assertEqual(x["incremental_headroom_cents"],x["projected_driver_payout_cents"]-x["incremental_target_payout_cents"])
        self.assertGreaterEqual(x["standalone_time_valued_cost_cents"],x["projected_vehicle_cost_cents"])
        self.assertEqual(x["incremental_value_cents"],x["incremental_headroom_cents"]+1)
        self.assertFalse(p["bookable"])
        self.assertNotIn("passenger",x)

    def test_matrix_detour_rejected_and_unreachable_not_guessed(self):
        a=self.anchor("Katy");self.create("rider-b","FROM_AIRPORT",190,"West Houston")
        p=self.market.return_plan("driver-a",self.body(a),matrix=self.road_matrix(detour=True))
        self.assertEqual(p["decision"],"LEAVE_IF_NO_MATCH")
        p=self.market.return_plan("driver-a",self.body(a),matrix=self.road_matrix(unavailable=True))
        self.assertEqual(p["decision"],"ROUTE_UNAVAILABLE")
        self.assertIsNone(p["recommended"])

    def test_road_duration_protects_pickup_and_existing_commitment(self):
        a=self.anchor("Katy")
        b=self.create("rider-b","FROM_AIRPORT",190,"West Houston")
        self.assign(b,rider="rider-b")
        p=self.market.return_plan("driver-a",self.body(a),matrix=self.road_matrix(slow_outbound=True))
        self.assertEqual(p["decision"],"COMMITMENT_REVIEW")
        self.assertIsNone(p["recommended"])
        self.assertEqual(self.call("rider-b","/requests")[0]["status"],"ASSIGNED")

    def test_confirmed_detour_not_financially_rejected(self):
        a=self.anchor("Katy")
        b=self.create("rider-b","FROM_AIRPORT",190,"West Houston")
        self.assign(b,rider="rider-b")
        p=self.market.return_plan("driver-a",self.body(a),matrix=self.road_matrix(detour=True))
        self.assertEqual(p["decision"],"KEEP_CONFIRMED")
        self.assertEqual(p["recommended"]["assignment_id"],b["id"])

if __name__=="__main__":unittest.main()
