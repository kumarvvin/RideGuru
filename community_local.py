# SPDX-License-Identifier: AGPL-3.0-only
"""Local synthetic API only. DO NOT expose behind a proxy or deploy to AWS."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import re
import json
import os
import sqlite3
import logging
from threading import Event, Thread
from backend.community_store import SQLiteMarket
from backend.app import Problem
from backend import geocoding, map_assets
from backend.community_market import CommunityMarket, DEMO_ACTORS

db_path=os.getenv("AERO_COMMUNITY_DB",str(Path(__file__).parent/".rideguru"/"community.sqlite3"))
market = CommunityMarket() if db_path==":memory:" else SQLiteMarket(db_path)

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

class Handler(BaseHTTPRequestHandler):
    def log_message(self,fmt,*args):
        # Address searches carry what the rider typed: keep them out of the console log.
        if not getattr(self,"path","").startswith("/geo/"):super().log_message(fmt,*args)
    def allowed(self):
        host=self.headers.get("Host","")
        return host in (f"127.0.0.1:{self.server.server_port}",f"localhost:{self.server.server_port}") and self.headers.get("Origin") in (None, f"http://{host}")
    def _map_asset(self, ok):
        # #86: the vendored map renderer and its synthetic streets, same origin only.
        found = map_assets.asset(self.path) if ok else None
        if not found: return False
        code, headers, data = found
        self.send_response(code)
        for k, v in headers.items(): self.send_header(k, v)
        self.end_headers(); self.wfile.write(data)
        return True
    def do_GET(self):
        page = PAGES.get(self.path) or (TRIP_PAGE if re.fullmatch(r"/t/[A-Za-z0-9_-]{22,64}", self.path) else None)
        if page and self.allowed():
            name, content_type = page
            data=(Path(__file__).parent/"web"/name).read_bytes()
            self.send_response(200)
            self.send_header("Content-Type",content_type)
            self.send_header("Cache-Control","no-store")
            self.send_header("Content-Security-Policy",map_assets.page_csp())
            self.end_headers()
            self.wfile.write(data)
            return
        if self._map_asset(self.allowed()): return
        self.api()
    def do_POST(self): self.api()
    def api(self):
        try:
            # Only loopback browser use, no cross-origin calls or real auth.
            host=self.headers.get("Host","")
            if host not in (f"127.0.0.1:{self.server.server_port}",f"localhost:{self.server.server_port}"):
                raise Problem(403,"Only localhost is allowed")
            if self.headers.get("Origin") not in (None, f"http://{host}"):
                raise Problem(403,"Origin rejected")
            if self.headers.get("Transfer-Encoding"):
                raise Problem(400,"Unsupported transfer encoding")
            size=int(self.headers.get("Content-Length","0"))
            if not 0<=size<=16384: raise Problem(413,"Request too large")
            body=json.loads(self.rfile.read(size) or "{}")
            if not isinstance(body,dict):raise Problem(400,"JSON object required")
            if self.command=="GET" and self.path.startswith("/geo/"):
                # Address search through the server (backend/geocoding.py), outside the market lock.
                code,result=geocoding.handle(self.path,self.client_address[0])
            else:
                code,result=market.dispatch(self.command,self.path,DEMO_ACTORS.get(self.headers.get("X-Demo-Actor")),body)
        except Problem as e: code,result=e.status,{"error":e.message}
        except sqlite3.Error:code,result=503,{"error":"Local storage unavailable; retry without changing data"}
        except (ValueError,TypeError,OverflowError):code,result=400,{"error":"Invalid request"}
        self.send_response(code)
        self.send_header("Content-Type","application/json")
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Content-Type-Options","nosniff")
        self.end_headers()
        self.wfile.write(json.dumps(result).encode())
if __name__=="__main__":
    os.environ.setdefault("RIDEGURU_VIN_LOOKUP","nhtsa")  # live VIN lookup (NHTSA, free, no key); tests use the test table
    port=int(os.getenv("AERO_COMMUNITY_PORT","8081"))
    print(f"RideGuru synthetic community demo: http://127.0.0.1:{port}",flush=True)
    seconds=int(os.getenv("AERO_COMMUNITY_TICK_SECONDS","30"))
    if not 0<=seconds<=3600:
        raise SystemExit("AERO_COMMUNITY_TICK_SECONDS must be 0–3600")
    stop=Event()
    def worker():
        while not stop.wait(seconds):
            try:
                # The scheduler isn't a team member: it doesn't go in the team's audit log.
                if hasattr(market,"tick"):market.tick()
                else:
                    with market._lock:market._refresh();market.dispatch_cycle()
            except Exception:
                logging.exception("Local dispatch maintenance failed; next tick will retry")
    thread=Thread(target=worker,daemon=True) if seconds else None
    with ThreadingHTTPServer(("127.0.0.1",port),Handler) as server:
        if thread:thread.start()
        try:server.serve_forever()
        except KeyboardInterrupt:pass
        finally:
            stop.set()
            if thread:thread.join(timeout=12)
