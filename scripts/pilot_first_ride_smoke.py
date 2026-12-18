# SPDX-License-Identifier: AGPL-3.0-only
"""First ride via actual local HTTP; synthetic accounts and money only."""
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
sys.path.insert(0,str(ROOT))
from backend.community_store import SQLiteMarket
SECRET="synthetic-smoke-password-123"

def main(city=False):
    with tempfile.TemporaryDirectory() as tmp:
        db=Path(tmp)/"pilot.sqlite3"
        SQLiteMarket(db,mode="pilot").bootstrap_reviewer("review-test",SECRET)
        with socket.socket() as s:s.bind(("127.0.0.1",0));port=s.getsockname()[1]
        env={**os.environ,"AERO_PILOT_PORT":str(port),"AERO_PILOT_DB":str(db),"AERO_COMMUNITY_TICK_SECONDS":"0","AERO_PILOT_OSRM_PORT":"","AERO_PILOT_DEVICE_GPS":"0"}
        base=f"http://127.0.0.1:{port}";tokens={};n=0
        def start():return subprocess.Popen([sys.executable,"pilot_local.py"],cwd=ROOT,env=env,stdout=subprocess.DEVNULL)
        def call(who,path,body=None,expected=200,extra=None):
            headers={"Content-Type":"application/json",**(extra or {})}
            if who:headers["Authorization"]="Bearer "+tokens[who]
            req=Request(base+path,data=json.dumps(body).encode() if body is not None else None,headers=headers)
            try:
                with urlopen(req,timeout=5) as response:status,value=response.status,json.load(response)
            except HTTPError as e:status,value=e.code,json.load(e)
            assert status==expected,(path,status,value)
            return value
        def wait_server():
            for _ in range(50):
                try:call(None,"/health");return
                except OSError:time.sleep(.1)
            raise RuntimeError("Pilot HTTP server not ready")
        def rid():
            nonlocal n
            n+=1;return f"pilot-smoke-{n:06}"
        def login(name):
            account=call(None,"/auth/login",{"username":name,"password":SECRET})
            tokens[name]=account["token"]
        server=start()
        try:
            wait_server()
            with urlopen(base+"/",timeout=5) as res:assert b'data-pilot="true"' in res.read()
            call(None,"/requests",expected=401)
            call(None,"/requests",expected=403,extra={"X-Demo-Actor":"rider-a"})
            for name,role in [("rider-test","passenger"),("driver-test","driver")]:
                call(None,"/auth/register",{"username":name,"password":SECRET,"role":role},201);login(name)
            login("review-test")
            onboarding=call("driver-test","/onboarding",{"request_id":rid(),"fixture":"VALID_TEST_DOCUMENTS","vehicle":"XL","child_seats":1,"wheelchair_accessible":True},201)
            call("review-test",f"/onboarding/{onboarding['driver_id']}/decision",{"request_id":rid(),"expected_version":onboarding["version"],"decision":"APPROVE","reason":"SYNTHETIC_DOCUMENT_CHECKED"})
            availability=call("driver-test","/availability")
            call("driver-test","/availability",{"request_id":rid(),"expected_version":availability["version"],"available":True,"until":(datetime.now(timezone.utc)+timedelta(hours=2)).isoformat()})
            pickup=datetime.now(timezone.utc)+timedelta(seconds=5)
            points = ("v1-katy-1","v1-downtown-0") if city else ("v1-iah-1","v1-katy-0")
            command = {"request_id":rid(),"origin_id":points[0],"destination_id":points[1],
                       "pickup_at":pickup.isoformat(),"return_at":None,"vehicle":"XL","seats":2,"bags":2,
                       "experience":{"stops":[{"kind":"FOOD","minutes":10}],"child_seats":1,
                                     "wheelchair_accessible":True,"preferred_driver_id":None,"preferred_policy":"ANY"}}
            trip=call("rider-test","/itineraries",command,201)
            assert call("rider-test","/itineraries",command)==trip
            ride=call("rider-test","/requests")[0]
            assert trip["ride_ids"]==[ride["id"]] and ride["trip_points"]["origin_id"]==points[0]
            route=f"/requests/{ride['id']}/"
            inv=call("driver-test","/invitations")[0]
            assert "trip_points" not in inv and "origin_id" not in inv
            assert inv["stops"]==[{"kind":"FOOD","minutes":10}] and inv["duration_min"]==(84 if city else 80)
            bid=call("driver-test",f"/invitations/{inv['invitation_id']}/bid",{"request_id":rid(),"driver_fare_cents":7500},201)
            call("rider-test",route+"checkout",{"request_id":rid(),"offer_id":bid["offer_id"],"scenario":"DECLINE_TEST"},402)
            call("rider-test",route+"checkout",{"request_id":rid(),"offer_id":bid["offer_id"],"scenario":"APPROVE_TEST"})
            assert call("driver-test","/assignments")[0]["trip_points"]==ride["trip_points"]
            assert call("rider-test",route+"route-preview")["source"]=="MODELED_CORRIDOR"
            call("driver-test",route+"location-consent",{"share":True})
            call("driver-test",route+"location",{"lat":29.1,"lon":-95.1,"accuracy_m":5,"observed_at":datetime.now(timezone.utc).isoformat(),"source":"SIMULATOR"})
            assert call("rider-test",route+"location")["peer_status"]=="FRESH"
            call("review-test",route+"location",expected=404)
            version=call("rider-test","/requests")[0]["version"]
            point={"lat":29.123456,"lon":-95.212345,"accuracy_m":12,"source":"SIMULATOR",
                   "observed_at":datetime.now(timezone.utc).isoformat(),"expected_version":version,"share":True}
            for change,code in [({"expected_version":version+1},409),({"share":False},400),({"source":"DEVICE_TEST"},403)]:
                call("rider-test",route+"location-snapshot",{**point,**change},code)
            assert not call("rider-test",route+"location")["sharing"]
            call("rider-test",route+"location-snapshot",point)
            peer=call("driver-test",route+"location")
            assert peer["peer_location"]["lat"]==point["lat"] and 0<peer["fresh_for_ms"]<=30000
            assert b"29.123456" not in db.read_bytes()
            call("rider-test",route+"location-consent",{"share":False})
            assert call("driver-test",route+"location")["peer_location"] is None
            def action(name,kind,expected=200,**extra):
                current=call("rider-test","/requests")[0]
                return call(name,route+kind,{"request_id":rid(),"expected_version":current["version"],**extra},expected)
            if city:
                assert inv["destination_zone"]=="Downtown" and inv["airport"] is None
                assert call("driver-test","/return-anchors")==[]
                preview=call("rider-test",route+"route-preview")
                assert (preview["origin"],preview["destination"])==("Katy","Downtown")
                action("rider-test","flight-plan",expected=400,flight_ref="TEST-208",scheduled_at=pickup.isoformat(),buffer_minutes=90)
                action("rider-test","rider-stage",expected=400,stage="BAGGAGE_CLAIM")
                action("rider-test","rider-stage",stage="WALKING_TO_PICKUP")
            else:
                # Synthetic diversion requires an explicit passenger decision and
                # cannot change confirmed pickup or cancel the authorization.
                action("rider-test","flight-plan",flight_ref="TEST-208",scheduled_at=(pickup-timedelta(minutes=45)).isoformat(),buffer_minutes=45)
                plan=call("rider-test","/flight-plans")[0]
                action("review-test","flight-observation",flight_ref=plan["flight_ref"],airport=plan["airport"],
                    scheduled_at=plan["scheduled_at"],generation=plan["generation"],observed_at=datetime.now(timezone.utc).isoformat(),status="DIVERTED",estimated_at=None)
                assert call("rider-test","/requests")[0]["pickup_at"]==pickup.isoformat()
                assert call("rider-test",route+"payment")["state"]=="AUTHORIZED"
                notice=next(n for n in call("rider-test","/notifications") if n["kind"]=="FLIGHT_REVIEW_REQUIRED")
                call("driver-test","/notifications/"+notice["id"]+"/read",{},404)
                read=call("rider-test","/notifications/"+notice["id"]+"/read",{})
                assert read["read_at"]
                call("driver-test","/flight-plans",expected=404)
                action("rider-test","flight-decision",decision="KEEP_PICKUP")
                assert not call("rider-test","/requests")[0]["flight_advisory"]["review_required"]
                assert not any(n["kind"]=="FLIGHT_REVIEW_REQUIRED" for n in call("rider-test","/notifications"))
                action("rider-test","rider-stage",stage="BAGGAGE_CLAIM")
            action("driver-test","driver-stage",stage="EN_ROUTE")
            action("driver-test","driver-stage",stage="ARRIVED")
            pin=action("rider-test","issue-pin",identity_matched=True)["pin"]
            server.terminate();server.wait(timeout=5);server=start();wait_server()
            assert call("rider-test",route+"location")["peer_status"]=="NOT_SHARED"
            time.sleep(max(0,(pickup-datetime.now(timezone.utc)).total_seconds()+.1))
            action("driver-test","start",expected=409,pin="000000" if pin!="000000" else "000001")
            action("driver-test","start",pin=pin)
            for name,role in [("next-rider","passenger"),("backup-driver","driver")]:
                call(None,"/auth/register",{"username":name,"password":SECRET,"role":role},201)
                login(name)
            backup=call("backup-driver","/onboarding",{"request_id":rid(),"fixture":"VALID_TEST_DOCUMENTS","vehicle":"XL","child_seats":1,"wheelchair_accessible":True},201)
            call("review-test",f"/onboarding/{backup['driver_id']}/decision",{"request_id":rid(),"expected_version":backup["version"],"decision":"APPROVE","reason":"SYNTHETIC_DOCUMENT_CHECKED"})
            for name in ("driver-test","backup-driver"):
                availability=call(name,"/availability")
                call(name,"/availability",{"request_id":rid(),"expected_version":availability["version"],"available":True,
                    "until":(datetime.now(timezone.utc)+timedelta(hours=5)).isoformat()})
            departure=datetime.now(timezone.utc)+timedelta(hours=2)
            onward=call("next-rider","/itineraries",{**command,"request_id":rid(),"origin_id":points[1],
                "destination_id":points[0],"pickup_at":departure.isoformat()},201)
            second="/requests/"+onward["ride_ids"][0]+"/"
            invite=call("driver-test","/invitations")[0]
            assert invite["connection"]=="RETURN" and "pickup_at" not in invite
            bid=call("driver-test",f"/invitations/{invite['invitation_id']}/bid",{"request_id":rid(),"driver_fare_cents":8000},201)
            call("next-rider",second+"checkout",{"request_id":rid(),"offer_id":bid["offer_id"],"scenario":"APPROVE_TEST"})
            def following():
                return next(r for r in call("driver-test","/assignments") if r["id"]==onward["ride_ids"][0])
            assert following()["connection_plan"]["advice"]=="FITS"
            now=datetime.now(timezone.utc)
            eta=(departure+timedelta(minutes=15)).isoformat()
            action("driver-test","delay",observed_at=now.isoformat(),estimated_end_at=eta)
            upcoming=following()
            assert upcoming["connection_plan"]["margin_min"]==-35
            assert "connection_plan" not in call("next-rider","/requests")[0]
            release={"request_id":rid(),"expected_version":upcoming["version"],"reason":"SCHEDULE_CONFLICT","only_if_conflict":True}
            pending=call("driver-test",second+"release",release)
            assert pending["status"]=="RECOVERY_PENDING" and call("driver-test",second+"release",release)==pending
            offer=call("backup-driver","/invitations")[0]
            assert offer["replacement_driver_fare_cents"]==8000
            call("backup-driver",f"/invitations/{offer['invitation_id']}/replacement",{
                "request_id":rid(),"expected_version":offer["expected_version"],"driver_fare_cents":8000})
            assert call("next-rider",second+"payment")["state"]=="AUTHORIZED"
            assert call("driver-test","/assignments")[0]["status"]=="IN_PROGRESS"
            assert call("backup-driver","/assignments")[0]["locked_pricing"]==upcoming["locked_pricing"]
            action("driver-test","complete")
            call("driver-test",route+"location",expected=409)
            payment=call("rider-test",route+"payment")
            if city:
                assert payment["receipt"]["fare"]["external_fee_cents"]==0
                assert payment["receipt"]["destination_zone"]=="Downtown"
                assert payment["receipt"]["origin_zone"]=="Katy"
            assert payment["state"]=="CAPTURED" and payment["receipt"]["paid_cents"]==payment["amount_cents"]
            assert call("driver-test","/wallet")["available_cents"]==7500
            call("review-test",f"/finance/{ride['id']}/payout",{"request_id":rid(),"decision":"PAY_TEST"})
            assert call("driver-test","/wallet")["simulated_paid_cents"]==7500
            ledger=call("review-test","/finance-journal")
            assert [x["kind"] for x in ledger]==["CAPTURE","PAYOUT"]
            assert all(sum(l["debit_cents"] for l in x["lines"])==sum(l["credit_cents"] for l in x["lines"]) for x in ledger)
            assert call("driver-test","/trip-history")[0]["id"]==ride["id"]
            server.terminate();server.wait(timeout=5);server=start();wait_server()
            assert call("rider-test",route+"payment")["payout_status"]=="SIMULATED_PAID"
            assert call("driver-test","/wallet")["simulated_paid_cents"]==7500
            saved=call("rider-test","/favorites",{"request_id":rid(),"ride_id":ride["id"],"save":True})
            assert saved==[{"driver_id":onboarding["driver_id"],"accepts_preference":False}]
            call("driver-test","/preference-consent",{"request_id":rid(),"enabled":True})
            assert call("rider-test","/favorites")[0]["accepts_preference"]
            repeat_body={"request_id":rid(),"pickup_at":(datetime.now(timezone.utc)+timedelta(hours=1,minutes=30)).isoformat()}
            new=call("rider-test",route+"repeat",repeat_body,201)
            assert new["trip_points"]["origin_id"]==points[0]
            assert new["trip_points"]["destination_id"]==points[1]
            assert new["trip_points"]["itinerary_id"]!=ride["trip_points"]["itinerary_id"]
            assert new["id"]!=ride["id"] and new["status"]=="REQUESTED" and new["stops"]==ride["stops"] and "locked_pricing" not in new
            assert call("rider-test",route+"repeat",repeat_body,201)["id"]==new["id"]
            fbody={"request_id":rid(),"rating":5,"tags":["PUNCTUAL"]}
            feedback=call("rider-test",route+"feedback",fbody,201)
            assert call("driver-test","/feedback")==[]
            call("driver-test",route+"feedback",{"request_id":rid(),"rating":4,"tags":["READY_AT_PICKUP"]},201)
            assert call("rider-test","/feedback")==[feedback]
            ordinary=call("rider-test",route+"support",{"request_id":rid(),"kind":"PAYMENT","item_category":None,"share_with_counterpart":False},201)
            assert call("driver-test","/support-cases")==[]
            lost=call("rider-test",route+"support",{"request_id":rid(),"kind":"LOST_ITEM","item_category":"BAG","share_with_counterpart":True},201)
            assert len(call("driver-test","/support-cases"))==1
            lostpath="/support-cases/"+lost["id"]+"/"
            response=call("driver-test",lostpath+"respond",{"request_id":rid(),"expected_version":lost["version"],"response":"POSSIBLE_MATCH"})
            lost=call("rider-test",lostpath+"share",{"request_id":rid(),"expected_version":response["version"],"enabled":False})
            assert call("driver-test","/support-cases")==[]
            path="/support-cases/"+ordinary["id"]+"/decision"
            a=call("review-test",path,{"request_id":rid(),"expected_version":ordinary["version"],"decision":"ACKNOWLEDGE","reason":"REVIEW_IN_PROGRESS"})
            resolved=call("review-test",path,{"request_id":rid(),"expected_version":a["version"],"decision":"RESOLVE","reason":"REFERRED_TO_FINANCE"})
            server.terminate();server.wait(timeout=5);server=start();wait_server()
            assert call("rider-test",route+"feedback",fbody,201)==feedback
            assert call("driver-test","/support-cases")==[]
            assert next(c for c in call("rider-test","/support-cases") if c["id"]==ordinary["id"])["resolution"]=="REFERRED_TO_FINANCE"
            call("rider-test","/support-cases/"+ordinary["id"]+"/reopen",{"request_id":rid(),"expected_version":resolved["version"]})
            assert call("rider-test",route+"payment")["payout_status"]=="SIMULATED_PAID"
            assert call("backup-driver","/assignments")[0]["id"]==upcoming["id"]
            assert call("next-rider",second+"payment")["state"]=="AUTHORIZED"
            print("PASS: HTTP guarded recovery after delay, locked fare and durable replacement")
            print("PASS: completed-trip private feedback, support review/reopen, consented item response/revocation and restart via HTTP")
            print("PASS: reviewed XL equipment, planned stop, saved driver consent, idempotent repeat ride via HTTP")
            print("PASS: authenticated first ride via HTTP, synthetic eligibility, bid, decline/authorize, route, consented location, restart, PIN, capture, receipt, payout and durable balanced journal")
        finally:
            server.terminate();server.wait(timeout=5)
if __name__=="__main__":main(city="--city" in sys.argv)
