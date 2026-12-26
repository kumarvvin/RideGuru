# SPDX-License-Identifier: AGPL-3.0-only
"""#253 protected staging behind Railway's edge, on real PostgreSQL 16 and Redis 7.

The boundary is authenticated ingress in the application: nothing but /health and the gate page
answers without a gate cookie, and no decision depends on the client address or forwarded headers.
PostgreSQL and Redis must be *.railway.internal names that resolve only to private addresses.

Test harness, stated: the services run on loopback, so the positive tests resolve the internal
names to 127.0.0.1 and add 127.0.0.0/8 to the private-address allowlist, and they report the
connected role as least-privileged (CI's service role is a superuser by its definition). Every one
of those three checks also has its own negative test here against the real, unpatched rules.
"""
import contextlib
from http.client import HTTPConnection
import importlib.util
import io
import ipaddress
import json
import os
import secrets
import socket
import subprocess
import sys
from threading import Thread
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from urllib.parse import urlsplit, urlunsplit

try:
    import psycopg  # noqa: F401  (the basic test job has no database packages)
    HAVE_PSYCOPG = True
except ImportError:
    HAVE_PSYCOPG = False
import test_pg_redis_dispatch as dispatch
import test_pg_redis_preview_http as preview_http
import test_redis_geo_presence as geo_tests
import test_pg_redis_deploy_smoke as smoke_tests
from test_postgres_preview_contract import preview_env
from backend import postgres_protected_preview as pp
from backend import staging_gate
from backend.postgres_protected_preview import PreviewSettings, PreviewStartupError, open_preview_runtime
from staging import Budget, Config, StagingServer

ROOT = Path(__file__).resolve().parents[1]
HOST = "rideguru-test.up.railway.app"
PG_HOST, REDIS_HOST = "postgres.railway.internal", "redis.railway.internal"
ACCESS = "Gq7-xV2pLm9rT4kWz8bN3cYh6sJd5fQe1uA"      # synthetic, test only
COMMIT = "4f0c9d2e8b7a6c5d4e3f2a1b0c9d8e7f6a5b4c3d"
LOOPBACK = ipaddress.ip_network("127.0.0.0/8")


def railway_env(base):
    """A complete railway-private environment built from a working loopback test environment."""
    parts = urlsplit(base["STAGING_PG_DSN"])
    netloc = parts.netloc.rsplit("@", 1)
    port = ":" + parts.port.__str__() if parts.port else ""
    dsn = urlunsplit((parts.scheme, f"{netloc[0]}@{PG_HOST}{port}", parts.path, "sslmode=disable", ""))
    env = {k: v for k, v in base.items() if k != "STAGING_MODE"}
    env.update(STAGING_MODE="railway-edge", STAGING_PG_NETWORK="railway-private", STAGING_HOST=HOST,
               STAGING_PG_DSN=dsn, STAGING_PG_REDIS_HOST=REDIS_HOST, STAGING_ACCESS_CODE=ACCESS,
               STAGING_RELEASE_APPROVED="reviewed-protected-preview", STAGING_RELEASE_COMMIT=COMMIT,
               RAILWAY_GIT_COMMIT_SHA=COMMIT, RAILWAY_ENVIRONMENT_NAME="protected-test", PORT="8080")
    return env


def rejected(fn):
    try:
        fn()
    except (PreviewStartupError, ValueError):
        return True
    return False


