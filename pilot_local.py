# SPDX-License-Identifier: AGPL-3.0-only
"""Authenticated local first-ride simulator. NEVER expose publicly or enter real PII."""
from argparse import ArgumentParser
from getpass import getpass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import re
import json
import logging
import os
import sqlite3
from threading import Event, Thread

from backend.app import Problem
from backend import geocoding, map_assets
from backend.community_store import SQLiteMarket
from backend.local_routing import route_preview
from backend.return_routing import MatrixCache

ROOT=Path(__file__).resolve().parent

# Pages served from web/. Everything else is the JSON API.
PAGES = {
    "/": ("community.html", "text/html; charset=utf-8"),
    "/app": ("app.html", "text/html; charset=utf-8"),
    "/admin": ("admin.html", "text/html; charset=utf-8"),
    "/costs": ("costs.html", "text/html; charset=utf-8"),
    "/rates": ("rates.html", "text/html; charset=utf-8"),
    "/manifest.webmanifest": ("manifest.webmanifest", "application/manifest+json"),
    "/app-icon.svg": ("app-icon.svg", "image/svg+xml"),
}
# A family trip link: /t/<secret>. The page reads /public/trip/<secret>.
TRIP_PAGE = ("trip.html", "text/html; charset=utf-8")

class PilotHandler(BaseHTTPRequestHandler):
    def log_message(self,fmt,*args):
        # Never log URL, credentials or tokens. Local exception logging only.
        return
    def _allowed(self):
        host=self.headers.get("Host","")
        return host in (f"127.0.0.1:{self.server.server_port}",f"localhost:{self.server.server_port}") and self.headers.get("Origin") in (None,f"http://{host}")
    def do_GET(self):
        page = PAGES.get(self.path) or (TRIP_PAGE if re.fullmatch(r"/t/[A-Za-z0-9_-]{22,64}", self.path) else None)
        if page and self._allowed():
            name, content_type = page
            data=(ROOT/"web"/name).read_text(encoding="utf-8")
            if name.endswith(".html"):
                # Pages switch to signed-in mode; demo identities stay disabled.
                data=data.replace("<body>","<body data-pilot=\"true\">",1)
            data=data.encode()
            self.send_response(200)
            self.send_header("Content-Type",content_type)
            self.send_header("Content-Security-Policy",map_assets.page_csp("; base-uri 'none'; form-action 'self'"))
            self.send_header("Cache-Control","no-store")
            self.send_header("X-Content-Type-Options","nosniff")
            self.end_headers();self.wfile.write(data);return
        found = map_assets.asset(self.path) if self._allowed() else None
        if found:
            # #86: the vendored map renderer and its synthetic streets, same origin only.
            code, headers, body = found
            self.send_response(code)
            for k, v in headers.items(): self.send_header(k, v)
            self.end_headers(); self.wfile.write(body); return
        self.api()
    def do_POST(self):self.api()
    def api(self):
        try:
            if not self._allowed():raise Problem(403,"Loopback and same-origin use only")
            if self.headers.get("X-Demo-Actor") is not None:raise Problem(403,"Demo actor impersonation is disabled")
            if self.headers.get("Transfer-Encoding"):raise Problem(400,"Unsupported transfer encoding")
            size=int(self.headers.get("Content-Length","0"))
            if not 0<=size<=16384:raise Problem(413,"Request too large")
            if size and self.headers.get_content_type()!="application/json":raise Problem(415,"JSON required")
            body=json.loads(self.rfile.read(size) or "{}")
            if not isinstance(body,dict):raise Problem(400,"JSON object required")
            auth=self.headers.get("Authorization","")
            token=auth[7:] if auth.startswith("Bearer ") else None
            if self.command=="GET" and self.path.startswith("/geo/"):
                code,result=geocoding.handle(self.path,self.client_address[0])
            elif self.command=="POST" and self.path=="/return-plan":
                code,result=self.server.market.pilot_route_plan(token,body,self.server.matrix_cache)
            else:
                code,result=self.server.market.pilot_dispatch(self.command,self.path,token,body)
            # Routing I/O occurs outside the SQLite transaction.
            if code==200 and self.command=="GET" and self.path.endswith("/route-preview"):
                result=route_preview(result,self.server.osrm_port)
        except Problem as e:code,result=e.status,{"error":e.message}
        except sqlite3.Error:code,result=503,{"error":"Local storage unavailable; retry safely"}
        except (ValueError,TypeError,OverflowError):code,result=400,{"error":"Invalid request"}
        self.send_response(code)
        self.send_header("Content-Type","application/json")
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Content-Type-Options","nosniff")
        self.end_headers();self.wfile.write(json.dumps(result).encode())

