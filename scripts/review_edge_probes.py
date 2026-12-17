# SPDX-License-Identifier: AGPL-3.0-only
"""Synthetic audit probes. Observations, not acceptance tests; some gaps remain after v0.12.1."""
import sys,json
from datetime import timedelta
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/"tests")]
from test_community_pilot import PilotTests
from backend.app import Problem
from backend.community_market import CommunityMarket,synthetic_profile
from backend.eligibility import evaluate

def scenario(run):
 t=PilotTests();t.setUp()
 try:return run(t)
 finally:t.doCleanups()

def stale(t):
 t.approve()
 # The driver agreed one day only; extend availability to 3 days.
 a=t.get("driver-test","/availability")
 t.post("driver-test","/availability",dict(available=True,until=(t.now+timedelta(days=3)).isoformat(),expected_version=a["version"],request_id=t.token()))
 # Create an eligible booking now, due >24 hours later.
 r=t.request(minutes=24*60+120)
 t.checkout(r,t.bid())
 t.now+=timedelta(hours=25);t.login("rider-test");t.login("driver-test")
 current=t.current(r)
 return {"status":current["status"],"schedule_status":current.get("schedule_status"),"availability_effective":t.get("driver-test","/availability")["effective"],
         "renewal_endpoint": "not implemented (only initial onboarding; existing approved application rejected)"}

def no_show(t):
 r=t.assigned();t.now+=timedelta(hours=1)
 t.action(r,"driver-test","driver-stage",stage="EN_ROUTE")
 t.action(r,"driver-test","driver-stage",stage="ARRIVED")
 t.now+=timedelta(minutes=16)
 t.action(r,"driver-test","no-show",contact_attempted=True)
 r_now=t.current(r)
 def status(fn):
  try:fn();return "OK"
  except Problem as e:return e.status
 return {"no_show":r_now["no_show_reported"],"reissue_pin":status(lambda:t.action(r,"rider-test","issue-pin",identity_matched=True)),
         "reviewer_retry":status(lambda:t.action(r,"review-test","retry")),"status":r_now["status"]}

def default_gap(t):
 t.approve()
 r=t.request(minutes=1440)
 return {"dispatch":r["dispatch_status"],"eligible_invitations":len(t.get("driver-test","/invitations")),"driver_effective":t.get("driver-test","/availability")["effective"]}

def duplicate(t):
 t.approve()
 first=t.request(minutes=120);second=t.request(minutes=120)
 return {"same_details_two_ids":first["id"]!=second["id"],"requests":len(t.get("rider-test","/requests"))}

def safety_other(t):
 r=t.assigned()
 case=t.post("rider-test",f"/requests/{r['id']}/safety-report",dict(request_id=t.token(),category="IDENTITY_MISMATCH"),201)
 next=t.request(minutes=300)
 return {"first_ride_safety_hold":t.current(r)["safety_review_required"],"other_ride_invitation_count":len(t.get("driver-test","/invitations")),"next_ride_dispatch":next["dispatch_status"]}

def fairness(t):
 m=CommunityMarket(lambda:t.now)
 for n in range(10):
  uid=f"driver-{n:02d}"
  m._profiles[uid]=synthetic_profile(t.now)
  m._availability[uid]={"available":True,"until":(t.now+timedelta(days=2)).isoformat(),"version":1}
 r=m.create("rider-a",dict(request_id="review-fairness-01",airport="IAH",zone="Katy",direction="TO_AIRPORT",pickup_at=(t.now+timedelta(hours=4)).isoformat(),vehicle="SEDAN",seats=2,bags=2))
 invited=[]
 for i in range(3):
  if i:t.now+=timedelta(minutes=11);m.dispatch_cycle()
  invited.append(sorted({x["driver"] for x in m._invites.values() if x["active"]}))
 return {"eligible_drivers":len(m._profiles),"rounds":invited,"unique_driver_count":len(set().union(*map(set,invited)))}
for name,r in [("stale",stale),("no_show",no_show),("default_availability_gap",default_gap),("duplicate_fresh_request",duplicate),("safety_case_other_trip",safety_other),("dispatch_rotation",fairness)]:
 try:print(name,json.dumps(scenario(r)))
 except Exception as e:print(name,"ERROR",repr(e));raise
