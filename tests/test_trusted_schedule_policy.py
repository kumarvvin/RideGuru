# SPDX-License-Identifier: AGPL-3.0-only
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
import importlib.util
import os
import unittest
from unittest.mock import patch

from backend.app import Problem, dt
import test_community_return as return_tests
import test_community_pilot as pilot_tests
from backend.driver_business import DEFAULTS
from backend.pilot_market import PilotMarket
from backend.return_routing import Matrix, modeled
from backend.schedule_optimizer import SchedulePolicy, Task, solve_schedule
from backend.schedule_policy import derive_schedule_policy, MAX_ARCHIVED

A, B = "IAH", "Katy"
MATRIX = Matrix("OSRM_LOCAL_MATRIX", {(A,B):(450,60),(B,A):(450,60),
                (A,A):(0,0),(B,B):(0,0)}, "synthetic zone matrix")
HAS_SOLVER = importlib.util.find_spec("ortools") is not None


def settings(**changes):
    d = {k:v for k,v in DEFAULTS.items() if k not in ("name","version")}
    return {**d,"name":"Synthetic driver business","request_id":"trusted-schedule-1",
            "expected_version":0,**changes}


class PolicyFixture:
    def setUp(self):
        self.fixture=return_tests.ReturnTests()
        self.fixture.setUp()
        self.market=self.fixture.market
        self.market.business("driver-a",settings())
        self.anchor=self.fixture.anchor(B)
        self.ride=self.market._requests[self.anchor["id"]]
        self.ready=dt(self.fixture.at(140))
        self.deadline=dt(self.fixture.at(600))

    def policy(self, **changes):
        args=dict(now=self.fixture.now,ready=self.ready,deadline=self.deadline)
        return derive_schedule_policy(self.market,"driver-a",self.ride,**{**args,**changes})

class PolicyTests(PolicyFixture, unittest.TestCase):
    def test_saved_work_policy_real_vehicle_and_cap(self):
        p=self.policy()
        self.assertEqual(p,SchedulePolicy(0,460,12,"SEDAN",4,(4,4,3,2),15))
        # Existing assignment consumes one of the saved 13 daily rides.
        self.market._businesses["driver-a"]["max_rides_per_day"]=1
        self.assertEqual(self.policy().max_new_rides,0)

    def test_missing_saved_policy_and_offline_fail_closed(self):
        saved=self.market._businesses.pop("driver-a")
        self.assertIsNone(self.policy())
        self.market._businesses["driver-a"]=saved
        self.market._availability["driver-a"]["available"]=False
        self.assertIsNone(self.policy())

    def test_availability_must_cover_whole_horizon(self):
        self.market._availability["driver-a"]["until"]=(self.deadline-timedelta(seconds=1)).isoformat()
        self.assertIsNone(self.policy())

    def test_workday_end_and_cross_day(self):
        row=self.market._businesses["driver-a"]
        row["end"]="15:00" # deadline is 16:00 Houston
        self.assertIsNone(self.policy())
        row["end"]="21:00"
        row["workdays"]=[0]
        self.assertIsNone(self.policy())
        row["workdays"]=list(range(7))
        self.assertIsNone(self.policy(deadline=self.deadline+timedelta(hours=12)))

    def test_calendar_block_intersection(self):
        self.market._blocks["fixture"]={"driver":"driver-a","start":self.fixture.at(200),
                                        "end":self.fixture.at(220)}
        self.assertIsNone(self.policy())
        self.market._blocks["fixture"]["driver"]="driver-b"
        self.assertIsNotNone(self.policy())

    def test_recent_archived_completed_count_and_bound(self):
        past={**self.ride,"id":"archived-1","status":"COMPLETED"}
        with patch.object(self.market,"_archived") as lookup:
            lookup.return_value.rides.return_value=[past]
            self.assertEqual(self.policy().max_new_rides,11)
            lookup.return_value.rides.return_value=[past]*(MAX_ARCHIVED+1)
            self.assertIsNone(self.policy())

    def test_car_hold_or_malformed_occupied_cargo_refuses(self):
        vehicle=self.market._profiles["driver-a"]["vehicle"]
        saved=deepcopy(vehicle)
        vehicle["bags_by_occupied_seats"].pop("4")
        self.assertIsNone(self.policy())
        self.market._profiles["driver-a"]["vehicle"]=saved
        car=self.market._vehicles[self.ride["trip_vehicle"]["vehicle_id"]]
        car["active"]=False
        self.assertIsNone(self.policy())

    def test_expiring_verification_during_horizon(self):
        self.market._profiles["driver-a"]["license_until"]=(self.deadline-timedelta(minutes=1)).isoformat()
        self.assertIsNone(self.policy())

    def test_unknown_route_or_unsupported_shared_obligation(self):
        self.ride["pickup_point"]={"lat":29.7,"lon":-95.4}
        self.assertIsNone(self.policy())
        self.ride.pop("pickup_point")
        other={**self.ride,"id":"fixture-other","sharing":{"group":"fixture-group"},
               "pickup_at":self.fixture.at(300)}
        self.market._requests[other["id"]]=other
        self.assertIsNone(self.policy())


