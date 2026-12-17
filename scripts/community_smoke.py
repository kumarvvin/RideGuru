# SPDX-License-Identifier: AGPL-3.0-only
"""End-to-end HTTP smoke test against a fresh local synthetic server; no remote calls."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import urllib.request
from urllib.error import HTTPError
from datetime import datetime,timedelta,timezone

ROOT=Path(__file__).resolve().parents[1]
def main():
    with socket.socket() as s:
        s.bind(("127.0.0.1",0)); port=s.getsockname()[1]
    proc=subprocess.Popen([sys.executable,"community_local.py"],cwd=ROOT,
                          env={**os.environ,"AERO_COMMUNITY_PORT":str(port)},stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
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
        assert accepted["locked_pricing"]["driver_payout_cents"]==100
        assert call("driver-a","/assignments")[0]["id"]==rid
        assert call("driver-b","/assignments")==[]
        print("PASS: local HTTP health, HTML, request, scoped invite, $1 review hold, approval, assignment, payout, access control")
    finally:
        proc.terminate();proc.wait(timeout=5)
if __name__=="__main__":main()
