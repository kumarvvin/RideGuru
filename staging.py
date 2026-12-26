# SPDX-License-Identifier: AGPL-3.0-only
"""Isolated, deliberately limited, authenticated synthetic staging; NOT production."""
import hashlib
import hmac
import ipaddress
import json
import mimetypes
import os
import re
import secrets
import signal
import sqlite3
import time
from dataclasses import dataclass, field
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import BoundedSemaphore, Lock, Thread
from urllib.parse import parse_qs, urlsplit

from backend.app import Problem
from backend.community_store import SQLiteMarket
from backend.itineraries import PLACES
from backend.local_routing import route_preview
from backend import map_assets, pilot_accounts, staging_gate

ROOT = Path(__file__).resolve().parent
ACCOUNTS = {"test-rider": "passenger", "test-rider-two": "passenger",
            "test-driver": "driver", "test-admin": "reviewer"}
COOKIE = "rg_stage"
SHARED = ipaddress.ip_network("100.64.0.0/10")
PATH = re.compile(r"/[A-Za-z0-9_./-]*")
UID = r"[a-f0-9-]{36}"
# Positive allowlist, not a proxy to the local HTTP servers. All domain role,
# ownership, version and idempotency checks remain in PilotMarket.
READ = {
    "/auth/me", "/auth/providers", "/auth/methods", "/requests", "/invitations", "/assignments",
    "/availability", "/onboarding", "/onboarding-queue", "/eligibility", "/wallet", "/feedback",
    "/notifications", "/saved-places", "/blocked-drivers", "/travel-profiles", "/emergency-contacts",
    "/ride-extras", "/vehicle-rules", "/public/rates", "/public/service-policy", "/public/ledger", "/return-anchors", "/return-watch",
    "/driver/today", "/trip-history", "/collections", "/subscription", "/finance-desk",
    "/finance-journal", "/ops-status", "/recovery-desk", "/reviews", "/safety-cases", "/safety-restrictions",
    "/sos-alerts", "/support-cases", "/flight-plans", "/guest-bookings", "/payment-settings", "/vehicles",
    "/verification", "/preference-consent", "/favorites", "/empty-legs", "/empty-legs/mine", "/shared-trips",
}
WRITE = {"/auth/logout", "/quotes", "/itineraries", "/availability",
         "/onboarding", "/return-plan", "/preference-consent", "/favorites", "/dispatch-cycle"}
READ_PATTERN = re.compile(rf"/requests/{UID}/(?:offers|payment|route-preview|location|messages)")
WRITE_PATTERN = re.compile(
    rf"/(?:requests/{UID}/(?:checkout|driver-stage|rider-stage|issue-pin|start|complete|tip|cancel|release|retry|repeat|allow-fallback|ack-pickup|rider-ready)|"
    rf"invitations/{UID}/(?:bid|withdraw|replacement)|onboarding/[a-z0-9-]{{1,80}}/decision|finance/{UID}/(?:payout|refund))")
# Read-only admin reports; no staff elevation, invitations or free-text mutation.
ADMIN_PATTERN = re.compile(rf"/admin/(?:me|overview|rides(?:/{UID})?|people|staff|vehicles|verifications|audit|audit-log|team|team/requests|team/candidates|permissions|service-policy)")
PAGES = {"/": "app.html", "/app": "app.html", "/admin": "admin.html",
         "/community": "community.html", "/rates": "rates.html", "/costs": "costs.html"}
CSP = ("default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
       "connect-src 'self'; img-src 'self' data:; font-src 'self' data:; worker-src 'self'; "
       "frame-ancestors 'none'; base-uri 'none'; form-action 'self'; object-src 'none'")

