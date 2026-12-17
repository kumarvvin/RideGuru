# SPDX-License-Identifier: AGPL-3.0-only
"""Actual loopback HTTP journey smoke, with isolated DB and no external services."""
from datetime import datetime,timedelta,timezone
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError
from urllib.request import Request,urlopen

ROOT=Path(__file__).resolve().parents[1]

def main():
    with tempfile.TemporaryDirectory() as tmp:
        with socket.socket() as s:
            s.bind(("127.0.0.1",0));port=s.getsockname()[1]
        env={**os.environ,"AERO_COMMUNITY_PORT":str(port),"AERO_COMMUNITY_TICK_SECONDS":"0",
             "AERO_COMMUNITY_DB":str(Path(tmp)/"journey.sqlite3")}
        server=subprocess.Popen([sys.executable,"community_local.py"],cwd=ROOT,env=env,
                                stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        base=f"http://127.0.0.1:{port}"
        n=0
        def call(actor,path,body=None,expected=200):
            req=Request(base+path,data=json.dumps(body).encode() if body is not None else None,
                        headers={"X-Demo-Actor":actor,"Content-Type":"application/json"})
            try:
                with urlopen(req,timeout=3) as response:status,value=response.status,json.load(response)
            except HTTPError as error:status,value=error.code,json.load(error)
            assert status==expected,(path,status,value)
            return value
        def wait_server():
            for _ in range(30):
                try:call("","/health");return
                except OSError:time.sleep(.1)
            raise RuntimeError("Local HTTP server failed to start")
        def token():
            nonlocal n
            n+=1;return f"journey-{n:06d}"
        try:
            wait_server()
            pickup=datetime.now(timezone.utc)+timedelta(seconds=4)
            ride=call("rider-a","/requests",{"request_id":token(),"airport":"IAH","zone":"Katy","direction":"FROM_AIRPORT",
                "pickup_at":pickup.isoformat(),"vehicle":"SEDAN","seats":2,"bags":2},201)
            rid=ride["id"];route=f"/requests/{rid}/"
            inv=call("driver-a","/invitations")[0]
            bid=call("driver-a","/invitations/"+inv["invitation_id"]+"/bid",{"request_id":token(),"driver_fare_cents":7500},201)
            call("rider-a",route+"accept",{"offer_id":bid["offer_id"]})
            def action(actor,action,expected=200,**extra):
                current=call("rider-a","/requests")[0]
                return call(actor,route+action,{"request_id":token(),"expected_version":current["version"],**extra},expected)
            action("rider-a","rider-stage",stage="IMMIGRATION")
            assert call("driver-a","/assignments")[0]["passenger_stage"]=="IMMIGRATION"
            assert "passenger_stage" not in call("reviewer","/recovery-desk")[0]
            action("driver-a","driver-stage",stage="EN_ROUTE")
            action("driver-a","driver-stage",stage="ARRIVED")
            action("rider-a","issue-pin",expected=409,identity_matched=False)
            case=call("rider-a",route+"safety-report",{"request_id":token(),"category":"IDENTITY_MISMATCH"},201)
            assert call("driver-a","/safety-cases")==[]
            action("rider-a","issue-pin",expected=409,identity_matched=True)
            path="/safety-cases/"+case["id"]+"/decision"
            call("reviewer",path,{"request_id":token(),"expected_version":1,"decision":"ACKNOWLEDGE","reason":"REVIEW_IN_PROGRESS"})
            call("reviewer",path,{"request_id":token(),"expected_version":2,"decision":"RESOLVE","reason":"SYNTHETIC_CHECK_COMPLETE"})
            # Credential is issued only after incident review and survives server restart.
            new=action("rider-a","issue-pin",identity_matched=True)["pin"]
            assert len(new)==6 and "pin" not in call("driver-a","/assignments")[0]
            server.terminate();server.wait(timeout=5)
            server=subprocess.Popen([sys.executable,"community_local.py"],cwd=ROOT,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            wait_server()
            time.sleep(max(0,(pickup-datetime.now(timezone.utc)).total_seconds()+.1))
            wrong="000000" if new!="000000" else "000001"
            action("driver-a","start",expected=409,pin=wrong)
            assert action("driver-a","start",pin=new)["verification"]=="VERIFIED"
            action("driver-a","complete")
            finished=call("driver-a","/trip-history")
            assert finished[0]["id"]==rid and finished[0]["pin_status"]=="VERIFIED"
            assert not call("driver-b","/trip-history")
            assert call("rider-a","/safety-cases")[0]["status"]=="RESOLVED"
            print("PASS: HTTP readiness privacy, arrival, identity confirmation, PIN, safety case, restart and completed history")
        finally:
            server.terminate();server.wait(timeout=5)

if __name__=="__main__":main()
