# SPDX-License-Identifier: AGPL-3.0-only
"""Actual pilot HTTP + mock local OSRM table; no paid API or real data."""
from datetime import datetime,timedelta,timezone
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json,os,socket,subprocess,sys,tempfile,time,threading
from pathlib import Path
from urllib.request import Request,urlopen
from urllib.error import HTTPError
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from backend.community_store import SQLiteMarket
from backend.local_routing import POINTS
from backend.community_recovery import TURNAROUND_MIN
PASSWORD="synthetic-route-smoke-123"

def main():
    zones=list(POINTS)
    def leg(a,b):
        if a==b:return 0,0
        return {("Katy","IAH"):(450,60),("IAH","Katy"):(450,60),
                ("IAH","West Houston"):(330,45),("West Houston","Katy"):(130,20)}.get((a,b),(600,90))
    response={"code":"Ok","distances":[[leg(a,b)[0]*160.9344-0.01 if a!=b else 0 for b in zones] for a in zones],
              "durations":[[leg(a,b)[1]*60 for b in zones] for a in zones]}
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def do_GET(self):
            self.server.paths.append(self.path)
            self.send_response(200);self.end_headers();self.wfile.write(json.dumps(response).encode())
    with ThreadingHTTPServer(("127.0.0.1",0),Handler) as route_server, tempfile.TemporaryDirectory() as tmp:
        route_server.paths=[]
        worker=threading.Thread(target=route_server.serve_forever,daemon=True);worker.start()
        db=Path(tmp)/"pilot.sqlite3";SQLiteMarket(db,mode="pilot").bootstrap_reviewer("review-test",PASSWORD)
        with socket.socket() as sock:sock.bind(("127.0.0.1",0));port=sock.getsockname()[1]
        env={**os.environ,"AERO_PILOT_DB":str(db),"AERO_PILOT_PORT":str(port),"AERO_PILOT_OSRM_PORT":str(route_server.server_port),"AERO_COMMUNITY_TICK_SECONDS":"0"}
        server=subprocess.Popen([sys.executable,"pilot_local.py"],cwd=ROOT,env=env,stdout=subprocess.DEVNULL)
        tokens={};n=0;base=f"http://127.0.0.1:{port}"
        def key():
            nonlocal n
            n+=1;return f"route-smoke-{n:06}"
        def call(who,path,body=None,expected=200):
            headers={"Content-Type":"application/json"}
            if who:headers["Authorization"]="Bearer "+tokens[who]
            req=Request(base+path,data=json.dumps(body).encode() if body is not None else None,headers=headers)
            try:
                with urlopen(req,timeout=5) as res:status,out=res.status,json.load(res)
            except HTTPError as e:status,out=e.code,json.load(e)
            assert status==expected,(path,status,out)
            return out
        def login(name):tokens[name]=call(None,"/auth/login",{"username":name,"password":PASSWORD})["token"]
        try:
            for _ in range(50):
                try:call(None,"/health");break
                except OSError:time.sleep(.1)
            else:raise RuntimeError("Local pilot unavailable")
            for name,role in [("rider-test","passenger"),("rider-other","passenger"),("driver-test","driver")]:
                call(None,"/auth/register",{"username":name,"password":PASSWORD,"role":role},201);login(name)
            login("review-test")
            o=call("driver-test","/onboarding",{"request_id":key(),"fixture":"VALID_TEST_DOCUMENTS"},201)
            call("review-test",f"/onboarding/{o['driver_id']}/decision",{"request_id":key(),"expected_version":o["version"],"decision":"APPROVE","reason":"SYNTHETIC_DOCUMENT_CHECKED"})
            now=datetime.now(timezone.utc)
            av=call("driver-test","/availability")
            call("driver-test","/availability",{"request_id":key(),"expected_version":av["version"],"available":True,"until":(now+timedelta(hours=12)).isoformat()})
            def request(who,zone,direction,pickup):
                return call(who,"/requests",{"request_id":key(),"airport":"IAH","zone":zone,"direction":direction,"pickup_at":pickup.isoformat(),"vehicle":"SEDAN","seats":2,"bags":2},201)
            pickup=now+timedelta(hours=1)
            a=request("rider-test","Katy","TO_AIRPORT",pickup)
            i=call("driver-test","/invitations")[0]
            bid=call("driver-test",f"/invitations/{i['invitation_id']}/bid",{"request_id":key(),"driver_fare_cents":7500},201)
            call("rider-test",f"/requests/{a['id']}/checkout",{"request_id":key(),"offer_id":bid["offer_id"],"scenario":"APPROVE_TEST"})
            ready=pickup+timedelta(minutes=60+TURNAROUND_MIN)
            next_hour=ready.replace(minute=0,second=0,microsecond=0)+timedelta(hours=1,minutes=5)
            b=request("rider-other","West Houston","FROM_AIRPORT",next_hour)
            body={"anchor_id":a["id"],"destination":"Katy","deadline":(now+timedelta(hours=9)).isoformat(),
                  "max_wait_min":180,"vehicle_cost_cents_per_mile":45,"time_value_cents_per_hour":2000,
                  "min_incremental_value_cents":0,"hypothetical_driver_fare_cents":7500,"at_airport_if_completed":False}
            call("rider-test","/return-plan",body,404);assert not route_server.paths
            p=call("driver-test","/return-plan",body);x=p["recommended"]
            assert p["routing_source"]=="OSRM_LOCAL_MATRIX" and p["decision"]=="CONSIDER_RETURN_OFFER",p
            assert (x["paid_miles10"],x["empty_miles10"],x["additional_physical_miles10"])==(330,130,10),x
            assert "passenger" not in x and "pickup_at" not in x and b["id"] not in json.dumps(p)
            assert len(route_server.paths)==1 and "annotations=duration,distance" in route_server.paths[0]
            call("driver-test","/return-plan",body);assert len(route_server.paths)==1
            assert call("rider-other","/requests")[0]["status"]=="REQUESTED"
            # A watch is model-only: the partial OSRM route is not silently
            # treated as a model match. A full return matches actual inventory.
            watch=call("driver-test","/return-watch",{"request_id":key(),"expected_version":0,"enabled":True,"plan":body})
            assert watch["routing_source"]=="MODELED_CORRIDOR" and watch["matches"]==[]
            back=request("rider-other","Katy","FROM_AIRPORT",next_hour)
            watch=call("driver-test","/return-watch")
            assert len(watch["matches"])==1 and watch["matches"][0]["kind"]=="FULL_RETURN",watch
            assert call("rider-other",f"/requests/{back['id']}/offers")==[]
            assert any(n["kind"]=="RETURN_MATCH_AVAILABLE" for n in call("driver-test","/notifications"))
            match=watch["matches"][0]
            quote=call("driver-test",f"/invitations/{match['invitation_id']}/return-offer",{"request_id":key(),"expected_version":watch["version"]},201)
            offers=call("rider-other",f"/requests/{back['id']}/offers")
            assert offers[0]["offer_kind"]=="DRIVER_CHOSEN_RETURN" and offers[0]["pricing"]==quote["pricing"]
            call("rider-other",f"/requests/{back['id']}/checkout",{"request_id":key(),"offer_id":quote["offer_id"],"scenario":"APPROVE_TEST"})
            call("driver-test","/return-watch",{"request_id":key(),"expected_version":watch["version"],"enabled":False,"plan":None})
            assert call("rider-other",f"/requests/{back['id']}/payment")["state"]=="AUTHORIZED"
            assert call("rider-test",f"/requests/{a['id']}/payment")["state"]=="AUTHORIZED"
            metrics=call("review-test","/return-impact")
            assert metrics["confirmed_or_completed_return_rides"]==1 and metrics["completed_paired_cycles"]==0
            assert len(route_server.paths)==1
            print("PASS: HTTP model-only return watch, scoped alert, independently chosen fare, explicit checkout, withdrawal, and completed-pair metric gate")
            print("PASS: HTTP authenticated scoped return advice, mock OSRM matrix, cached routing, actual detour calculation; no auto-assignment")
        finally:
            server.terminate();server.wait(timeout=5);route_server.shutdown();worker.join()

if __name__=="__main__":main()
