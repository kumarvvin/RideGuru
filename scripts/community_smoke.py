# SPDX-License-Identifier: AGPL-3.0-only
"""End-to-end HTTP smoke test against a fresh local synthetic server; no remote calls."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import tempfile
import urllib.request
from urllib.error import HTTPError
from datetime import datetime,timedelta,timezone

ROOT=Path(__file__).resolve().parents[1]
def main():
    with socket.socket() as s:
        s.bind(("127.0.0.1",0)); port=s.getsockname()[1]
    temp=tempfile.TemporaryDirectory()
    proc=subprocess.Popen([sys.executable,"community_local.py"],cwd=ROOT,
                          env={**os.environ,"AERO_COMMUNITY_PORT":str(port),"AERO_COMMUNITY_TICK_SECONDS":"0","AERO_COMMUNITY_DB":str(Path(temp.name)/"smoke.sqlite3")},stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    base=f"http://127.0.0.1:{port}"
    def call(actor,path,body=None,expected=200):
        r=urllib.request.Request(base+path,data=json.dumps(body).encode() if body is not None else None,
                                 headers={"X-Demo-Actor":actor,"Content-Type":"application/json"})
        try:
            with urllib.request.urlopen(r,timeout=2) as resp: status,value=resp.status,json.load(resp)
        except HTTPError as e:status,value=e.code,json.load(e)
        assert status==expected,(path,status,value)
        return value
    try:
        for _ in range(30):
            try: call("","/health");break
            except OSError:time.sleep(.1)
        else:raise RuntimeError("Server failed to start")
        with urllib.request.urlopen(base+"/",timeout=2) as r:
            assert b"Community marketplace" in r.read()
        ride=call("rider-a","/requests",dict(request_id="smoke-ride-1",airport="IAH",zone="Katy",direction="TO_AIRPORT",
               pickup_at=(datetime.now(timezone.utc)+timedelta(hours=2)).isoformat(),vehicle="SEDAN",seats=2,bags=2),201)
        assert call("driver-unverified","/invitations")==[]
        i=call("driver-a","/invitations")[0]
        assert "pickup_at" not in i and "passenger" not in i
        offer=call("driver-a","/invitations/"+i["invitation_id"]+"/bid",
                   {"request_id":"smoke-bid-1","driver_fare_cents":100},201)
        assert offer["status"]=="REVIEW_REQUIRED"
        rid=ride["id"];oid=offer["offer_id"]
        assert call("rider-a","/requests/"+rid+"/offers")==[]
        call("rider-a","/requests/"+rid+"/accept",{"offer_id":oid},409)
        assert call("reviewer","/reviews")[0]["offer_id"]==oid
        call("reviewer","/reviews/"+oid+"/decision",{"decision":"APPROVE","reason":"Synthetic test verified"})
        accepted=call("rider-a","/requests/"+rid+"/accept",{"offer_id":oid})
        assert accepted["status"]=="ASSIGNED"
        assert accepted["locked_pricing"]["commission_cents"]==0
        price=accepted["locked_pricing"]
        # Paid in the app by default: the app keeps 5% of the rider's total for card costs.
        assert price["driver_fare_cents"]==100 and price["collection"]=="IN_APP"
        assert price["driver_payout_cents"]==100-price["app_fee_cents"]
        assert call("driver-a","/assignments")[0]["id"]==rid
        assert call("driver-b","/assignments")==[]
        # Independent second ride with regular fare for replacement. Original anomalous
        # $1 fare cannot be reused by another driver without separate review.
        ride2=call("rider-b","/requests",dict(request_id="smoke-ride-2",airport="IAH",zone="Katy",direction="FROM_AIRPORT",
               pickup_at=(datetime.now(timezone.utc)+timedelta(hours=5)).isoformat(),vehicle="SEDAN",seats=2,bags=2),201)
        i2=call("driver-a","/invitations")[0]
        o2=call("driver-a","/invitations/"+i2["invitation_id"]+"/bid",{"request_id":"smoke-bid-2","driver_fare_cents":7500},201)
        a2=call("rider-b","/requests/"+ride2["id"]+"/accept",{"offer_id":o2["offer_id"]})
        r2=call("driver-a","/requests/"+ride2["id"]+"/release",{"request_id":"smoke-release-2","expected_version":a2["version"],"reason":"VEHICLE_ISSUE"})
        assert r2["status"]=="RECOVERY_PENDING"
        backup=call("driver-b","/invitations")[0]
        assert backup["replacement_driver_fare_cents"]==7500
        replaced=call("driver-b","/invitations/"+backup["invitation_id"]+"/replacement",{"request_id":"smoke-replace-2","expected_version":backup["expected_version"],"driver_fare_cents":7500})
        assert replaced["status"]=="ASSIGNED"
        current=call("rider-b","/requests")[0]
        assert current["driver"]=="driver-b" and current["locked_pricing"]==a2["locked_pricing"]
        assert len(call("driver-a","/assignments"))==1
        # Actual scoped complementary return invitation; this calculation does not book.
        anchor=call("driver-a","/return-anchors")[0]
        ready=datetime.fromisoformat(anchor["estimated_airport_arrival"])+timedelta(minutes=20)
        next_hour=(ready+timedelta(hours=1)).replace(minute=0,second=0,microsecond=0)
        r3=call("rider-b","/requests",dict(request_id="smoke-ride-return",airport="IAH",zone="Katy",direction="FROM_AIRPORT",
               pickup_at=(next_hour+timedelta(minutes=5)).isoformat(),vehicle="SEDAN",seats=2,bags=2),201)
        plan=call("driver-a","/return-plan",dict(anchor_id=anchor["id"],destination="Katy",
                 deadline=(ready+timedelta(hours=6)).isoformat(),max_wait_min=180,vehicle_cost_cents_per_mile=45,
                 time_value_cents_per_hour=1000,min_incremental_value_cents=0,hypothetical_driver_fare_cents=7500,
                 at_airport_if_completed=False))
        assert plan["decision"]=="CONSIDER_RETURN_OFFER",plan
        assert plan["recommended"]["empty_miles10"]==0 and plan["recommended"]["certainty"]=="HYPOTHETICAL_FARE"
        assert not plan["bookable"] and "pickup_at" not in plan["recommended"]
        assert any(r["id"]==r3["id"] and r["status"]=="REQUESTED" for r in call("rider-b","/requests"))
        before=call("reviewer","/ops-status")
        assert before["outbox_pending"]>0
        cycle=call("reviewer","/dispatch-cycle",{})
        assert cycle["outbox_delivered"]>0 and cycle["outbox_pending"]==0
        proc.terminate();proc.wait(timeout=5)
        proc=subprocess.Popen([sys.executable,"community_local.py"],cwd=ROOT,
                              env={**os.environ,"AERO_COMMUNITY_PORT":str(port),"AERO_COMMUNITY_TICK_SECONDS":"0","AERO_COMMUNITY_DB":str(Path(temp.name)/"smoke.sqlite3")},stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        for _ in range(30):
            try: call("","/health");break
            except OSError:time.sleep(.1)
        else:raise RuntimeError("Restart failed")
        assert any(r["id"]==rid and r["status"]=="ASSIGNED" for r in call("rider-a","/requests"))
        assert call("reviewer","/ops-status")["outbox_delivered"]==cycle["outbox_delivered"]
        print("PASS: HTTP booking, privacy, safety review, replacement, return advisory, durable restart and outbox")
    finally:
        proc.terminate();proc.wait(timeout=5)
        temp.cleanup()
if __name__=="__main__":main()