class RailwayBoundaryConfigTests(unittest.TestCase):
    """Configuration refusals: no services needed."""
    def env(self, **changes):
        env = railway_env({**preview_env("rg_test_preview_boundary"),
                           "STAGING_PG_DSN": "postgresql://rideguru_test:synthetic-x@127.0.0.1/rideguru_test"})
        for k, v in changes.items():
            if v is None:
                env.pop(k, None)
            else:
                env[k] = v
        return env

    def both(self, env):
        """True when both the listener config and the profile settings accept the environment."""
        return not rejected(lambda: Config.load(env)) and not rejected(lambda: PreviewSettings.load(env))

    def test_valid_configuration_and_no_secret_in_repr(self):
        env = self.env()
        config, settings = Config.load(env), PreviewSettings.load(env)
        self.assertEqual((config.mode, config.origin, config.cookie), ("railway-edge", "https://" + HOST,
                                                                       "__Host-rg_stage"))
        self.assertTrue(config.tls)
        self.assertIsNone(config.proxy)
        self.assertEqual((settings.network, settings.redis_host), ("railway-private", REDIS_HOST))
        self.assertNotIn(ACCESS, repr(config))
        self.assertNotIn(staging_gate.key(ACCESS).hex(), repr(config))

    def test_each_safeguard_refuses_its_violation(self):
        weak = ["a" * 40, "Short-but-varied-1", "has spaces in it but is long enough 12345", "Ünïcödé" * 6]
        cases = {
            "CIDR set": dict(STAGING_PROXY_CIDR="100.64.0.0/10"),
            "https-proxy with railway-private": dict(STAGING_MODE="https-proxy"),
            "local with railway-private": dict(STAGING_MODE="local"),
            "railway-edge with loopback": dict(STAGING_PG_NETWORK="loopback"),
            "railway-edge without network": dict(STAGING_PG_NETWORK=None),
            "unknown network": dict(STAGING_PG_NETWORK="public"),
            "no release approval": dict(STAGING_RELEASE_APPROVED=None),
            "wrong release approval": dict(STAGING_RELEASE_APPROVED="yes"),
            "no release commit": dict(STAGING_RELEASE_COMMIT=None),
            "short commit": dict(STAGING_RELEASE_COMMIT=COMMIT[:12], RAILWAY_GIT_COMMIT_SHA=COMMIT[:12]),
            "uppercase commit": dict(STAGING_RELEASE_COMMIT=COMMIT.upper(), RAILWAY_GIT_COMMIT_SHA=COMMIT.upper()),
            "other running commit": dict(RAILWAY_GIT_COMMIT_SHA="0" * 40),
            "not a GitHub deployment": dict(RAILWAY_GIT_COMMIT_SHA=None),
            "no environment name": dict(RAILWAY_ENVIRONMENT_NAME=None),
            "production environment": dict(RAILWAY_ENVIRONMENT_NAME="production"),
            "prod-like environment": dict(RAILWAY_ENVIRONMENT_NAME="Staging-PROD-copy"),
            "parity mode": dict(RIDEGURU_MODE="STAGING"),
            "production switch": dict(PRODUCTION_ENABLED="true"),
            "ambient libpq": dict(PGHOST="db.example.com"),
            "port-only flag": dict(STAGING_LOCAL_PORT_ONLY="yes"),
            "SQLite secrets": dict(STAGING_TEST_PASSWORDS="{}"),
            "no access code": dict(STAGING_ACCESS_CODE=None),
            "public Redis": dict(STAGING_PG_REDIS_HOST="redis.example.com"),
            "Redis IP literal": dict(STAGING_PG_REDIS_HOST="10.1.2.3"),
            "Redis public proxy": dict(STAGING_PG_REDIS_HOST="shuttle.proxy.rlwy.net"),
            "no Redis host": dict(STAGING_PG_REDIS_HOST=None),
            "bad host": dict(STAGING_HOST="127.0.0.1:8080"),
        }
        for i, code in enumerate(weak):
            cases[f"weak access code {i}"] = dict(STAGING_ACCESS_CODE=code)
        self.assertTrue(self.both(self.env()))
        for name, change in cases.items():
            with self.subTest(name):
                self.assertFalse(self.both(self.env(**change)))
        # The access code must differ from every other secret.
        env = self.env()
        rider = json.loads(env["STAGING_PG_TEST_PASSWORDS"])["rider_one"]
        long_rider = rider + "Zq9"
        self.assertTrue(rejected(lambda: PreviewSettings.load(self.env(
            STAGING_PG_TEST_PASSWORDS=json.dumps({**json.loads(env["STAGING_PG_TEST_PASSWORDS"]), "rider_one": ACCESS})))))
        self.assertTrue(rejected(lambda: PreviewSettings.load(self.env(STAGING_PG_REDIS_PASSWORD=ACCESS))))
        self.assertNotEqual(long_rider, ACCESS)

    def test_loopback_profile_is_unchanged_and_refuses_railway_settings(self):
        base = preview_env("rg_test_preview_boundary")
        self.assertEqual(PreviewSettings.load(base).network, "loopback")
        for extra in ("STAGING_PG_REDIS_HOST", "STAGING_ACCESS_CODE", "STAGING_RELEASE_COMMIT",
                      "STAGING_RELEASE_APPROVED", "STAGING_PROXY_CIDR"):
            with self.subTest(extra):
                self.assertTrue(rejected(lambda: PreviewSettings.load({**base, extra: "x" * 40})))
        # The loopback DSN rules are exactly as before.
        if HAVE_PSYCOPG:
            self.assertTrue(rejected(lambda: pp._pg_parameters("host=postgres.railway.internal dbname=rideguru_test "
                                                               "user=rideguru_test password=x")))

    @unittest.skipUnless(HAVE_PSYCOPG, "psycopg parses the connection string")
    def test_database_parameters_and_private_resolution(self):
        ok = "host=postgres.railway.internal port=5432 dbname=rideguru_test user=rideguru_test password=x"
        private = lambda *answers: patch.object(pp, "_resolve", lambda host: list(answers))
        with private("10.250.1.7", "fd12:3456::7"):
            params = pp._pg_parameters(ok, "railway-private")
        self.assertEqual((params["host"], params["hostaddr"], params["sslmode"]),
                         ("postgres.railway.internal", "10.250.1.7", "require"))      # pinned, TLS by default
        with private("fd12:3456::7"):
            self.assertEqual(pp._pg_parameters(ok + " sslmode=disable", "railway-private")["hostaddr"], "fd12:3456::7")
        with private("100.70.0.9"):
            self.assertEqual(pp._pg_parameters(ok, "railway-private")["hostaddr"], "100.70.0.9")
        bad_dsn = {
            "public host": ok.replace("postgres.railway.internal", "db.example.com"),
            "public proxy": ok.replace("postgres.railway.internal", "shuttle.proxy.rlwy.net"),
            "IP literal": ok.replace("postgres.railway.internal", "10.0.0.5"),
            "two hosts": ok.replace("postgres.railway.internal", "a.railway.internal,b.railway.internal"),
            "hostaddr": ok + " hostaddr=10.0.0.5",
            "options": ok + " options=-csearch_path=public",
            "service": ok + " service=prod",
            "prefer": ok + " sslmode=prefer",
            "allow": ok + " sslmode=allow",
            "superuser name": ok.replace("user=rideguru_test", "user=postgres"),
            "other database": ok.replace("dbname=rideguru_test", "dbname=railway"),
            "no password": ok.replace(" password=x", ""),
        }
        for name, dsn in bad_dsn.items():
            with self.subTest(name), private("10.0.0.5"):
                self.assertTrue(rejected(lambda: pp._pg_parameters(dsn, "railway-private")))
        for name, answers in {"public": ["8.8.8.8"], "mixed": ["10.0.0.5", "8.8.8.8"], "loopback": ["127.0.0.1"],
                              "link-local": ["169.254.1.1"], "public v6": ["2001:4860::8888"], "none": []}.items():
            with self.subTest(name), private(*answers):
                self.assertTrue(rejected(lambda: pp._private_address("postgres.railway.internal")))
        def unresolvable(host):
            raise socket.gaierror()
        with patch.object(pp, "_resolve", unresolvable):
            self.assertTrue(rejected(lambda: pp._private_address("postgres.railway.internal")))

    def test_listener_refuses_edge_without_the_private_postgres_profile(self):
        config = Config(0, "railway-edge", HOST, None, staging_gate.key(ACCESS))
        with self.assertRaises(ValueError):
            StagingServer(config, None, ".")                          # SQLite is never served at the edge

        class Loopback:
            network = "loopback"
        with self.assertRaises(ValueError):
            StagingServer(config, None, ".", pg_runtime=Loopback())
        class Private:
            network = "railway-private"
        with self.assertRaises(ValueError):
            StagingServer(Config(0, "https-proxy", HOST, ipaddress.ip_network("10.0.0.0/24")), None, ".",
                          pg_runtime=Private())

    def test_gate_cookie_primitives(self):
        key = staging_gate.key(ACCESS)
        now = int(time.time())
        value = staging_gate.mint(key, HOST, now)
        self.assertTrue(staging_gate.valid(key, HOST, value, now))
        self.assertFalse(staging_gate.valid(key, "other.up.railway.app", value, now))
        self.assertFalse(staging_gate.valid(staging_gate.key(ACCESS + "x"), HOST, value, now))    # rotated
        self.assertFalse(staging_gate.valid(key, HOST, value, now + staging_gate.LIFETIME_S))       # expired
        self.assertFalse(staging_gate.valid(key, HOST, staging_gate.mint(key, HOST, now + 3600), now))  # future
        forged = value[:-1] + ("0" if value[-1] != "0" else "1")
        self.assertFalse(staging_gate.valid(key, HOST, forged, now))
        self.assertFalse(staging_gate.valid(key, HOST, "v1.junk", now))
        self.assertFalse(staging_gate.valid(None, HOST, value, now))
        self.assertTrue(staging_gate.accepts(key, ACCESS))
        self.assertFalse(staging_gate.accepts(key, ACCESS[:-1]))
        self.assertFalse(staging_gate.accepts(key, "x" * 500))


