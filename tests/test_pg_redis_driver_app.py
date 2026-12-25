# SPDX-License-Identifier: AGPL-3.0-only
"""#210 driver app on Codex's protected PostgreSQL/Redis runtime (#202).

Runs the driver journey through the actual staging server and the protected HTTP
adapter, using exactly the requests web/driver-pg.html makes, then reads back what
PostgreSQL persisted. The browser run of the same page is tests/e2e_pg_driver_journey.py.
"""
from datetime import datetime, timedelta, timezone
from http.client import HTTPConnection
import json
from datetime import time as dtime
from zoneinfo import ZoneInfo
from pathlib import Path
import re
from threading import Thread
import time
import unittest

import test_pg_redis_preview_http as preview
from backend.postgres_protected_preview import _FIELDS, open_preview_runtime
from staging import Config, StagingServer

uid = preview.uid
PAGE = Path(__file__).resolve().parents[1] / "web" / "driver-pg.html"


class DriverClient:
    """The same HTTP requests the driver page sends: cookie session, CSRF bearer, JSON body."""
    def __init__(self, port, host):
        self.port, self.host = port, host

    def http(self, path, body=None, session=None, headers=None):
        h = {"Host": self.host}
        if body is not None:
            h.update({"Origin": "http://" + self.host, "Content-Type": "application/json"})
        if session:
            h.update({"Cookie": session[0], "Authorization": "Bearer " + session[1]})
        h.update(headers or {})
        conn = HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request("GET" if body is None else "POST", path,
                         body=None if body is None else json.dumps(body), headers=h)
            r = conn.getresponse()
            raw = r.read()
            data = json.loads(raw) if r.getheader("Content-Type") == "application/json" else raw
            return r.status, r, data
        finally:
            conn.close()

    def login(self, name, password):
        status, r, data = self.http("/pg-preview/login", {"username": name, "password": password})
        assert status == 200, data
        return r.getheader("Set-Cookie").split(";")[0], data["csrf"]

    def run(self, action, fields, session, expect=200):
        status, _, data = self.http("/pg-preview/" + action, fields, session)
        assert status == expect, (action, status, data)
        return data