def main():
    os.environ.setdefault("RIDEGURU_VIN_LOOKUP","nhtsa")  # live VIN lookup (NHTSA, free, no key); tests use the test table
    parser=ArgumentParser(description=__doc__)
    parser.add_argument("--init-reviewer",metavar="SYNTHETIC_USERNAME")
    args=parser.parse_args()
    if os.getenv("RIDEGURU_PILOT_VERIFICATION")=="1":
        # Synthetic pilot only (#127): sample driver documents, decided by a reviewer.
        from backend.pilot_market import PilotMarket
        PilotMarket.VERIFICATION=True
        print("Driver checks are on for this synthetic pilot.")
    if os.getenv("RIDEGURU_PILOT_PROVIDERS")=="off":
        # Hide the synthetic Google/Apple test sign-in (#126); real providers are never on here.
        from backend.pilot_market import PilotMarket
        PilotMarket.PROVIDER_MODE="OFF"
    if os.getenv("RIDEGURU_PILOT_BUSINESS")=="1":
        # Synthetic pilot only (#116): driver businesses with random codes, consent and checkout.
        from backend.pilot_market import PilotMarket
        PilotMarket.BUSINESS=True
        print("Driver businesses are on for this synthetic pilot.")
    market=SQLiteMarket(os.getenv("AERO_PILOT_DB",str(ROOT/".rideguru"/"pilot.sqlite3")),mode="pilot",
                        allow_device_gps=os.getenv("AERO_PILOT_DEVICE_GPS","0")=="1")
    if args.init_reviewer:
        a=getpass("New synthetic reviewer password: ");b=getpass("Confirm password: ")
        if a!=b:raise SystemExit("Passwords do not match")
        try:print("Created test reviewer:",market.bootstrap_reviewer(args.init_reviewer,a)["username"])
        except Problem as e:raise SystemExit(e.message)
        return
    port=int(os.getenv("AERO_PILOT_PORT","8082"))
    seconds=int(os.getenv("AERO_COMMUNITY_TICK_SECONDS","30"))
    if not 0<=seconds<=3600:raise SystemExit("Invalid maintenance interval")
    stop=Event()
    def worker():
        while not stop.wait(seconds):
            try:market.tick()
            except Exception:logging.exception("Local maintenance failed")
    thread=Thread(target=worker,daemon=True) if seconds else None
    osrm=os.getenv("AERO_PILOT_OSRM_PORT")
    osrm_port=int(osrm) if osrm else None
    if osrm_port is not None and not 1<=osrm_port<=65535:raise SystemExit("Invalid OSRM port")
    with ThreadingHTTPServer(("127.0.0.1",port),PilotHandler) as server:
        server.market=market;server.osrm_port=osrm_port;server.matrix_cache=MatrixCache(osrm_port)
        if thread:thread.start()
        print(f"Authenticated synthetic pilot: http://127.0.0.1:{port}",flush=True)
        try:server.serve_forever()
        except KeyboardInterrupt:pass
        finally:
            stop.set()
            if thread:thread.join(timeout=12)

if __name__=="__main__":main()
