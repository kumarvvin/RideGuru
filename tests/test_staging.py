# SPDX-License-Identifier: AGPL-3.0-only
"""Synthetic staging boundary and real HTTP contract, no external network."""
import http.client
import ipaddress
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from staging import ACCOUNTS, Config, StagingServer, credentials, configure_synthetic, provision
from backend.community_store import SQLiteMarket
from backend.itineraries import PLACES

PASSWORDS = {name: "fixture-" + name + "-synthetic-only-123456789" for name in ACCOUNTS}

class Client:
    def __init__(self, host, port):
        self.host, self.port = host, port
        self.cookie = self.token = None

    def call(self, path, body=None, headers=None):
        h = {"Host": self.host}
        if self.cookie:
            h["Cookie"] = self.cookie
        if self.token:
            h["Authorization"] = "Bearer " + self.token
        if body is not None:
            h.update({"Origin":"http://" + self.host, "Content-Type":"application/json"})
        h.update(headers or {})
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.request("GET" if body is None else "POST", path, None if body is None else json.dumps(body), h)
            res = conn.getresponse()
            raw = res.read()
            cookie = res.getheader("Set-Cookie")
            if cookie:
                self.cookie = cookie.split(";")[0]
            return res.status, dict(res.getheaders()), (json.loads(raw) if res.getheader("Content-Type") == "application/json" else raw)
        finally:
            conn.close()

    def login(self, name):
        status, headers, out = self.call("/auth/login", {"username":name,"password":PASSWORDS[name]})
        assert status == 200, (status, out)
        self.token = out["token"]
        assert "HttpOnly" in headers["Set-Cookie"] and "SameSite=Strict" in headers["Set-Cookie"]
        assert self.token not in self.cookie
        return out["account"]

class ConfigTests(unittest.TestCase):
    def test_config_denials(self):
        for env in ({"STAGING_HOST":"example.com"}, {"STAGING_MODE":"container-local"},
                    {"STAGING_MODE":"https-proxy","STAGING_HOST":"preview.example.com"},
                    {"STAGING_MODE":"https-proxy","STAGING_HOST":"preview.example.com","STAGING_RELEASE_APPROVED":"reviewed-protected-preview","STAGING_PROXY_CIDR":"0.0.0.0/0"},
                    {"PORT":"invalid"}):
            with self.assertRaises(ValueError):
                Config.load(env)
        self.assertEqual(Config.load({"PORT":"8910"}).bind,"127.0.0.1")
        self.assertEqual(Config.load({"STAGING_MODE":"container-local","STAGING_LOCAL_PORT_ONLY":"yes"}).bind,"0.0.0.0")
        for env in ({}, {"STAGING_TEST_PASSWORDS":"{}"}, {"STAGING_TEST_PASSWORDS":json.dumps({k:"same-password" for k in ACCOUNTS})}):
            with self.assertRaises(ValueError):
                credentials(env)

    def test_storage_isolation(self):
        with tempfile.TemporaryDirectory() as tmp:
            SQLiteMarket(Path(tmp)/"staging.sqlite3",mode="pilot")
            with self.assertRaises(ValueError):
                provision(tmp,PASSWORDS)

class HTTPTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        # Preserve local behavior for all other tests in this interpreter.
        from backend.pilot_market import PilotMarket
        self.env = patch.dict(os.environ)
        self.env.start();self.addCleanup(self.env.stop)
        for name in ("PROVIDER_MODE","BUSINESS"):
            original = getattr(PilotMarket,name)
            self.addCleanup(setattr,PilotMarket,name,original)
        configure_synthetic()
        self.market = provision(self.tmp.name,PASSWORDS)
        self.server = StagingServer(Config(0,"local","127.0.0.1"),self.market,Path(self.tmp.name))
        self.port = self.server.server_port
        self.server.config = Config(self.port,"local",f"127.0.0.1:{self.port}")
        self.thread = threading.Thread(target=self.server.serve_forever)
        self.thread.start()
        self.addCleanup(self.thread.join,10)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def client(self):
        return Client(self.server.config.host,self.port)

    def expect(self,c,path,body=None,status=200,headers=None):
        actual, h, result=c.call(path,body,headers)
        self.assertEqual(actual,status,(path,result))
        return result

    def test_rejection_and_cookie(self):
        anon=self.client()
        self.expect(anon,"/health")
        self.expect(anon,"/requests",status=401)
        self.expect(anon,"/admin",status=401)
        self.expect(anon,"/public/ledger",status=401)
        self.expect(anon,"/auth/login",{"username":"test-rider","password":"wrong-synthetic-password"},401)
        self.expect(anon,"/health",status=403,headers={"Host":"evil.example"})
        self.expect(anon,"/health",status=403,headers={"X-Forwarded-Proto":"https"})
        self.expect(anon,"/auth/login",{"username":"test-rider","password":PASSWORDS["test-rider"]},403,
                    {"Origin":"https://evil.example"})
        self.expect(anon,"/auth/login",{"username":"test-rider","password":PASSWORDS["test-rider"]},403,
                    {"Origin":""})
        self.expect(anon,"/requests",status=403,headers={"X-Demo-Actor":"rider-a"})
        self.expect(anon,"//evil.example",status=400)
        rider=self.client();rider.login("test-rider")
        self.expect(rider,"/admin",status=403)
        self.expect(rider,"/admin/overview",status=403)
        self.expect(rider,"/auth/provider/start",{},403)
        self.expect(rider,"/auth/register",{},403)
        self.expect(rider,"/auth/phone/start",{},403)
        self.expect(rider,"/geo/reverse?lat=29&lon=-95",status=403)
        self.expect(rider,"/vehicles/vin/ABC",status=403)
        self.expect(rider,"/itineraries",{"origin":{"lat":29.1,"lon":-95.2}},400)
        self.expect(rider,"/auth/me",status=401,headers={"Authorization":"Bearer forged"})
        self.expect(rider,"/auth/me",status=401,headers={"Cookie":""})
        self.expect(rider,"/auth/logout",{},403,{"Origin":"https://evil.example"})
        cookie, token = rider.cookie,rider.token
        self.expect(rider,"/auth/logout",{})
        self.expect(rider,"/auth/me",status=401,headers={"Cookie":cookie,"Authorization":"Bearer "+token})
        self.server.login_budget.count=self.server.login_budget.limit
        self.expect(anon,"/auth/login",{"username":"test-rider","password":PASSWORDS["test-rider"]},429)

    def test_proxy_boundary(self):
        self.server.config = Config(self.port,"https-proxy","preview.example.test",ipaddress.ip_network("127.0.0.1/32"))
        c=Client("preview.example.test",self.port)
        self.expect(c,"/health",status=403)
        self.expect(c,"/health",headers={"X-Forwarded-Proto":"https"})
        self.expect(c,"/health",headers={"Host":"healthcheck.railway.app"})
        self.expect(c,"/health",status=403,headers={"X-Forwarded-Proto":"http"})
        self.expect(c,"/health",status=403,headers={"X-Forwarded-Proto":"https","X-Forwarded-Host":"bad.example"})
        code,headers,out=c.call("/auth/login",{"username":"test-admin","password":PASSWORDS["test-admin"]},
                                {"X-Forwarded-Proto":"https","Origin":"https://preview.example.test"})
        self.assertEqual(code,200)
        self.assertIn("__Host-rg_stage=",headers["Set-Cookie"])
        self.assertIn("; Secure",headers["Set-Cookie"])
        c.token=out["token"]
        self.expect(c,"/admin/overview",headers={"X-Forwarded-Proto":"https"})
        self.server.config = Config(self.port,"https-proxy","preview.example.test",ipaddress.ip_network("10.9.0.0/24"))
        self.expect(c,"/admin/overview",status=403,headers={"X-Forwarded-Proto":"https"})

    def test_railway_edge_proxy(self):
        """#200: values measured on Railway. The edge connects from 100.64.0.x and adds X-Forwarded-Host."""
        base={"STAGING_MODE":"https-proxy","STAGING_HOST":"preview.example.test",
              "STAGING_RELEASE_APPROVED":"reviewed-protected-preview","PORT":"8080"}
        self.assertEqual(str(Config.load({**base,"STAGING_PROXY_CIDR":"100.64.0.0/24"}).proxy),"100.64.0.0/24")
        for cidr in ("100.64.0.0/9","100.64.0.0/16","100.128.0.0/24","8.8.8.0/24","0.0.0.0/0","2606:4700::/64"):
            with self.assertRaises(ValueError, msg=cidr):
                Config.load({**base,"STAGING_PROXY_CIDR":cidr})
        with self.assertRaises(ValueError):
            Config.load({k:v for k,v in base.items() if k!="STAGING_RELEASE_APPROVED"}|{"STAGING_PROXY_CIDR":"100.64.0.0/24"})
        self.server.config = Config(self.port,"https-proxy","preview.example.test",ipaddress.ip_network("127.0.0.1/32"))
        c=Client("preview.example.test",self.port)
        edge={"X-Forwarded-Proto":"https","X-Forwarded-For":"203.0.113.7","X-Real-Ip":"203.0.113.7"}
        self.expect(c,"/health",headers={**edge,"X-Forwarded-Host":"preview.example.test"})
        self.expect(c,"/health",status=403,headers={**edge,"X-Forwarded-Host":"other.example.test"})
        self.expect(c,"/health",status=403,headers={**edge,"X-Forwarded-Host":"preview.example.test","X-Forwarded-Port":"443"})
        conn=http.client.HTTPConnection("127.0.0.1",self.port,timeout=10)
        try:
            conn.putrequest("GET","/health",skip_host=True)
            conn.putheader("Host","preview.example.test")
            for k,v in edge.items():
                conn.putheader(k,v)
            conn.putheader("X-Forwarded-Host","preview.example.test")
            conn.putheader("X-Forwarded-Host","preview.example.test")
            conn.endheaders()
            self.assertEqual(conn.getresponse().status,403,"two X-Forwarded-Host copies")
        finally:
            conn.close()
        self.server.config = Config(self.port,"https-proxy","preview.example.test",ipaddress.ip_network("10.9.0.0/24"))
        self.expect(c,"/health",status=403,headers={**edge,"X-Forwarded-Host":"preview.example.test"})

    def test_ride_end_to_end(self):
        r,d,a,other=[self.client() for _ in range(4)]
        r.login("test-rider");d.login("test-driver");a.login("test-admin");other.login("test-rider-two")
        self.expect(a,"/admin/overview")
        self.expect(a,"/admin")
        key=lambda: str(uuid4())
        row=self.expect(d,"/onboarding",{"request_id":key(),"fixture":"VALID_TEST_DOCUMENTS","vehicle":"XL","child_seats":1,
                                         "wheelchair_accessible":False},201)
        self.expect(a,"/onboarding/"+row["driver_id"]+"/decision",{"request_id":key(),"expected_version":row["version"],
                    "decision":"APPROVE","reason":"SYNTHETIC_DOCUMENT_CHECKED"})
        available=self.expect(d,"/availability")
        self.expect(d,"/availability",{"request_id":key(),"expected_version":available["version"],"available":True,
                   "until":(datetime.now(timezone.utc)+timedelta(hours=5)).isoformat()})
        pickup=datetime.now(timezone.utc)+timedelta(seconds=3)
        self.expect(r,"/geo/api/?q=Katy")
        points=[PLACES["v1-iah-1"],PLACES["v1-katy-0"]]
        p=[{k:v[k] for k in ("lat","lon","label")} for v in points]
        self.expect(r,"/quotes",{"pickup":p[0],"dropoff":p[1],"pickup_at":None})
        trip=self.expect(r,"/itineraries",{"request_id":key(),"origin_id":points[0]["id"],"destination_id":points[1]["id"],
                   "pickup_at":pickup.isoformat(),"return_at":None,"vehicle":"XL","seats":2,"bags":1},201)
        ride=trip["ride_ids"][0];route="/requests/"+ride+"/"
        self.assertEqual(self.expect(other,"/requests"),[])
        self.expect(other,route+"payment",status=404)
        inv=self.expect(d,"/invitations")[0]
        offer=self.expect(d,"/invitations/"+inv["invitation_id"]+"/bid",{"request_id":key(),"driver_fare_cents":7500},201)
        self.expect(r,route+"checkout",{"request_id":key(),"offer_id":offer["offer_id"],"scenario":"APPROVE_TEST"})
        self.expect(d,route+"route-preview")
        self.expect(d,route+"location",{"source":"DEVICE_TEST"},403)
        def action(client, name, status=200, **extras):
            version=self.expect(r,"/requests")[0]["version"]
            return self.expect(client,route+name,{"request_id":key(),"expected_version":version,**extras},status)
        action(d,"driver-stage",stage="EN_ROUTE")
        action(d,"driver-stage",stage="ARRIVED")
        pin=action(r,"issue-pin",identity_matched=True)["pin"]
        time.sleep(max(0,(pickup-datetime.now(timezone.utc)).total_seconds()+.2))
        action(d,"start",409,pin="000000" if pin!="000000" else "000001")
        action(d,"start",pin=pin)
        action(d,"complete")
        self.assertEqual(self.expect(r,route+"payment")["state"],"CAPTURED")
        action(r,"tip",amount_cents=500)
        self.assertEqual(self.expect(r,route+"payment")["receipt"]["tip_cents"],500)
        self.expect(a,"/finance-journal")
        self.expect(other,route+"payment",status=404)

if __name__=="__main__":
    unittest.main()