@dataclass(frozen=True)
class Config:
    port: int
    mode: str
    host: str
    proxy: object = None
    # railway-edge only (#253): the key derived from the owner-shared access code. Never printed.
    gate: bytes = field(default=None, repr=False)

    @property
    def tls(self):
        """Behind an HTTPS edge: https origin, __Host-/Secure cookies, HSTS."""
        return self.mode in ("https-proxy", "railway-edge")

    @property
    def origin(self):
        return ("https://" if self.tls else "http://") + self.host

    @property
    def bind(self):
        return "127.0.0.1" if self.mode == "local" else "0.0.0.0"

    @property
    def cookie(self):
        return "__Host-" + COOKIE if self.tls else COOKIE

    @classmethod
    def load(cls, env):
        try:
            port = int(env.get("PORT", "8080"))
            mode = env.get("STAGING_MODE", "local")
            host = env.get("STAGING_HOST", f"127.0.0.1:{port}")
            if not 1 <= port <= 65535:
                raise ValueError()
            if mode in ("local", "container-local"):
                if not re.fullmatch(r"(?:localhost|127\.0\.0\.1):[0-9]{1,5}", host) or env.get("STAGING_PROXY_CIDR"):
                    raise ValueError()
                if mode == "container-local" and env.get("STAGING_LOCAL_PORT_ONLY") != "yes":
                    raise ValueError()
                return cls(port, mode, host)
            if mode == "https-proxy":
                # Separate operator release decision, not part of scope approval.
                if env.get("STAGING_RELEASE_APPROVED") != "reviewed-protected-preview":
                    raise ValueError()
                if not re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?\.[a-z]{2,63}", host):
                    raise ValueError()
                proxy = ipaddress.ip_network(env["STAGING_PROXY_CIDR"], strict=True)
                # Railway's edge reaches the container from shared address space (RFC 6598), which is not
                # routable from the internet but which Python does not count as private (#200).
                shared = proxy.version == 4 and proxy.subnet_of(SHARED)
                if proxy.prefixlen < (24 if proxy.version == 4 else 64) or not (proxy.is_private or shared):
                    raise ValueError()
                return cls(port, mode, host, proxy)
            if mode == "railway-edge":
                # #253: protected PostgreSQL profile on Railway's private network only. No CIDR and no
                # trust in forwarded headers: the application's own gate is the ingress boundary.
                if (env.get("STAGING_DATA_PROFILE") != "postgres-core-test"
                        or env.get("STAGING_PG_NETWORK") != "railway-private"
                        or "STAGING_PROXY_CIDR" in env or "STAGING_LOCAL_PORT_ONLY" in env
                        or env.get("STAGING_RELEASE_APPROVED") != "reviewed-protected-preview"):
                    raise ValueError()
                if not re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?\.[a-z]{2,63}", host):
                    raise ValueError()
                gate = staging_gate.key(staging_gate.code(env["STAGING_ACCESS_CODE"]))
                return cls(port, mode, host, None, gate)
        except (KeyError, ValueError):
            pass
        raise ValueError("Invalid or unapproved staging network configuration")

def configure_synthetic():
    # No adapters with outbound calls, even if local demo flags exist in the environment.
    for key in ("RIDEGURU_OSRM_URL", "AERO_PILOT_OSRM_PORT", "RIDEGURU_LOCAL_MAP_STYLE"):
        os.environ.pop(key, None)
    os.environ["RIDEGURU_VIN_LOOKUP"] = "test"
    from backend.pilot_market import PilotMarket
    PilotMarket.PROVIDER_MODE = "OFF"
    PilotMarket.BUSINESS = False

def credentials(env):
    try:
        values = json.loads(env["STAGING_TEST_PASSWORDS"])
        if set(values) != set(ACCOUNTS) or len(set(values.values())) != len(ACCOUNTS):
            raise ValueError()
        for password in values.values():
            if not isinstance(password, str) or not 24 <= len(password) <= 128:
                raise ValueError()
            pilot_accounts.password(password)
        return values
    except (KeyError, TypeError, ValueError, Problem):
        raise ValueError("Provide separate 24+ character synthetic tester secrets") from None

