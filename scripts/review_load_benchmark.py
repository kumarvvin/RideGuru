# SPDX-License-Identifier: AGPL-3.0-only
"""Run against the synthetic pilot only. Standard library loopback HTTP."""
import concurrent.futures, json, math, os, platform, socket, sqlite3, statistics, subprocess, sys, tempfile, time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.error import HTTPError
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from backend.community_store import SQLiteMarket
PASS="synthetic-review-password-123"
def main():
 with tempfile.TemporaryDirectory() as tmp:
  db=Path(tmp)/"benchmark.sqlite3"
  SQLiteMarket(db,mode="pilot").bootstrap_reviewer("review-test",PASS)
  with socket.socket() as s:s.bind(("127.0.0.1",0));port=s.getsockname()[1]
  env={**os.environ,"AERO_PILOT_PORT":str(port),"AERO_PILOT_DB":str(db),"AERO_COMMUNITY_TICK_SECONDS":"0","AERO_PILOT_OSRM_PORT":"","AERO_PILOT_DEVICE_GPS":"0"}
  server=subprocess.Popen([sys.executable,"pilot_local.py"],cwd=ROOT,env=env,stdout=subprocess.DEVNULL)
  tokens={};seq=0;base=f"http://127.0.0.1:{port}"
  def key():
   nonlocal seq
   seq+=1;return "review-benchmark-%06d"%seq
  def call(who,path,body=None,expected=200):
   h={"Content-Type":"application/json"}
   if who:h["Authorization"]="Bearer "+tokens[who]
   req=Request(base+path,headers=h,data=json.dumps(body).encode() if body is not None else None)
   t=time.perf_counter()
   try:
    with urlopen(req,timeout=30) as r:status,data=r.status,json.load(r)
   except HTTPError as e:status,data=e.code,json.load(e)
   assert status==expected,(path,status,data)
   return data,(time.perf_counter()-t)*1000
  def login(name):tokens[name]=call(None,"/auth/login",{"username":name,"password":PASS})[0]["token"]
  def register(name,role):
   call(None,"/auth/register",{"username":name,"password":PASS,"role":role},201);login(name)
  def stats(vals,elapsed):
   return {"n":len(vals),"p50_ms":round(statistics.median(vals),1),"p95_ms":round(sorted(vals)[math.ceil(.95*len(vals))-1],1),"max_ms":round(max(vals),1),"throughput_rps":round(len(vals)/elapsed,1)}
  try:
   for _ in range(80):
    try:call(None,"/health");break
    except OSError:time.sleep(.1)
   else:raise RuntimeError("server unavailable")
   login("review-test");register("rider-test","passenger")
   for n in range(8):
    name=f"driver-test-{n}";register(name,"driver")
    row=call(name,"/onboarding",{"request_id":key(),"fixture":"VALID_TEST_DOCUMENTS"},201)[0]
    call("review-test",f"/onboarding/{row['driver_id']}/decision",{"request_id":key(),"expected_version":row["version"],"decision":"APPROVE","reason":"SYNTHETIC_DOCUMENT_CHECKED"})
    a=call(name,"/availability")[0];call(name,"/availability",{"request_id":key(),"available":True,"until":(datetime.now(timezone.utc)+timedelta(days=2)).isoformat(),"expected_version":a["version"]})
   result={"python":platform.python_version(),"platform":platform.platform(),"cpu":os.cpu_count(),"drivers":8,"scenarios":[]}
   count=0
   for target in [10,50,100]:
    create=[];begin=time.perf_counter()
    while count<target:
     _,t=call("rider-test","/requests",{"request_id":key(),"airport":"IAH","zone":"Katy","direction":"TO_AIRPORT","pickup_at":(datetime.now(timezone.utc)+timedelta(hours=5,minutes=count)).isoformat(),"vehicle":"SEDAN","seats":2,"bags":2},201);create.append(t);count+=1
    record={"requests":count,"invite_count":8*count,"create":stats(create,time.perf_counter()-begin)}
    with sqlite3.connect(db) as c:record["db_bytes"]=db.stat().st_size;record["entities"]=c.execute("SELECT count(*) FROM entities").fetchone()[0]
    for workers in [1,8]:
     def read(n):
      return call("rider-test","/requests")[1] if n%2==0 else call("driver-test-0","/invitations")[1]
     t=time.perf_counter()
     with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:lat=list(pool.map(read,range(40)))
     record["read_"+str(workers)]=stats(lat,time.perf_counter()-t)
    result["scenarios"].append(record);print(json.dumps(record),flush=True)
   call("rider-test","/requests",{"request_id":key(),"airport":"IAH","zone":"Katy","direction":"TO_AIRPORT","pickup_at":(datetime.now(timezone.utc)+timedelta(hours=6)).isoformat(),"vehicle":"SEDAN","seats":2,"bags":2},409)
   result["cap_verified"]=True
   print(json.dumps(result,indent=2))
  finally:
   server.terminate();server.wait(timeout=5)
if __name__=="__main__":main()
