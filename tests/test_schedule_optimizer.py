# SPDX-License-Identifier: AGPL-3.0-only
import importlib.util
import os
import unittest
from dataclasses import replace
from datetime import timedelta
from unittest.mock import patch
from backend.schedule_optimizer import SchedulePolicy, Task, solve_schedule, best_existing_option, plan_multi
from backend.return_routing import Matrix, modeled
import test_community_return as return_tests

A, B = "IAH", "Downtown"
ROADS = Matrix("OSRM_LOCAL_MATRIX", {(A,B):(220,35),(B,A):(220,35)}, "synthetic fixture")
POLICY = SchedulePolicy(0,720,4,"SEDAN",4,(4,4,3,2))
PARAMS = dict(policy=POLICY, origin=A, destination=A, horizon=360, max_wait=120,
              cost_rate=45, time_rate=1000, matrix=ROADS)
FIRST = Task("a",A,B,0,0,35,220,5000,1,1,"SEDAN")
SECOND = Task("b",B,A,90,110,35,220,6500,1,1,"SEDAN")
CLASH = Task("c",B,A,45,70,35,220,20000,1,1,"SEDAN")
HAS_SOLVER = importlib.util.find_spec("ortools") is not None


def solve(tasks, **kwargs):
    return solve_schedule(tasks=tasks, **{**PARAMS,**kwargs})


class SafetyTests(unittest.TestCase):
    def test_model_requires_road_evidence(self):
        self.assertEqual(solve([FIRST],matrix=modeled())["status"],"ROUTE_UNAVAILABLE")
    def test_invalid_policy_and_vehicle_capacity(self):
        self.assertEqual(solve([FIRST],policy=None)["status"],"POLICY_OR_INPUT_UNAVAILABLE")
        self.assertEqual(solve([replace(FIRST,seats=5)])["status"],"CANDIDATE_REVIEW")
        self.assertEqual(solve([replace(FIRST,seats=4,bags=3)])["status"],"CANDIDATE_REVIEW")
        self.assertEqual(solve([replace(FIRST,duration=1)])["status"],"CANDIDATE_REVIEW")
    def test_duplicate_and_bound(self):
        self.assertEqual(solve([FIRST,FIRST])["status"],"CANDIDATE_REVIEW")
        self.assertEqual(solve([FIRST]*33)["status"],"BOUNDED_FALLBACK")
    def test_missing_dependency_fallback(self):
        with patch.dict("sys.modules",{"ortools.sat.python":None}):
            self.assertEqual(solve([FIRST])["status"],"DEPENDENCY_UNAVAILABLE")
    def test_solver_failure(self):
        self.assertEqual(solve([FIRST],cp=object())["status"],"SOLVER_FALLBACK")
    def test_existing_advisory_preserves_confirmed(self):
        self.assertEqual(best_existing_option([],{"certainty":"CONFIRMED"})["status"],"KEEP_CONFIRMED")