@unittest.skipUnless(dispatch.REQUIRED or (dispatch.DSN and geo_tests.BIN), "Both isolated services required")
class RailwayBoundaryServiceTests(preview_http.PreviewCompositionTests):
    def harness(self):
        """Loopback stands in for Railway's private network (see the module docstring)."""
        names = {PG_HOST, REDIS_HOST}
        resolve = lambda host: ["127.0.0.1"] if host in names else (_ for _ in ()).throw(socket.gaierror())
        for p in (patch.object(pp, "_resolve", resolve),
                  patch.object(pp, "_PRIVATE_NETS", pp._PRIVATE_NETS + (LOOPBACK,)),
                  patch.object(pp, "_role_privileges", lambda cur: (False,) * 5)):
            p.start()
            self.addCleanup(p.stop)

    def env(self):
        return railway_env(self._startup_env())

    def serve(self, env):
        runtime = open_preview_runtime(env)
        self.addCleanup(runtime.close)
        gate = Config.load(env).gate
        server = StagingServer(Config(0, "railway-edge", HOST, None, gate), None, ".", pg_runtime=runtime)
        server.config = Config(server.server_port, "railway-edge", HOST, None, gate)
        Thread(target=server.serve_forever, daemon=True).start()

        def stop():
            server.shutdown()
            server.server_close()
        self.addCleanup(stop)
        return runtime, server

    def call(self, server, method, path, body=None, headers=None, content_type="application/json"):
        h = {"Host": HOST}
        if method == "POST":
            h["Origin"] = "https://" + HOST
        if body is not None:
            h["Content-Type"] = content_type
        h.update(headers or {})
        h = {k: v for k, v in h.items() if v is not None}
        conn = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
        try:
            data = body if isinstance(body, (bytes, type(None))) else (
                body.encode() if isinstance(body, str) else json.dumps(body).encode())
            conn.request(method, path, data, h)
            r = conn.getresponse()
            return r.status, r.read(), {k.lower(): v for k, v in r.getheaders()}
        finally:
            conn.close()

    def gate(self, server, code=ACCESS):
        status, _, h = self.call(server, "POST", "/gate", "code=" + code,
                                 content_type="application/x-www-form-urlencoded")
        return status, h

    # --- tests -------------------------------------------------------------------------------------
    def test_real_startup_without_harness_refuses_and_leaks_nothing(self):
        """The real process, unpatched: names outside Railway do not resolve to private addresses."""
        env = self.env()
        child = {k: v for k, v in os.environ.items() if not k.startswith(("STAGING_", "RAILWAY_", "PG"))}
        child.update(env)
        for dsn_host in (PG_HOST, "localhost"):
            run = subprocess.run([sys.executable, "-I", str(ROOT / "staging.py")], cwd=ROOT, capture_output=True,
                                 text=True, timeout=60,
                                 env={**child, "STAGING_PG_DSN": env["STAGING_PG_DSN"].replace(PG_HOST, dsn_host)})
            with self.subTest(dsn_host):
                self.assertNotEqual(run.returncode, 0)
                self.assertNotIn("staging ready", run.stdout)
                output = run.stdout + run.stderr
                for secret in (ACCESS, env["STAGING_PG_REDIS_PASSWORD"], env["STAGING_PG_PICKUP_KEY"],
                               *json.loads(env["STAGING_PG_TEST_PASSWORDS"]).values()):
                    self.assertNotIn(secret, output)

    def test_real_role_and_unprotected_redis_are_refused(self):
        env = self.env()
        names = {PG_HOST, REDIS_HOST}
        resolve = lambda host: ["127.0.0.1"] if host in names else []
        with patch.object(pp, "_resolve", resolve), \
                patch.object(pp, "_PRIVATE_NETS", pp._PRIVATE_NETS + (LOOPBACK,)):
            # The real privilege query against the real connected role.
            params = pp._pg_parameters(env["STAGING_PG_DSN"], "railway-private")
            with psycopg.connect(**params) as conn, conn.cursor() as cur:
                real = pp._role_privileges(cur)
            self.assertEqual(len(real), 5)
            self.assertTrue(all(isinstance(v, bool) for v in real))
            if any(real):          # CI's service role is a superuser, and locally it may be CREATEDB
                with self.assertRaises(PreviewStartupError) as ctx:
                    open_preview_runtime(env)
                self.assertEqual(str(ctx.exception), "PREVIEW_DATABASE_REJECTED")
            for flags in [(True, False, False, False, False), (False, False, True, False, False),
                          (False, False, False, False, True)]:
                with patch.object(pp, "_role_privileges", lambda cur, f=flags: f), \
                        self.assertRaises(PreviewStartupError):
                    open_preview_runtime(env)
            # A Redis that accepts commands without a password is refused.
            with socket.socket() as s:
                s.bind(("127.0.0.1", 0))
                port = s.getsockname()[1]
            open_redis = subprocess.Popen([geo_tests.BIN, "--bind", "127.0.0.1", "--port", str(port), "--save", "",
                                           "--appendonly", "no"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.addCleanup(open_redis.wait, 10)
            self.addCleanup(open_redis.terminate)
            for _ in range(50):
                try:
                    socket.create_connection(("127.0.0.1", port), .2).close()
                    break
                except OSError:
                    time.sleep(.1)
            with patch.object(pp, "_role_privileges", lambda cur: (False,) * 5), \
                    self.assertRaises(PreviewStartupError) as ctx:
                open_preview_runtime({**env, "STAGING_PG_REDIS_PORT": str(port)})
            self.assertEqual(str(ctx.exception), "PREVIEW_CACHE_UNPROTECTED")

    def test_nothing_but_health_and_gate_answers_without_the_gate_and_before_any_data_access(self):
        self.harness()
        env = self.env()
        pw = json.loads(env["STAGING_PG_TEST_PASSWORDS"])
        runtime, server = self.serve(env)
        real_connect, real_command = psycopg.connect, runtime._client.execute_command
        touched = []
        patch.object(psycopg, "connect", lambda *a, **k: touched.append("pg") or real_connect(*a, **k)).start()
        self.addCleanup(patch.stopall)
        runtime._client.execute_command = lambda *a, **k: touched.append("redis") or real_command(*a, **k)
        key = staging_gate.key(ACCESS)
        now = int(time.time())
        cookies = {
            "none": None,
            "forged": "__Host-rg_gate=" + staging_gate.mint(key, HOST)[:-4] + "beef",
            "expired": "__Host-rg_gate=" + staging_gate.mint(key, HOST, now - staging_gate.LIFETIME_S - 5),
            "other host": "__Host-rg_gate=" + staging_gate.mint(key, "other.up.railway.app"),
            "other code": "__Host-rg_gate=" + staging_gate.mint(staging_gate.key(ACCESS + "-old"), HOST),
            "wrong name": "rg_gate=" + staging_gate.mint(key, HOST),
        }
        spoof = {"X-Forwarded-Proto": "https", "X-Forwarded-For": "100.64.0.1", "X-Forwarded-Host": HOST,
                 "Forwarded": "for=100.64.0.1;proto=https"}
        requests = [("GET", "/", None), ("GET", "/driver", None), ("GET", "/admin", None), ("GET", "/workbench", None),
                    ("GET", "/map/tiles/10/240/421.mvt", None), ("GET", "/map/status", None),
                    ("POST", "/pg-preview/login", {"username": "rider_one", "password": pw["rider_one"]}),
                    ("POST", "/pg-preview/history", {"limit": 1})]
        for label, cookie in cookies.items():
            for method, path, body in requests:
                with self.subTest(cookie=label, path=path):
                    plain = self.call(server, method, path, body, {"Cookie": cookie})
                    spoofed = self.call(server, method, path, body, {"Cookie": cookie, **spoof})
                    self.assertEqual(plain[0], 401)
                    self.assertEqual((plain[0], plain[1]), (spoofed[0], spoofed[1]))   # headers change nothing
                    if path in ("/", "/driver", "/admin", "/workbench"):
                        self.assertIn(b"Access code", plain[1])
                        self.assertNotIn(b"pg-preview", plain[1])                       # no app content
                    else:
                        self.assertEqual(json.loads(plain[1]), {"error": "GATE_REQUIRED"})
        self.assertEqual(touched, [])                     # no database or Redis access without the gate
        # The exact Host is still required, spoofed forwarding or not.
        self.assertEqual(self.call(server, "GET", "/", None, {"Host": "evil.example.com", **spoof})[0], 403)
        # Readiness only, for any Host (Railway's health check uses its own), without the gate.
        for host in (HOST, "healthcheck.railway.app"):
            status, body, h = self.call(server, "GET", "/health", None, {"Host": host})
            self.assertEqual((status, json.loads(body)), (200, {"status": "ok", "synthetic": True}))
            self.assertIn("max-age", h.get("strict-transport-security", ""))

    def test_gate_rules_budget_rotation_and_cookie_flags(self):
        self.harness()
        runtime, server = self.serve(self.env())
        form = "application/x-www-form-urlencoded"
        self.assertEqual(self.call(server, "GET", "/gate")[0], 200)
        status, body, _ = self.call(server, "POST", "/gate", "code=wrong-code", content_type=form)
        self.assertEqual(status, 401)
        self.assertIn(b"not accepted", body)
        for name, kwargs in {
                "json body": dict(body=json.dumps({"code": ACCESS}), content_type="application/json"),
                "too large": dict(body="code=" + "x" * 300, content_type=form),
                "empty": dict(body=b"", content_type=form)}.items():
            with self.subTest(name):
                self.assertEqual(self.call(server, "POST", "/gate", **kwargs)[0], 400)
        self.assertEqual(self.call(server, "POST", "/gate", "code=" + ACCESS + "&code=x", content_type=form)[0], 401)
        self.assertEqual(self.call(server, "POST", "/gate", "code=" + ACCESS + "&next=/x", content_type=form)[0], 401)
        self.assertEqual(self.call(server, "POST", "/gate", "code=" + ACCESS, content_type=form,
                                   headers={"Sec-Fetch-Site": "cross-site"})[0], 403)
        self.assertEqual(self.call(server, "POST", "/gate", "code=" + ACCESS, content_type=form,
                                   headers={"Origin": "https://evil.example.com"})[0], 403)
        self.assertEqual(self.call(server, "POST", "/gate", "code=" + ACCESS, content_type=form,
                                   headers={"Origin": None})[0], 403)
        status, h = self.gate(server)
        self.assertEqual((status, h.get("location")), (303, "/"))
        cookie = h["set-cookie"]
        for flag in ("__Host-rg_gate=", "Path=/", "HttpOnly", "Secure", "SameSite=Strict", "Max-Age=43200"):
            self.assertIn(flag, cookie)
        gated = cookie.split(";")[0]
        self.assertEqual(self.call(server, "GET", "/", None, {"Cookie": gated})[0], 200)
        # Rotating the access code revokes every existing gate.
        server.config = Config(server.server_port, "railway-edge", HOST, None,
                               staging_gate.key(ACCESS + "-rotated"))
        self.assertEqual(self.call(server, "GET", "/", None, {"Cookie": gated})[0], 401)
        # Guessing is bounded by the shared, global budget (not per address).
        server.login_budget = Budget(3, 60)
        codes = [self.call(server, "POST", "/gate", "code=guess", content_type=form)[0] for _ in range(4)]
        self.assertEqual(codes, [401, 401, 401, 429])

    def test_gated_journey_readiness_and_restart(self):
        self.harness()
        manifest = smoke_tests.DeploySmokeTests.fixture_map(self)      # the synthetic map dataset
        env = self.env()
        pw = json.loads(env["STAGING_PG_TEST_PASSWORDS"])
        runtime, server = self.serve(env)
        _, h = self.gate(server)
        gated = h["set-cookie"].split(";")[0]
        status, body, h = self.call(server, "POST", "/pg-preview/login",
                                    {"username": "rider_one", "password": pw["rider_one"]}, {"Cookie": gated})
        self.assertEqual(status, 200, body)
        session = h["set-cookie"]
        for flag in ("__Host-rg_stage=", "HttpOnly", "Secure", "SameSite=Strict"):
            self.assertIn(flag, session)
        cookies = gated + "; " + session.split(";")[0]
        csrf = json.loads(body)["csrf"]
        # The gate does not replace sign-in or CSRF: without the marker the call is still refused.
        self.assertEqual(self.call(server, "POST", "/pg-preview/history", {"limit": 1}, {"Cookie": cookies})[0], 401)
        status, body, _ = self.call(server, "POST", "/pg-preview/history", {"limit": 1},
                                    {"Cookie": cookies, "Authorization": "Bearer " + csrf})
        self.assertEqual(status, 200, body)
        # The driver page keeps its same-origin-only geolocation for opt-in trip sharing (#249).
        _, _, h = self.call(server, "GET", "/driver", None, {"Cookie": gated})
        self.assertTrue(h["permissions-policy"].startswith("geolocation=(self)"))
        # Readiness covers Redis and the exact migration set, cached for 2 s.
        runtime.HEALTH_CACHE_S = 0
        self.assertTrue(runtime.ready())
        with patch.object(runtime._client, "ping", side_effect=ConnectionError()):
            self.assertFalse(runtime.ready())
            self.assertEqual(self.call(server, "GET", "/health")[0], 503)
        runtime._migrations = runtime._migrations + ["999_missing.sql"]
        self.assertFalse(runtime.ready())
        runtime._migrations = runtime._migrations[:-1]
        with patch.object(runtime.preview._db, "transaction", side_effect=OSError()):
            self.assertFalse(runtime.ready())
        self.assertEqual(self.call(server, "GET", "/health")[0], 200)
        # The deployment smoke check passes the gate and the signed-in journey (TLS is the edge's, so the
        # test speaks plain HTTP to the listener with the edge's https Origin).
        spec = importlib.util.spec_from_file_location("rg_smoke_edge", ROOT / "deploy" / "railway-protected" / "smoke.py")
        smoke = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(smoke)
        check = smoke.Smoke(f"http://127.0.0.1:{server.server_port}", HOST)
        check.origin = "https://" + HOST
        with patch.dict(os.environ, {"RIDEGURU_SMOKE_ACCESS_CODE": ACCESS, "RIDEGURU_SMOKE_RIDER_PASSWORD": pw["rider_one"]}), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            failed = check.run(expect_dataset=manifest["dataset_id"])
        self.assertEqual(failed, 0, out.getvalue())
        self.assertIn("PASS API without the gate refused", out.getvalue())
        self.assertIn("PASS gate accepts the access code", out.getvalue())
        # Restart with the same environment: same schema, ready, the gate still works.
        runtime.close()
        again = open_preview_runtime(env)
        self.addCleanup(again.close)
        self.assertTrue(again.ready())


def load_tests(loader, tests, pattern):
    suite = unittest.TestSuite()
    suite.addTests(loader.loadTestsFromTestCase(RailwayBoundaryConfigTests))
    suite.addTests(loader.loadTestsFromNames([f"{__name__}.RailwayBoundaryServiceTests.{n}"
                                              for n in dir(RailwayBoundaryServiceTests)
                                              if n.startswith("test_") and n in RailwayBoundaryServiceTests.__dict__]))
    return suite


if __name__ == "__main__":
    unittest.main()