def provision(folder, passwords):
    """Dedicated, single-process directory. Refuse a copied local pilot DB."""
    folder = Path(folder)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    marker, db = folder / ".rideguru-staging-v1", folder / "staging.sqlite3"
    if db.exists() != marker.exists() or (marker.exists() and marker.read_text() != "synthetic-staging-v1\n"):
        raise ValueError("Refusing unmarked or incomplete staging storage")
    new = not db.exists()
    market = SQLiteMarket(db, mode="pilot", allow_device_gps=False)
    def init(m):
        if new:
            for name, role in ACCOUNTS.items():
                m.create_account(name, passwords[name], role)
        if len(m._accounts) != len(ACCOUNTS):
            raise ValueError("Unexpected staging accounts")
        for name, role in ACCOUNTS.items():
            account = m._account_by_name(name)
            if not account or account["role"] != role or not pilot_accounts.matches(passwords[name], account):
                raise ValueError("Staging accounts or secrets do not match existing database")
        # Revoke on restart; no client-side bearer survives a process change.
        m._sessions.clear()
        return 200, {}
    market._execute("/staging-bootstrap", init)
    if new:
        marker.write_text("synthetic-staging-v1\n")
    return market

def fixture_point(value):
    if isinstance(value, dict) and type(value.get("lat")) in (int, float) and type(value.get("lon")) in (int, float):
        for p in PLACES.values():
            if abs(p["lat"] - value["lat"]) < .00001 and abs(p["lon"] - value["lon"]) < .00001:
                return {k:p[k] for k in ("lat", "lon", "label")}
    raise Problem(400, "Use a place from the synthetic fixture catalog")

def synthetic_body(path, body):
    if path in ("/quotes", "/itineraries"):
        for key in ("pickup", "dropoff", "origin", "destination"):
            if key in body:
                body[key] = fixture_point(body[key])
        # No free-form pickup/address notes, real business identities or direct collection.
        if body.get("pickup_note") or body.get("trip_profile") not in (None, "PERSONAL") or body.get("pay_with") not in (None, "IN_APP"):
            raise Problem(400, "Synthetic trips only")
    return body

class Budget:
    """Bounded per-process buckets; deliberately not keyed by spoofable proxy values."""
    def __init__(self, limit, period):
        self.limit, self.period = limit, period
        self.count, self.start, self.lock = 0, time.monotonic(), Lock()

    def take(self):
        with self.lock:
            now = time.monotonic()
            if now - self.start >= self.period:
                self.start, self.count = now, 0
            if self.count >= self.limit:
                return False
            self.count += 1
            return True