@unittest.skipUnless(HAS_SOLVER,"install optional requirements-ortools.txt")
class SolverTests(unittest.TestCase):
    def test_two_rides_and_conflict(self):
        result=solve([FIRST,SECOND,CLASH])
        self.assertEqual(result["status"],"OPTIMAL")
        # More expensive clash is itself reachable from IAH, but cannot follow a.
        # Lock a to prove it cannot be displaced by the conflicting invitation.
        result=solve([replace(FIRST,fixed=True),SECOND,CLASH])
        self.assertEqual(result["selected"],["a","b"])
        self.assertEqual(result["confirmed"],["a"])
        self.assertEqual(result["projected_payout_cents"],11500)
        self.assertEqual(result["projected_vehicle_cost_cents"],1980)
        self.assertEqual(result["elapsed_min"],165)
        self.assertEqual(result["projected_value_cents"],6770)
    def test_fixed_conflicts_never_dropped(self):
        self.assertEqual(solve([replace(FIRST,fixed=True),replace(CLASH,fixed=True,latest=45)])["status"],"COMMITMENT_REVIEW")
    def test_daily_cap_and_wait(self):
        self.assertEqual(len(solve([FIRST,SECOND],policy=replace(POLICY,max_new_rides=1))["selected"]),1)
        self.assertEqual(solve([FIRST,SECOND],policy=replace(POLICY,max_new_rides=0))["selected"],[])
        self.assertNotIn("b",solve([FIRST,SECOND],max_wait=20)["selected"])
    def test_route_unavailable(self):
        m=Matrix("OSRM_LOCAL_MATRIX",{(A,B):(220,35)},"fixture")
        self.assertEqual(solve([SECOND],matrix=m)["status"],"CANDIDATE_REVIEW")
    def test_timeout_does_not_return_partial_path(self):
        from ortools.sat.python import cp_model
        class TimeoutSolver:
            parameters=type("Parameters",(),{})()
            def solve(self, model):
                return cp_model.UNKNOWN
        with patch.object(cp_model,"CpSolver",TimeoutSolver):
            result=solve([FIRST,SECOND])
        self.assertEqual(result["status"],"SOLVER_FALLBACK")
        self.assertNotIn("selected",result)
    def test_negative_margin_not_recommended(self):
        self.assertEqual(solve([replace(FIRST,payout_cents=1)])["selected"],[])
    def test_baseline_tie(self):
        option=dict(kind="FULL_RETURN",feasible=True,certainty="HYPOTHETICAL_FARE",
                    incremental_value_cents=100,empty_miles_converted10=220,total_return_minutes=60)
        self.assertEqual(best_existing_option([option,{**option,"invitation_id":"other"}],option)["status"],"BASELINE_MATCH")
    def test_api_opt_in_additive_no_mutation(self):
        fixture=return_tests.ReturnTests()
        fixture.setUp()
        anchor=fixture.anchor()
        fixture.create("rider-b","FROM_AIRPORT",190)
        with patch.dict(os.environ,{"RIDEGURU_ORTOOLS_ADVISORY":"0"}):
            original=fixture.plan(anchor)
        with patch.dict(os.environ,{"RIDEGURU_ORTOOLS_ADVISORY":"1"}):
            result=fixture.plan(anchor)
        advisory=result.pop("solver_advisory")
        self.assertEqual(original,result)
        self.assertEqual(advisory["status"],"BASELINE_MATCH")
        self.assertEqual(advisory["multi_schedule"]["status"],"TRUSTED_POLICY_REQUIRED")
        self.assertEqual(fixture.call("rider-b","/requests")[0]["status"],"REQUESTED")
    def test_existing_driver_safety_gate_still_enforced(self):
        from backend.app import Problem
        fixture=return_tests.ReturnTests(); fixture.setUp()
        anchor=fixture.anchor()
        fixture.market._profiles["driver-a"]["safety_hold"]=True
        with patch.dict(os.environ,{"RIDEGURU_ORTOOLS_ADVISORY":"1"}):
            with self.assertRaises(Problem) as caught:
                fixture.plan(anchor)
        self.assertEqual(caught.exception.status,409)
    def test_coarse_window_expired_and_unknown_commitment(self):
        fixture=return_tests.ReturnTests(); fixture.setUp()
        anchor={"id":"anchor","airport":A,"vehicle":"SEDAN"}
        raw=dict(id="ride",direction="FROM_AIRPORT",airport=A,zone=B,vehicle="SEDAN",
                 duration_min=35,distance_miles10=220,seats=1,bags=1,status="REQUESTED",
                 pickup_at=fixture.at(65))
        offer=dict(ride=raw,certainty="HYPOTHETICAL_FARE",invitation_id="invite",expires_at=fixture.at(-1),payout=10000)
        args=dict(candidates=[offer],itinerary=[],anchor=anchor,now=fixture.now,ready=fixture.now,
                  deadline=fixture.now+timedelta(minutes=360),destination=A,policy=POLICY,matrix=ROADS,
                  max_wait=120,cost_rate=45,time_rate=1000)
        self.assertEqual(plan_multi(**args)["selected"],[])
        offer["expires_at"]=fixture.at(10)
        result=plan_multi(**args)
        self.assertEqual(result["selected"],["invite"])
        self.assertNotIn("pickup_at",result)
        self.assertEqual(plan_multi(**{**args,"itinerary":[{**raw,"status":"ASSIGNED"}]})["status"],"COMMITMENT_REVIEW")

if __name__=="__main__":
    unittest.main()