@unittest.skipUnless(HAS_SOLVER,"optional OR-Tools not installed")
class RuntimeSolverTests(PolicyFixture, unittest.TestCase):
    def prepare(self):
        self.fixture.create("rider-b","FROM_AIRPORT",190,B)
        self.fixture.create("rider-b","TO_AIRPORT",370,B)
        return self.fixture.body(self.anchor,deadline=self.fixture.at(600),max_wait_min=180,
                                 time_value_cents_per_hour=0,vehicle_cost_cents_per_mile=10)

    def test_actual_return_workflow_multi_ride_read_only(self):
        body=self.prepare()
        with patch.dict(os.environ,{"RIDEGURU_ORTOOLS_ADVISORY":"0"}):
            original=self.market.return_plan("driver-a",body,matrix=MATRIX)
        before=deepcopy(self.market._requests)
        with patch.dict(os.environ,{"RIDEGURU_ORTOOLS_ADVISORY":"1"}):
            result=self.market.return_plan("driver-a",body,matrix=MATRIX)
        advisory=result.pop("solver_advisory")
        self.assertEqual(original,result)
        multi=advisory["multi_schedule"]
        self.assertEqual(multi["status"],"OPTIMAL")
        self.assertEqual(len(multi["selected"]),2)
        self.assertGreater(multi["projected_value_cents"],original["recommended"]["projected_value_cents"])
        self.assertTrue(all(self.market._invites[i]["driver"]=="driver-a" for i in multi["selected"]))
        self.assertFalse(multi["bookable"])
        self.assertNotIn("pickup_at",multi)
        self.assertEqual(before,self.market._requests)

    def test_authenticated_sqlite_runtime_and_reopen(self):
        f=pilot_tests.PilotTests()
        switch=patch.object(PilotMarket,"BUSINESS",True)
        switch.start()
        self.addCleanup(switch.stop)
        try:
            f.setUp()
            anchor=f.assigned()
            f.post("driver-test","/preference-consent",{"request_id":f.token(),"enabled":True})
            f.post("driver-test","/business",{**settings(),"request_id":f.token()})
            f.register("rider-other","passenger")
            for minutes,direction in ((190,"FROM_AIRPORT"),(370,"TO_AIRPORT")):
                f.post("rider-other","/requests",dict(request_id=f.token(),airport=A,zone=B,
                    direction=direction,pickup_at=(f.now+timedelta(minutes=minutes)).isoformat(),
                    vehicle="SEDAN",seats=2,bags=2),201)
            body=dict(anchor_id=anchor["id"],destination=B,deadline=(f.now+timedelta(minutes=600)).isoformat(),
                      max_wait_min=180,vehicle_cost_cents_per_mile=10,time_value_cents_per_hour=0,
                      min_incremental_value_cents=0,hypothetical_driver_fare_cents=8500,at_airport_if_completed=False)
            class Cache:
                def get(self): return MATRIX
            f.market=f.reopen()
            with patch.dict(os.environ,{"RIDEGURU_ORTOOLS_ADVISORY":"1"}):
                code,res=f.market.pilot_route_plan(f.tokens["driver-test"],body,Cache())
                self.assertEqual(code,200)
                self.assertEqual(res["solver_advisory"]["multi_schedule"]["status"],"OPTIMAL")
                self.assertEqual(len(res["solver_advisory"]["multi_schedule"]["selected"]),2)
                f.bad(404,lambda:f.market.pilot_route_plan(f.tokens["rider-other"],body,Cache()))
            f.market=f.reopen()
            self.assertEqual(f.current(anchor)["status"],"ASSIGNED")
            self.assertEqual({r["status"] for r in f.get("rider-other","/requests")},{"REQUESTED"})
        finally:
            f.doCleanups()

    def test_daily_cap_and_calendar_block_retain_original(self):
        body=self.prepare()
        with patch.dict(os.environ,{"RIDEGURU_ORTOOLS_ADVISORY":"1"}):
            self.market._businesses["driver-a"]["max_rides_per_day"]=2
            result=self.market.return_plan("driver-a",body,matrix=MATRIX)
            self.assertEqual(result["solver_advisory"]["multi_schedule"]["status"],"BASELINE_RETAINED")
            self.market._blocks["fixture"]={"driver":"driver-a","start":self.fixture.at(330),
                                            "end":self.fixture.at(340)}
            result=self.market.return_plan("driver-a",body,matrix=MATRIX)
            self.assertEqual(result["solver_advisory"]["multi_schedule"]["status"],"TRUSTED_POLICY_REQUIRED")

    def test_outside_fare_cap_cannot_enter_multi_advice(self):
        body=self.prepare()
        with patch.dict(os.environ,{"RIDEGURU_ORTOOLS_ADVISORY":"1"}):
            result=self.market.return_plan("driver-a",{**body,"hypothetical_driver_fare_cents":100000},matrix=MATRIX)
        self.assertEqual(result["solver_advisory"]["multi_schedule"]["status"],"BASELINE_RETAINED")

    def test_no_road_matrix_retains_original(self):
        body=self.prepare()
        with patch.dict(os.environ,{"RIDEGURU_ORTOOLS_ADVISORY":"1"}):
            result=self.market.return_plan("driver-a",body,matrix=modeled())
        self.assertEqual(result["solver_advisory"]["multi_schedule"]["status"],"ROUTE_UNAVAILABLE")
        self.assertFalse(result["bookable"])

    def test_http_client_cannot_forge_schedule_policy(self):
        body=self.prepare()
        with self.assertRaises(Problem) as err:
            self.market.return_plan("driver-a",{**body,"schedule_policy":{"max_new_rides":99}},matrix=MATRIX)
        self.assertEqual(err.exception.status,400)

    def test_business_buffer_and_worst_case_wait_are_hard_constraints(self):
        params=dict(origin=A,destination=A,horizon=430,max_wait=180,
                    cost_rate=10,time_rate=0,matrix=MATRIX)
        policy=SchedulePolicy(0,430,2,"SEDAN",4,(4,4,3,2))
        a=Task("a",A,B,20,40,60,450,10000,1,1,"SEDAN")
        b=Task("b",B,A,125,125,60,450,10000,1,1,"SEDAN")
        self.assertEqual(solve_schedule(tasks=[a,b],policy=policy,**params)["selected"],["a","b"])
        self.assertLess(len(solve_schedule(tasks=[a,b],policy=replace(policy,extra_buffer_min=15),**params)["selected"]),2)
        # Worst possible wait after the *earliest* prior pickup exceeds cap,
        # even though the wait measured from the latest pickup fits.
        a=replace(a,earliest=0,latest=60)
        b=replace(b,earliest=145,latest=170)
        self.assertLess(len(solve_schedule(tasks=[a,b],policy=policy,**{**params,"max_wait":60})["selected"]),2)


if __name__ == "__main__":
    unittest.main()
