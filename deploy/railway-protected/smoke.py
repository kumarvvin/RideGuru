# SPDX-License-Identifier: AGPL-3.0-only
"""Smoke checks for a protected RideGuru PostgreSQL test runtime (#250). Read-only, synthetic accounts only.

  python3 -I deploy/railway-protected/smoke.py --base http://127.0.0.1:8090 [--host HOST] [--expect-dataset ID]

Optionally signs in as one synthetic passenger when RIDEGURU_SMOKE_RIDER_PASSWORD is set in the
environment (never on the command line) and checks the map data and a vector tile. It changes nothing
except that test session, which it signs out again. It contacts only --base.

Behind Railway's edge (STAGING_MODE=railway-edge, #253) it first checks that pages and the API refuse
a caller without the gate, then passes the gate with RIDEGURU_SMOKE_ACCESS_CODE (environment only).

Exit code 0 when every check passes; each check prints one line.
"""
import argparse
from http.client import HTTPConnection, HTTPSConnection
import json
import os
import sys
from urllib.parse import urlencode, urlsplit

GEO_OFF = ("geolocation=()",)
# /driver may allow same-origin geolocation for opt-in trip sharing (#249); never any other origin.
GEO_DRIVER = ("geolocation=()", "geolocation=(self)")


class Smoke:
    def __init__(self, base, host=None):
        u = urlsplit(base)
        if u.scheme not in ("http", "https") or not u.hostname or u.path not in ("", "/"):
            raise SystemExit("--base must be http(s)://host[:port]")
        self.https = u.scheme == "https"
        self.netloc, self.host = u.netloc, host or u.netloc
        self.origin = f"{u.scheme}://{self.host}"
        self.cookie = self.csrf = None
        self.gate = None
        self.failed = 0

    def request(self, method, path, body=None, form=None):
        conn = (HTTPSConnection if self.https else HTTPConnection)(self.netloc, timeout=15)
        headers = {"Host": self.host}
        if body is not None:
            headers.update({"Content-Type": "application/json", "Origin": self.origin})
        if form is not None:
            headers.update({"Content-Type": "application/x-www-form-urlencoded", "Origin": self.origin})
        cookies = "; ".join(c for c in (self.gate, self.cookie) if c)
        if cookies:
            headers["Cookie"] = cookies
        if self.csrf:
            headers["Authorization"] = "Bearer " + self.csrf
        try:
            data = urlencode(form) if form is not None else None if body is None else json.dumps(body)
            conn.request(method, path, data, headers)
            r = conn.getresponse()
            return r.status, {k.lower(): v for k, v in r.getheaders()}, r.read()
        finally:
            conn.close()

    def check(self, name, ok, detail=""):
        print(("PASS " if ok else "FAIL ") + name + (f" ({detail})" if detail and not ok else ""))
        self.failed += 0 if ok else 1
        return ok

    def headers_ok(self, name, h, geolocation):
        self.check(name + ": no-store", h.get("cache-control") == "no-store", h.get("cache-control"))
        self.check(name + ": nosniff", h.get("x-content-type-options") == "nosniff")
        self.check(name + ": frame deny", h.get("x-frame-options") == "DENY")
        csp = h.get("content-security-policy", "")
        self.check(name + ": CSP without wildcard or outside hosts",
                   "default-src" in csp and "*" not in csp and "http" not in csp, csp)
        policy = (h.get("permissions-policy") or "").split(",")[0].strip()
        self.check(name + ": " + " or ".join(geolocation), policy in geolocation, h.get("permissions-policy"))
        if self.https:
            self.check(name + ": HSTS", "max-age=" in (h.get("strict-transport-security") or ""))

    def pass_gate(self):
        """#253: refused without the gate, then through it. Returns False when the runtime has no gate."""
        s, _, b = self.request("GET", "/app")
        if s != 401:
            return False
        self.check("page without the gate shows only the gate", b"Access code" in b and b"pg-preview" not in b)
        s, _, b = self.request("POST", "/pg-preview/map_status", {})
        self.check("API without the gate refused", s == 401 and b"GATE_REQUIRED" in b, f"{s} {b[:80]!r}")
        s, _, _ = self.request("POST", "/gate", form={"code": "not-the-code"})
        self.check("wrong access code refused", s in (401, 429), str(s))
        code = os.environ.get("RIDEGURU_SMOKE_ACCESS_CODE")
        if not self.check("RIDEGURU_SMOKE_ACCESS_CODE set for a gated runtime", bool(code)):
            raise SystemExit(1)
        s, h, _ = self.request("POST", "/gate", form={"code": code})
        cookie = h.get("set-cookie", "")
        ok = self.check("gate accepts the access code", s == 303 and cookie.startswith("__Host-rg_gate="), str(s))
        self.check("gate cookie HttpOnly, Secure, SameSite=Strict",
                   all(f in cookie for f in ("HttpOnly", "Secure", "SameSite=Strict", "Path=/")))
        if not ok:
            raise SystemExit(1)
        self.gate = cookie.split(";")[0]
        return True

    def run(self, expect_dataset=None):
        s, _, b = self.request("GET", "/health")
        self.check("health 200 ok", s == 200 and json.loads(b).get("status") == "ok", f"{s} {b[:80]!r}")
        self.pass_gate()
        for path, geo in (("/app", GEO_OFF), ("/driver", GEO_DRIVER), ("/workbench", GEO_OFF)):
            s, h, b = self.request("GET", path)
            if self.check(f"{path} 200 html", s == 200 and h.get("content-type", "").startswith("text/html"), str(s)):
                self.headers_ok(path, h, geo)
        s, _, _ = self.request("GET", "/admin")
        self.check("/admin served only when staff accounts are configured", s in (200, 403, 404), str(s))
        s, _, _ = self.request("POST", "/pg-preview/map_status", {})
        self.check("API refuses an anonymous call", s in (401, 403), str(s))
        s, _, _ = self.request("GET", "/map/tiles/17/0/0.mvt")
        self.check("tile outside the zoom range is 404", s == 404, str(s))
        s, _, _ = self.request("GET", "/.env")
        self.check("no stray files served", s in (403, 404), str(s))
        password = os.environ.get("RIDEGURU_SMOKE_RIDER_PASSWORD")
        if not password:
            print("SKIP signed-in checks (RIDEGURU_SMOKE_RIDER_PASSWORD not set)")
            return self.failed
        s, h, b = self.request("POST", "/pg-preview/login", {"username": "rider_one", "password": password})
        if not self.check("synthetic passenger signs in", s == 200, str(s)):
            return self.failed
        cookie = h.get("set-cookie", "")
        self.check("session cookie HttpOnly, SameSite=Strict", "HttpOnly" in cookie and "SameSite=Strict" in cookie)
        if self.https:
            self.check("session cookie __Host- and Secure", cookie.startswith("__Host-") and "Secure" in cookie)
        self.cookie, self.csrf = cookie.split(";")[0], json.loads(b)["csrf"]
        try:
            s, _, b = self.request("POST", "/pg-preview/map_status", {})
            m = json.loads(b) if s == 200 else {}
            self.check("map data available", m.get("available") is True, f"{s} {b[:120]!r}")
            if expect_dataset:
                self.check("map dataset is the published one", expect_dataset in b.decode(), b[:160].decode())
            s, _, _ = self.request("GET", "/map/tiles/10/240/421.mvt")
            self.check("Houston tile served", s in (200, 204), str(s))
            s, _, b = self.request("POST", "/pg-preview/place_search", {"q": "george bush intercontinental", "near": None})
            self.check("place search answers", s == 200, f"{s} {b[:80]!r}")
        finally:
            s, _, _ = self.request("POST", "/pg-preview/logout", {})
            self.check("signed out", s == 200, str(s))
        return self.failed


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--base", required=True)
    p.add_argument("--host", help="Host header, when it differs from --base (for example behind a local port map)")
    p.add_argument("--expect-dataset", help="dataset_id the runtime must serve")
    a = p.parse_args(argv)
    failed = Smoke(a.base, a.host).run(a.expect_dataset)
    print("SMOKE " + ("OK" if not failed else f"FAILED ({failed})"))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