class StagingServer(ThreadingHTTPServer):
    daemon_threads = False
    allow_reuse_address = True
    request_queue_size = 32

    def __init__(self, config, market, dist, *, pg_runtime=None):
        # Select the protected store once before binding: a PG profile cannot
        # expose SQLite routes or enable the separately reviewed HTTPS proxy.
        edge = (config.mode == "railway-edge" and pg_runtime is not None
                and getattr(pg_runtime, "network", None) == "railway-private" and config.gate)
        if pg_runtime is not None and (market is not None or not (config.mode in ("local", "container-local") or edge)):
            raise ValueError("Invalid protected PostgreSQL profile")
        if config.mode == "railway-edge" and not edge:
            raise ValueError("railway-edge serves only the protected PostgreSQL profile")
        self.config, self.market, self.dist = config, market, Path(dist).resolve()
        self.pg_runtime = pg_runtime
        self.secret = secrets.token_bytes(32)
        self.slots = BoundedSemaphore(12)
        self.api_budget = Budget(600, 60)
        self.login_budget = Budget(20, 60)
        super().__init__((config.bind, config.port), Handler)

    def process_request(self, request, address):
        if not self.slots.acquire(blocking=False):
            request.close()
            return
        try:
            super().process_request(request, address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self.slots.release()

    def handle_error(self, request, address):
        # Do not log URL, headers, query, request data, identities or exception payload.
        print("Staging request failed", flush=True)

class Handler(BaseHTTPRequestHandler):
    server_version = "RideGuruStaging"
    sys_version = ""
    def setup(self):
        super().setup()
        self.connection.settimeout(5)

    def log_message(self, *args):
        pass

    def respond(self, status, data, content_type="application/json", cookie=None, csp=CSP, geolocation=False,
                location=None):
        if not isinstance(data, bytes):
            data = json.dumps(data, allow_nan=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", csp)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        # Geolocation stays off everywhere except the one page that asks for it explicitly (the PostgreSQL
        # driver app's opt-in trip sharing, #249), and then only for this origin.
        self.send_header("Permissions-Policy", ("geolocation=(self)" if geolocation is True else "geolocation=()")
                         + ", camera=(), microphone=(), payment=()")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        if self.server.config.tls:
            self.send_header("Strict-Transport-Security", "max-age=86400")
        if location:
            self.send_header("Location", location)
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        self.wfile.write(data)

    def validate(self):
        c = self.server.config
        edge = c.mode == "railway-edge"
        # In railway-edge forwarded headers are ignored entirely, so their copies do not matter.
        for header in ("Host", "Origin", "Cookie", "Authorization", "Content-Length") + (
                () if edge else ("X-Forwarded-Proto", "X-Forwarded-For")):
            if len(self.headers.get_all(header, [])) > 1:
                raise Problem(400, "Duplicate header")
        if edge:
            # Railway's health check uses its own Host. /health answers any Host with readiness only.
            health_probe = self.command == "GET" and self.path == "/health"
        else:
            health_probe = (c.mode == "https-proxy" and self.command == "GET" and self.path == "/health"
                            and self.headers.get("Host") == "healthcheck.railway.app"
                            and ipaddress.ip_address(self.client_address[0]) in c.proxy)
        if self.headers.get("Host") != c.host and not health_probe:
            raise Problem(403, "Host rejected")
        proxy_headers = [k.lower() for k in self.headers if k.lower().startswith("x-forwarded-") or k.lower() == "forwarded"]
        if edge:
            pass    # never trusted, never read: no decision depends on them (#253)
        elif c.mode == "https-proxy":
            if ipaddress.ip_address(self.client_address[0]) not in c.proxy or (not health_probe and self.headers.get("X-Forwarded-Proto") != "https"):
                raise Problem(403, "Trusted HTTPS proxy required")
            # Railway's edge also sends X-Forwarded-Host; allow it only as one copy naming this exact host (#200).
            allowed = {"x-forwarded-proto", "x-forwarded-for"}
            if self.headers.get_all("X-Forwarded-Host", []) == [c.host]:
                allowed.add("x-forwarded-host")
            if set(proxy_headers) - allowed:
                raise Problem(403, "Unsupported proxy header")
        elif proxy_headers:
            raise Problem(403, "Proxy headers not permitted")
        if any(k.lower() in ("x-demo-actor","x-role","x-user","x-actor","x-original-url","x-rewrite-url") for k in self.headers):
            raise Problem(403, "Impersonation header rejected")
        origin = self.headers.get("Origin")
        if (origin is not None and origin != c.origin) or (self.command == "POST" and origin != c.origin):
            raise Problem(403, "Same-origin request required")
        if self.headers.get("Sec-Fetch-Site") in ("cross-site", "same-site"):
            raise Problem(403, "Cross-origin request rejected")
        if self.headers.get("Transfer-Encoding") is not None:
            raise Problem(400, "Unsupported transfer encoding")
        if len(self.path) > 2048 or self.requestline.split()[1].startswith("//"):
            raise Problem(400, "Invalid path")
        parts = urlsplit(self.path)
        if parts.scheme or parts.netloc or parts.fragment or not PATH.fullmatch(parts.path) or ".." in parts.path.split("/"):
            raise Problem(400, "Invalid path")
        return parts

    def body(self):
        raw = self.headers.get("Content-Length", "0")
        if not re.fullmatch(r"[0-9]{1,6}", raw):
            raise Problem(400, "Invalid body length")
        length = int(raw)
        if length > 16384:
            raise Problem(413, "Request too large")
        if self.command == "GET":
            if length:
                raise Problem(400, "Unexpected body")
            return {}
        if self.headers.get_content_type() != "application/json" or not length:
            raise Problem(415, "JSON object required")
        value = json.loads(self.rfile.read(length), parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
        if not isinstance(value, dict):
            raise Problem(400, "JSON object required")
        return value

    def token(self):
        cookie = SimpleCookie(self.headers.get("Cookie", ""))
        entry = cookie.get(self.server.config.cookie)
        token = entry.value if entry else None
        return token if pilot_accounts.token_digest(token) else None

    def gate_ok(self):
        """#253: the request carries a valid gate cookie for this exact host."""
        c = self.server.config
        entry = SimpleCookie(self.headers.get("Cookie", "")).get(staging_gate.COOKIE)
        return staging_gate.valid(c.gate, c.host, entry.value if entry else None)

    def marker(self, token):
        return hmac.new(self.server.secret, token.encode(), hashlib.sha256).hexdigest()

    def cookie(self, token=""):
        c = self.server.config
        return (f"{c.cookie}={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age={28800 if token else 0}"
                + ("; Secure" if c.tls else ""))

    def authenticate(self, require_marker=True):
        token = self.token()
        if not token:
            raise Problem(401, "Sign in required")
        if require_marker and not hmac.compare_digest(self.headers.get("Authorization", "").encode(), ("Bearer " + self.marker(token)).encode()):
            raise Problem(401, "Sign in required")
        _, account = self.server.market.pilot_dispatch("GET", "/auth/me", token, {})
        if ACCOUNTS.get(account["username"]) != account["role"]:
            raise Problem(403, "Tester access denied")
        return token, account

    def page(self, path):
        if path == "/admin":
            _, account = self.authenticate(False)
            if account["role"] != "reviewer":
                raise Problem(403, "Reviewer required")
        name = PAGES[path]
        html = (ROOT / "web" / name).read_text()
        html = html.replace("<body>", '<body data-pilot="true" data-staging="true">', 1)
        if name == "app.html":
            catalog = json.dumps(list(PLACES.values())).replace("<", "\\u003c")
            html = html.replace('<body data-pilot="true" data-staging="true">', '<body data-pilot="true" data-staging="true"><script id="staging-places" type="application/json">' + catalog + '</script>', 1)
        return self.respond(200, html.encode(), "text/html; charset=utf-8")

    def static(self, path):
        asset = map_assets.asset(path)
        if asset:
            _, headers, data = asset
            self.respond(200, data, headers["Content-Type"], csp=headers.get("Content-Security-Policy", CSP))
            return True
        if path in ("/manifest.webmanifest", "/app-icon.svg"):
            file = ROOT / "web" / path[1:]
        elif path in ("/mobile", "/mobile/"):
            file = self.server.dist / "index.html"
        elif path.startswith("/_expo/") or path.startswith("/assets/") or path == "/favicon.ico":
            file = (self.server.dist / path[1:]).resolve()
            if self.server.dist not in file.parents:
                return False
        else:
            return False
        if not file.is_file():
            raise Problem(404, "Asset unavailable")
        data = file.read_bytes()
        if path in ("/mobile", "/mobile/"):
            data = data.replace(b"<body>", b'<body data-staging="true">', 1)
        self.respond(200, data, mimetypes.guess_type(file.name)[0] or "application/octet-stream")
        return True

    def geo(self, parts):
        # No geocoder network adapter. Reverse lookup is intentionally unavailable.
        self.authenticate(False)
        if parts.path != "/geo/api/":
            raise Problem(403, "Device location and reverse geocoding disabled")
        q = parse_qs(parts.query).get("q", [""])[0].strip().lower()
        if not 2 <= len(q) <= 80:
            raise Problem(400, "Enter a fixture area or label")
        features = [{"type":"Feature","geometry":{"type":"Point","coordinates":[p["lon"],p["lat"]]},
                     "properties":{"name":p["label"],"city":p["area"],"source":"synthetic"}}
                    for p in PLACES.values() if q in (p["label"]+" "+p["area"]).lower()][:6]
        return self.respond(200, {"type":"FeatureCollection","features":features})

    def run_request(self):
        if self.server.pg_runtime is not None:
            from backend.postgres_protected_preview import serve_preview_request
            return serve_preview_request(self, self.server.pg_runtime)
        p = self.validate()
        path = p.path
        get = self.command == "GET"
        body = self.body()
        if get and path == "/health" and not p.query:
            # Minimal readiness only; no actor/ride/database details.
            with sqlite3.connect(f"file:{self.server.market.path}?mode=ro", uri=True, timeout=1) as db:
                db.execute("SELECT n FROM store_generation WHERE id=1").fetchone()
            return self.respond(200, {"status":"ok","synthetic":True})
        if get and not p.query and path in PAGES:
            return self.page(path)
        if get and not p.query and self.static(path):
            return
        if not self.server.api_budget.take():
            raise Problem(429, "Preview rate limited")
        if not get and path == "/auth/login" and not p.query:
            if not self.server.login_budget.take():
                raise Problem(429, "Login rate limited")
            if set(body) != {"username", "password"}:
                raise Problem(400, "Invalid login fields")
            # Existing cookie revoked first on a successful account transition.
            old = self.token()
            status, result = self.server.market.pilot_dispatch("POST", path, None, body)
            if status == 200:
                token = result.pop("token")
                if ACCOUNTS.get(result["account"]["username"]) != result["account"]["role"]:
                    raise Problem(403, "Tester access denied")
                if old:
                    try:
                        self.server.market.pilot_dispatch("POST", "/auth/logout", old, {})
                    except Problem:
                        pass
                result["token"] = self.marker(token)  # CSRF/session binding, NOT the credential
                return self.respond(status, result, cookie=self.cookie(token))
            return self.respond(status, result)
        if get and path.startswith("/geo/"):
            return self.geo(p)
        token, account = self.authenticate()
        if path.startswith("/admin/") and account["role"] != "reviewer":
            raise Problem(403, "Reviewer required")
        if p.query and not (get and ADMIN_PATTERN.fullmatch(path)):
            raise Problem(400, "Unexpected query")
        if get:
            allowed = path in READ or READ_PATTERN.fullmatch(path) or ADMIN_PATTERN.fullmatch(path)
        else:
            allowed = path in WRITE or WRITE_PATTERN.fullmatch(path)
        if not allowed:
            raise Problem(403, "Not enabled in protected synthetic preview")
        status, value = self.server.market.pilot_dispatch(self.command, self.path, token, synthetic_body(path, body))
        if get and status == 200 and path.endswith("/route-preview"):
            value = route_preview(value, None)
        return self.respond(status, value, cookie=self.cookie() if path == "/auth/logout" else None)

    def handle_request(self):
        try:
            self.run_request()
        except Problem as exc:
            # Domain messages are controlled; never render arbitrary exception text.
            self.respond(exc.status, {"error": exc.message})
        except (ValueError, TypeError, OverflowError, RecursionError, KeyError):
            self.respond(400, {"error": "Invalid request"})
        except sqlite3.Error:
            self.respond(503, {"error": "Synthetic storage unavailable"})
        except (OSError, TimeoutError):
            self.close_connection = True

    do_GET = do_POST = handle_request

def data_profile(env):
    # Backward-compatible SQLite default. A mistyped or omitted PG profile
    # must not accidentally provision or open the ordinary SQLite store.
    profile = env.get("STAGING_DATA_PROFILE", "sqlite")
    if profile not in ("sqlite", "postgres-core-test"):
        raise ValueError("Invalid protected data profile")
    if profile == "sqlite" and any(key.startswith("STAGING_PG_") for key in env):
        raise ValueError("Mixed protected data profiles")
    return profile


def main():
    os.umask(0o077)
    config = Config.load(os.environ)
    profile = data_profile(os.environ)
    dist = ROOT / "mobile" / "dist"
    runtime = None
    try:
        if profile == "postgres-core-test":
            from backend.postgres_protected_preview import open_preview_runtime
            # Validate profile, isolated services and fixtures before listening.
            # Do not provision SQLite or require the unrelated Expo bundle.
            runtime = open_preview_runtime(os.environ)
            market = None
        else:
            passwords = credentials(os.environ)
            configure_synthetic()
            if not (dist / "index.html").is_file():
                raise ValueError("Build locked Expo web assets before starting")
            market = provision(os.environ.get("STAGING_DATA_DIR", "/data"), passwords)
        with StagingServer(config, market, dist, pg_runtime=runtime) as server:
            def stop(signum, frame):
                Thread(target=server.shutdown, daemon=True).start()
            signal.signal(signal.SIGTERM, stop)
            signal.signal(signal.SIGINT, stop)
            print("Protected synthetic staging ready", flush=True)
            server.serve_forever()
    finally:
        if runtime is not None:
            runtime.close()

if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, RuntimeError, sqlite3.Error, Problem):
        raise SystemExit("Staging startup rejected; check protected configuration, assets and isolated storage") from None