class DriverAppTests(preview.PreviewCompositionTests):
    def serve(self):
        env = self._startup_env()
        runtime = open_preview_runtime(env)
        self.addCleanup(runtime.close)
        server = StagingServer(Config(0, "local", "127.0.0.1"), None, ".", pg_runtime=runtime)
        host = "127.0.0.1:" + str(server.server_port)
        server.config = Config(server.server_port, "local", host)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def stop():
            server.shutdown()
            server.server_close()
            thread.join(timeout=3)
        self.addCleanup(stop)
        self.runtime, self.pg_schema = runtime, env["STAGING_PG_SCHEMA"]
        return DriverClient(server.server_port, host), json.loads(env["STAGING_PG_TEST_PASSWORDS"])

    def rows(self, sql, args=()):
        with self.runtime.preview._db.transaction() as c:
            return c.execute(sql, args).fetchall()

    def test_page_calls_only_contract_actions_and_keeps_no_secrets(self):
        html = PAGE.read_text()
        used = set(re.findall(r'(?:api|change)\("([a-z_]+)"', html))
        used |= set(re.findall(r'const action=ride\.status==="RESERVED_TEST"\?"([a-z_]+)":"([a-z_]+)"', html)[0])
        self.assertTrue(used, "no actions found")
        self.assertLessEqual(used, set(_FIELDS), used - set(_FIELDS))
        # No invented operations, no SQLite routes, no browser storage of sessions.
        self.assertIn("decline_invitation", used)            # #229: the real command, never a local hide
        self.assertNotIn("decline", used)
        for banned in ("localStorage", "sessionStorage", "/requests/", "/api/", "document.cookie",
                       "innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function"):  # #223: text-only output
            self.assertNotIn(banned, html)

    def test_driver_page_served_only_under_protections(self):
        client, _ = self.serve()
        status, r, body = client.http("/driver")
        self.assertEqual(status, 200)
        self.assertIn(b"Driver sign-in", body)
        self.assertIn("frame-ancestors 'none'", r.getheader("Content-Security-Policy"))
        self.assertEqual(client.http("/driver", headers={"Host": "wrong.invalid"})[0], 403)
        self.assertEqual(client.http("/driver/extra")[0], 403)
        self.assertIn(b"<title>RideGuru \xc2\xb7 Ride</title>", client.http("/")[2])      # #243 passenger app
        self.assertIn(b"Protected PostgreSQL core test", client.http("/workbench")[2])  # Codex's workbench unchanged

    def test_driver_journey_over_http_and_persisted_rows(self):
        client, pw = self.serve()
        rider, driver = client.login("rider_one", pw["rider_one"]), client.login("driver_one", pw["driver_one"])
        run = client.run
        # Role boundaries the page relies on.
        run("driver_invitations", {}, rider, expect=403)
        run("history", {"limit": 5}, driver, expect=403)            # driver history: unsupported (passenger-only)
        self.assertEqual(client.http("/pg-preview/decline", {"ride_id": uid()}, driver)[2],
                         {"error": "Unknown action"})                 # decline: unsupported, never simulated
        # 1. Signed in: verified vehicle, then online at a test area.
        vehicles = run("driver_vehicles", {}, driver)["vehicles"]
        self.assertEqual(len(vehicles), 1)
        vehicle = vehicles[0]["vehicle_id"]
        lease = run("enable", {"consent_seconds": 120, "online_seconds": 60}, driver)
        self.assertEqual(run("driver_online_status", {}, driver)["publication"] in ("UNKNOWN", "NOT_PUBLISHED", "MISSING"), True)
        self.assertEqual(run("publish_catalog", {"location": "IAH", "epoch": lease["epoch"]}, driver)["cache_status"],
                         "UPDATED")
        # Passenger requests a ride (separate session).
        start = datetime.now(timezone.utc) + timedelta(seconds=6)
        ride = run("request", {"key": uid(), "start": start.isoformat(),
                               "end": (start + timedelta(hours=1)).isoformat(), "seats": 2}, rider)["ride_id"]
        online = run("driver_online_status", {}, driver)
        self.assertEqual((online["state"], online["publication"]), ("ACTIVE_LEASE", "CONFIRMED"))
        run("set_pickup", {"ride_id": ride, "version": 1, "pickup": "IAH", "mode": "NEARBY"}, rider)
        self.assertEqual(run("set_dropoff", {"ride_id": ride, "version": 1, "key": uid(), "dropoff": "Katy"}, rider)
                         ["version"], 1)
        # #229 A: a declined request disappears for this driver only; it can't be offered on afterwards.
        other_ride = run("request", {"key": uid(), "start": start.isoformat(),
                                     "end": (start + timedelta(hours=1)).isoformat(), "seats": 1}, rider)["ride_id"]
        run("set_pickup", {"ride_id": other_ride, "version": 1, "pickup": "IAH", "mode": "NEARBY"}, rider)
        self.assertEqual(run("discover", {"ride_id": other_ride, "version": 1, "limit": 2}, rider)["created"], 1)
        decline = {"ride_id": other_ride, "version": 1, "key": uid()}
        first = run("decline_invitation", decline, driver)
        self.assertEqual(run("decline_invitation", decline, driver)["declined_at"], first["declined_at"])
        run("decline_invitation", {"ride_id": other_ride, "version": 1, "key": uid()},
            client.login("rider_two", pw["rider_two"]), expect=403)
        self.assertNotIn(other_ride, [i["ride_id"] for i in run("driver_invitations", {}, driver)["invitations"]])
        self.assertGreaterEqual(client.http("/pg-preview/offer", {"ride_id": other_ride, "version": 1, "key": uid(),
                                                                  "fare_cents": 5000}, driver)[0], 400)
        self.assertEqual(run("discover", {"ride_id": ride, "version": 1, "limit": 2}, rider)["created"], 1)
        # 2. Invitation, then an offer (retried with the same key: one offer row).
        invites = run("driver_invitations", {}, driver)["invitations"]
        self.assertEqual([(i["ride_id"], i["pickup"], i["version"], i["dropoff"]) for i in invites],
                         [(ride, "IAH", 1, "Katy")])
        self.assertNotIn("contact_alias", invites[0])                # no passenger context before assignment
        offer_key = uid()
        offer = run("offer", {"ride_id": ride, "version": 1, "key": offer_key, "fare_cents": 7600}, driver)
        self.assertEqual(run("offer", {"ride_id": ride, "version": 1, "key": offer_key, "fare_cents": 7600}, driver)
                         ["offer_id"], offer["offer_id"])
        self.assertEqual(run("driver_ride", {"ride_id": ride}, driver)["status"], "REQUESTED")
        run("reserve", {"ride_id": ride, "version": 1, "key": uid(), "offer_id": offer["offer_id"]}, rider)
        # 3. Assigned ride.
        self.assertEqual(run("driver_ride", {"ride_id": ride}, driver)["status"], "RESERVED_TEST")
        run("assign", {"ride_id": ride, "version": 2, "key": uid(), "vehicle_id": vehicle}, driver)
        self.assertEqual(run("assignment", {"ride_id": ride}, driver)["fare_cents"], 7600)
        # #229 B: while heading to pickup the server gives the pickup target, the contact alias and readiness.
        view = run("driver_ride", {"ride_id": ride}, driver)
        self.assertEqual((view["navigation_target"], view["contact_alias"], view["readiness"], view["dropoff"]),
                         ({"kind": "PICKUP", "catalog": "IAH"}, "Test passenger (no contact relay)", "UNKNOWN", "Katy"))
        run("set_readiness", {"ride_id": ride, "version": 3, "key": uid(), "state": "COMING_OUT"}, rider)
        self.assertEqual(run("driver_ride", {"ride_id": ride}, driver)["readiness"], "COMING_OUT")
        run("set_readiness", {"ride_id": ride, "version": 3, "key": uid(), "state": "AT_CAR"}, driver, expect=403)
        # Re-login (the page keeps nothing): the recovery read returns the held ride with this
        # driver's own fare, the ride read carries the same fare, and the other driver sees none.
        driver = client.login("driver_one", pw["driver_one"])
        current = run("driver_current_rides", {"limit": 32}, driver)
        self.assertEqual([(r["ride_id"], r["status"], r["fare_cents"]) for r in current["rides"]],
                         [(ride, "ASSIGNED_TEST", 7600)])
        self.assertFalse(current["truncated"])
        self.assertEqual(run("driver_ride", {"ride_id": ride}, driver)["fare_cents"], 7600)
        other = client.login("driver_two", pw["driver_two"])
        self.assertEqual(run("driver_current_rides", {"limit": 32}, other)["rides"], [])
        # 4. Arrive, a wrong PIN (counted, not started), the right PIN, then complete.
        run("arrive", {"ride_id": ride, "version": 3, "key": uid()}, driver)
        view = run("driver_ride", {"ride_id": ride}, driver)         # arrival is a new version: readiness resets
        self.assertEqual((view["navigation_target"], view["readiness"]), (None, "UNKNOWN"))
        pin = run("issue_pickup_pin", {"ride_id": ride, "version": 4, "key": uid()}, rider)["pin"]
        time.sleep(max(0, (start - datetime.now(timezone.utc)).total_seconds()) + .1)
        wrong = "000000" if pin != "000000" else "111111"
        self.assertEqual(run("start_ride", {"ride_id": ride, "version": 4, "key": uid(), "pin": wrong}, driver)
                         ["status"], "PIN_DENIED")
        self.assertEqual(run("driver_ride", {"ride_id": ride}, driver)["status"], "ARRIVED_TEST")
        run("start_ride", {"ride_id": ride, "version": 4, "key": uid(), "pin": pin}, driver)
        view = run("driver_ride", {"ride_id": ride}, driver)         # in the trip: drop-off target, no contact
        self.assertEqual((view["navigation_target"], view["contact_alias"], view["readiness"]),
                         ({"kind": "DROPOFF", "catalog": "Katy"}, None, None))
        done = run("complete_ride", {"ride_id": ride, "version": 5, "key": uid()}, driver)
        self.assertEqual(done["payment_status"], "CAPTURED_TEST")
        # 5. Earnings read back from the completion record.
        receipt = run("completion_status", {"ride_id": ride}, driver)
        self.assertEqual((receipt["fare_cents"], receipt["payment_status"]), (7600, "CAPTURED_TEST"))
        run("completion_status", {"ride_id": ride}, client.login("driver_two", pw["driver_two"]), expect=404)

        # What PostgreSQL holds afterwards (documented in docs/POSTGRES_DRIVER_APP.md).
        self.assertEqual(self.rows("SELECT status, version FROM ride WHERE id=%s", (ride,)), [("COMPLETED_TEST", 6)])
        self.assertEqual([k for (k,) in self.rows("SELECT kind FROM audit_event WHERE ride_id=%s ORDER BY occurred_at, id",
                                                  (ride,))],
                         ["REQUESTED", "DROPOFF_SET", "OFFERED", "RESERVED_TEST", "PAYMENT_AUTHORIZED_TEST", "ASSIGNED_TEST",
                          "READINESS_SET", "ARRIVED_TEST", "PICKUP_PIN_ISSUED", "IN_PROGRESS_TEST", "COMPLETED_TEST",
                          "CAPTURE_RECORDED_TEST"])   # one OFFERED despite the same-key retry; PIN_DENIED adds none
        self.assertEqual(self.rows("SELECT count(*) FROM offer WHERE ride_id=%s", (ride,)), [(1,)])
        self.assertEqual(self.rows("SELECT status, fare_cents FROM reservation WHERE ride_id=%s", (ride,)),
                         [("COMPLETED_TEST", 7600)])
        # Dashboard (#221) after completion: server history with captured gross, vehicle status.
        dash = run("driver_dashboard", {"closed_limit": 10, "closed_before": None}, driver)
        self.assertEqual([(c["ride_id"], c["status"], c["fare_cents"], c["payment_status"], c["captured_gross_cents"])
                          for c in dash["closed"]], [(ride, "COMPLETED_TEST", 7600, "CAPTURED_TEST", 7600)])
        self.assertEqual((dash["schedule"], dash["counts"]["closed"], dash["closed_next"]), ([], 1, None))
        self.assertEqual([(v["vehicle_id"], v["ready"], v["verification_expired"]) for v in dash["vehicles"]],
                         [(vehicle, True, False)])
        run("driver_dashboard", {"closed_limit": 10, "closed_before": None}, rider, expect=403)
        self.assertEqual(self.rows("SELECT vehicle_id::text FROM synthetic_assignment_snapshot WHERE ride_id=%s",
                                   (ride,)), [(vehicle,)])
        self.assertEqual(self.rows("""SELECT attempts, consumed_at IS NOT NULL FROM pickup_pin p
                                      JOIN reservation r ON r.id=p.reservation_id WHERE r.ride_id=%s""", (ride,)),
                         [(1, True)])
        self.assertEqual(self.rows("SELECT count(*) FROM trip_start WHERE ride_id=%s", (ride,)), [(1,)])
        self.assertEqual(self.rows("""SELECT count(*) FROM trip_completion c JOIN reservation r
                                      ON r.id=c.reservation_id WHERE r.ride_id=%s""", (ride,)), [(1,)])
        self.assertEqual(self.rows("SELECT side, cents FROM capture_journal_entry ORDER BY side"),
                         [("CREDIT", 7600), ("DEBIT", 7600)])
        # Going offline after the trip revokes discovery: a new epoch, no lease.
        run("revoke", {}, driver)
        self.assertEqual(run("driver_online_status", {}, driver)["state"], "OFFLINE")
        self.assertEqual(self.rows("""SELECT online_until IS NULL, epoch > %s FROM driver_discovery
                                      WHERE driver_id=(SELECT driver_id FROM pilot_principal WHERE username='driver_one')""",
                                   (lease["epoch"],)), [(True, True)])


    def test_business_actions_authorization_and_duplicates(self):
        """#221 B as the driver page uses it: owner-only writes, consent, versions, same-key replays."""
        client, pw = self.serve()
        run, status = client.run, lambda a, f, who: client.http("/pg-preview/" + a, f, who)[0]
        driver, other = client.login("driver_one", pw["driver_one"]), client.login("driver_two", pw["driver_two"])
        rider, rider2 = client.login("rider_one", pw["rider_one"]), client.login("rider_two", pw["rider_two"])
        body = {"name": "Synthetic Airport Rides", "booking_days": 7, "notice_minutes": 60, "buffer_minutes": 15,
                "max_rides_per_day": 6, "marketplace": "FILL_GAPS", "workdays": list(range(7)),
                "day_start": "00:00", "day_end": "23:59"}
        self.assertFalse(run("business", {}, driver)["enabled"])
        # Role: passengers can't use driver business actions; drivers can't use passenger ones.
        self.assertEqual(status("configure", {"key": uid(), "expected_version": 0, "body": body}, rider), 403)
        self.assertEqual(status("join", {"key": uid(), "code": "ABCDEFGH", "consent": True}, driver), 403)
        # Settings: same key replays; a stale version with a new key is refused.
        key = uid()
        run("configure", {"key": key, "expected_version": 0, "body": body}, driver)
        self.assertTrue(run("configure", {"key": key, "expected_version": 0, "body": body}, driver).get("replayed"))
        self.assertEqual(status("configure", {"key": uid(), "expected_version": 0, "body": body}, driver), 409)
        self.assertEqual(run("business", {}, driver)["version"], 1)
        # Invite code: shown once; a same-key replay carries no code.
        key = uid()
        code = run("issue_code", {"key": key, "hours": 72}, driver)["code"]
        replay = run("issue_code", {"key": key, "hours": 72}, driver)
        self.assertTrue(replay.get("replayed"))
        self.assertNotIn("code", replay)
        # Join needs literal consent; the code is single use.
        self.assertIn(status("join", {"key": uid(), "code": code, "consent": False}, rider), (400, 409))
        self.assertEqual(run("customers", {"limit": 20, "after": None}, driver)["customers"], [])
        run("join", {"key": uid(), "code": code, "consent": True}, rider)
        self.assertGreaterEqual(status("join", {"key": uid(), "code": code, "consent": True}, rider2), 400)
        customer = run("customers", {"limit": 20, "after": None}, driver)["customers"]
        self.assertEqual(len(customer), 1)
        rid, version = customer[0]["rider_id"], customer[0]["version"]
        # Ownership: another driver can't see or edit this customer.
        self.assertEqual(run("customers", {"limit": 20, "after": None}, other)["customers"], [])
        self.assertIn(status("set_note", {"key": uid(), "rider": rid, "expected_version": version, "note": "x"}, other),
                      (403, 404, 409))
        run("set_note", {"key": uid(), "rider": rid, "expected_version": version, "note": "Airport regular"}, driver)
        self.assertEqual(status("set_note", {"key": uid(), "rider": rid, "expected_version": version, "note": "y"},
                                driver), 409)
        # Proposal: one row despite a same-key retry; only the intended passenger can answer.
        houston = ZoneInfo("America/Chicago")
        start = datetime.combine(datetime.now(houston).date() + timedelta(days=1), dtime(10), houston)
        fields = {"key": uid(), "rider": rid, "start": start.isoformat(), "end": (start + timedelta(hours=1)).isoformat(),
                  "seats": 1, "fare_cents": 4500}
        proposal = run("propose", fields, driver)
        self.assertEqual(run("propose", fields, driver)["proposal_id"], proposal["proposal_id"])
        self.assertEqual(self.rows("SELECT count(*) FROM business_proposal")[0][0], 1)
        answer = {"key": uid(), "proposal": proposal["proposal_id"], "version": proposal["version"], "accept": True}
        self.assertIn(status("answer", answer, rider2), (403, 404))
        self.assertEqual(status("answer", answer, driver), 403)
        confirmed = run("answer", answer, rider)
        self.assertEqual(run("answer", answer, rider)["ride_id"], confirmed["ride_id"])
        self.assertEqual(self.rows("SELECT count(*) FROM ride WHERE id=%s", (confirmed["ride_id"],))[0][0], 1)
        self.assertEqual(status("withdraw", {"key": uid(), "proposal": proposal["proposal_id"],
                                             "version": proposal["version"]}, driver), 409)
        self.assertEqual([p["status"] for p in run("proposals", {}, driver)], ["CONFIRMED"])
        self.assertEqual(run("proposals", {}, other), [])
        self.assertEqual(len(run("upcoming", {"limit": 20}, driver)), 1)
        # Removing the customer needs the current version, and only the owner can do it.
        version = run("customers", {"limit": 20, "after": None}, driver)["customers"][0]["version"]
        self.assertIn(status("remove_customer", {"key": uid(), "rider": rid, "expected_version": version}, other),
                      (403, 404, 409))
        run("remove_customer", {"key": uid(), "rider": rid, "expected_version": version}, driver)
        self.assertEqual(run("business", {}, driver)["customers"], 0)


def load_tests(loader, tests, pattern):
    return unittest.TestSuite(DriverAppTests(n) for n in sorted(vars(DriverAppTests)) if n.startswith("test_"))
