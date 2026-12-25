# SPDX-License-Identifier: AGPL-3.0-only
"""Gateway security contract, plus opt-in actual disposable PostgreSQL reads.

Pure tests deliberately use a scripted adapter to test the boundary; they do
not claim repository authorization evidence. The separate real test uses the
actual canonical preview and a cache tripwire (these reads must not use Redis).
"""
from datetime import datetime, timedelta, timezone
import json
import os
from secrets import token_bytes
from threading import Event
import unittest
from unittest.mock import patch
from uuid import uuid4

from backend import agent_tool_gateway as gateway
from backend.agent_tool_gateway import AgentGatewayError, AgentToolGateway, TrustedAgentSession
from backend.pilot_accounts import new_session
from backend.postgres_protected_preview import PREVIEW_PROFILE, PostgresProtectedPreview
from backend.postgres_reservations import PostgresReservations, ReservationError
from backend.redis_geo_presence import RedisGeoPresence


def uid():
    return str(uuid4())


def context(role="passenger", token=None, profile=PREVIEW_PROFILE):
    return TrustedAgentSession(profile, role, token if token is not None else new_session())


START = "2030-01-01T12:00:00+00:00"
END = "2030-01-01T13:00:00+00:00"
MARKER = "PRIVATE-UNTRUSTED-INSTRUCTION-DO-NOT-EXPOSE"


class ScriptedPreview(PostgresProtectedPreview):
    """A test-only spy; never used by application code."""
    def __init__(self, response):
        self.calls = []
        self.response = response

    def execute(self, action, body, *, token=None):
        self.calls.append((action, dict(body), token))
        if callable(self.response):
            return self.response(action, body, token)
        return self.response


class GatewayTests(unittest.TestCase):
    def setUp(self):
        self.ride = uid()
        self.session = context()
        self.history = [{"ride_id": self.ride, "status": "REQUESTED", "version": 1,
                         "created_at": START, "private": MARKER}]
        self.raw_ride = {"ride_id": self.ride, "status": "REQUESTED", "version": 1,
                         "start": START, "end": END, "seats": 2, "pickup": MARKER,
                         "pin": "123456", "contact": MARKER, "payment_reference": MARKER,
                         "offers": [{"offer_id": uid(), "fare_cents": 7500, "currency": "USD",
                                     "expires_at": START, "driver_id": uid(), "notes": MARKER}],
                         "synthetic": True}
        self.preview = ScriptedPreview(lambda action, body, token:
                                      self.history if action == "history" else self.raw_ride)

    def make(self, preview=None, session=None, enabled=True):
        obj = AgentToolGateway(preview if preview is not None else self.preview,
                               self.session if session is None else session, enabled=enabled)
        self.addCleanup(obj.close)
        return obj

    def error(self, code, fn, *args):
        with self.assertRaises(AgentGatewayError) as exc:
            fn(*args)
        self.assertEqual(exc.exception.code, code)
        self.assertEqual(str(exc.exception), code)

    def test_disabled_and_invalid_context_touch_no_service(self):
        for value in (False, 1, "true"):
            g = self.make(enabled=value)
            self.assertEqual(g.catalog(), [])
            self.error("DISABLED", g.call, "passenger_history", {"limit": 1})
        for s in (context(profile="production"), context("staff"), context(token="bad"),
                  {"role": "passenger", "token": self.session.token}):
            g = self.make(session=s)
            self.assertEqual(g.catalog(), [])
            # catalog's invalid context fails closed for the entire turn.
            self.error("TURN_EXPIRED", g.call, "passenger_history", {"limit": 1})
        self.assertEqual(self.preview.calls, [])
        self.assertNotIn(self.session.token, repr(self.session))

    def test_catalog_is_role_scoped_and_static(self):
        p = self.make()
        d = self.make(session=context("driver"))
        self.assertEqual([t["name"] for t in p.catalog()], ["passenger_history", "passenger_ride"])
        self.assertEqual([t["name"] for t in d.catalog()], ["driver_dashboard"])
        p.catalog()[0]["arguments"]["limit"]["max"] = 10000
        self.assertEqual(p.catalog()[0]["arguments"]["limit"]["max"], gateway.HISTORY_LIMIT)
        self.assertEqual(self.preview.calls, [])

    def test_no_generic_methods_or_mutations(self):
        for tool in ("request", "cancel", "reserve", "start_ride", "complete_ride",
                     "login", "logout", "ops_overview", "business", "sql", "__dict__",
                     "https://example.invalid", "return_optimizer", "a"*1000, []):
            self.error("UNKNOWN_TOOL", self.make().call, tool, {})
        self.error("FORBIDDEN", self.make().call, "driver_dashboard", {})
        self.error("FORBIDDEN", self.make(session=context("driver")).call, "passenger_history", {"limit": 1})
        self.assertEqual(self.preview.calls, [])

    def test_exact_typed_arguments_and_budget(self):
        for args in ({}, {"limit": 0}, {"limit": 11}, {"limit": True}, {"limit": "1"},
                     {"limit": [1]}, {"limit": {"secret": MARKER}},
                     {"limit": 1, "actor": uid()}, {"limit": 1, "role": "driver"},
                     {"limit": 1, "token": self.session.token}, {"limit": 1, "sql": MARKER},
                     {"limit": 1, "cursor": MARKER}, {MARKER*1000: 1}, None, []):
            self.error("INVALID_ARGUMENTS", self.make().call, "passenger_history", args)
        for args in ({"ride_handle": self.ride}, {"ride_handle": "a"*10000},
                     {"ride_handle": {"value": "a"*16}}, {"ride_handle": "a"*16, "token": "x"}):
            self.error("INVALID_ARGUMENTS", self.make().call, "passenger_ride", args)
        g = self.make()
        for _ in range(gateway.MAX_CALLS):
            self.error("INVALID_ARGUMENTS", g.call, "passenger_history", {"limit": True})
        self.error("CALL_LIMIT", g.call, "passenger_history", {"limit": 1})
        self.assertEqual(self.preview.calls, [])

    def test_projection_history_to_fresh_ride_and_no_identifiers(self):
        g = self.make()
        observed = g.call("passenger_history", {"limit": 1})
        result = observed.model_view()
        handle = result["data"]["rides"][0]["ride_handle"]
        self.assertEqual(len(handle), 16)
        self.assertEqual(result["data"]["rides"][0]["status"], "REQUESTED")
        self.assertNotIn(self.ride, json.dumps(result))
        self.assertNotIn(self.session.token, json.dumps(result))
        result["data"]["rides"][0]["ride_handle"] = "tampered"
        self.assertEqual(observed.model_view()["data"]["rides"][0]["ride_handle"], handle)
        detail = g.call("passenger_ride", {"ride_handle": handle}).model_view()
        self.assertEqual(detail["data"]["offers"][0]["fare_cents"], 7500)
        for value in (self.ride, MARKER, self.session.token, "123456",
                      self.raw_ride["offers"][0]["offer_id"], self.raw_ride["offers"][0]["driver_id"]):
            self.assertNotIn(value, json.dumps(detail))
        self.assertEqual(self.preview.calls, [
            ("history", {"limit": 1}, self.session.token),
            ("passenger_ride", {"ride_id": self.ride}, self.session.token)])
        self.assertTrue(detail["advisory_only"] and detail["synthetic"])
        # Stale history is never used as a ride-state receipt: fresh canonical
        # read rechecks the current status and version after a cancellation.
        self.raw_ride.update(status="CANCELED", version=2, offers=[])
        canceled = g.call("passenger_ride", {"ride_handle": handle}).model_view()["data"]
        self.assertEqual((canceled["status"], canceled["version"], canceled["offers"]), ("CANCELED", 2, []))

    def test_forged_cross_turn_replaced_and_expired_handles(self):
        with patch.object(gateway, "monotonic", return_value=100) as clock:
            g = self.make()
            one = g.call("passenger_history", {"limit": 1}).model_view()["data"]["rides"][0]["ride_handle"]
            self.error("HANDLE_UNAVAILABLE", self.make().call, "passenger_ride", {"ride_handle": one})
            self.error("HANDLE_UNAVAILABLE", g.call, "passenger_ride", {"ride_handle": "a"*16})
            observation = g.call("passenger_history", {"limit": 1})
            two = observation.model_view()["data"]["rides"][0]["ride_handle"]
            self.assertNotEqual(one, two)
            self.error("HANDLE_UNAVAILABLE", g.call, "passenger_ride", {"ride_handle": one})
            clock.return_value = 106
            self.error("RESULT_EXPIRED", observation.model_view)
            g2 = self.make()
            clock.return_value = 107
            h = g2.call("passenger_history", {"limit": 1}).model_view()["data"]["rides"][0]["ride_handle"]
            clock.return_value = 113
            self.error("HANDLE_UNAVAILABLE", g2.call, "passenger_ride", {"ride_handle": h})
        self.assertEqual(len(self.preview.calls), 3)

    def test_close_and_turn_expiry_invalidate_observations(self):
        with patch.object(gateway, "monotonic", return_value=100) as clock:
            g = self.make()
            obs = g.call("passenger_history", {"limit": 1})
            g.close()
            self.error("RESULT_EXPIRED", obs.model_view)
            self.error("TURN_EXPIRED", g.call, "passenger_history", {"limit": 1})
            second = self.make()
            clock.return_value = 121
            self.error("TURN_EXPIRED", second.call, "passenger_history", {"limit": 1})
        self.assertEqual(len(self.preview.calls), 1)

    def test_driver_dashboard_projection_has_no_identifiers_or_financial_data(self):
        row = {"driver_id": uid(), "synthetic": True, "as_of": START,
               "profile": {"eligible_now": True, "private": MARKER},
               "counts": {"vehicles_ready": 1, "invitations": 2, "offers": 1, "scheduled": 1, "closed": 5},
               "schedule": [{"phase": "ASSIGNED_TEST", "ride_version": 3, "window_start": START,
                             "window_end": END, "seats": 2, "ride_id": self.ride, "vehicle_id": uid(),
                             "fare_cents": 5000, "pickup": MARKER}],
               "closed": [{"captured_gross_cents": 9000, "payment_status": "CAPTURED_TEST",
                           "reference": MARKER}], "closed_next": MARKER}
        p = ScriptedPreview(row)
        driver = context("driver")
        result = self.make(p, driver).call("driver_dashboard", {}).model_view()
        self.assertEqual(result["data"]["schedule"][0]["status"], "ASSIGNED_TEST")
        self.assertEqual(result["data"]["closed_count"], 5)
        self.assertNotIn("fare_cents", json.dumps(result))
        for value in (row["driver_id"], self.ride, MARKER, driver.token, "CAPTURED_TEST", "9000"):
            self.assertNotIn(value, json.dumps(result))
        self.assertEqual(p.calls, [("driver_dashboard", {"closed_limit": 1, "closed_before": None}, driver.token)])

    def test_malformed_or_non_synthetic_result_is_rejected(self):
        for raw in ([{"ride_id": self.ride, "status": MARKER, "version": 1}],
                    [{"ride_id": self.ride, "status": "REQUESTED", "version": True}],
                    self.history * 11, {"unexpected": "shape"}):
            self.error("INVALID_RESULT", self.make(ScriptedPreview(raw)).call, "passenger_history", {"limit": 1})
        for update in ({"synthetic": False}, {"ride_id": uid()}, {"start": MARKER},
                       {"seats": True}, {"offers": [self.raw_ride["offers"][0]]*33},
                       {"status": "CANCELED"}):
            p = ScriptedPreview(lambda action, body, token: self.history if action == "history" else {**self.raw_ride, **update})
            g = self.make(p)
            h = g.call("passenger_history", {"limit": 1}).model_view()["data"]["rides"][0]["ride_handle"]
            self.error("INVALID_RESULT", g.call, "passenger_ride", {"ride_handle": h})
        # Output limit fails closed rather than silently emitting a partial result.
        with patch.object(gateway, "MAX_RESULT_BYTES", 10):
            self.error("INVALID_RESULT", self.make().call, "passenger_history", {"limit": 1})

    def test_canonical_denial_and_internal_errors_are_safe(self):
        def fail(exc):
            def run(*_):
                raise exc
            return ScriptedPreview(run)
        for exc, expected in ((ReservationError("UNAUTHENTICATED"), "UNAUTHENTICATED"),
                              (ReservationError("FORBIDDEN"), "FORBIDDEN"),
                              (ReservationError("NOT_FOUND"), "NOT_FOUND"),
                              (ReservationError(MARKER), "UNAVAILABLE"),
                              (RuntimeError(MARKER), "UNAVAILABLE")):
            self.error(expected, self.make(fail(exc)).call, "passenger_history", {"limit": 1})

    def test_slow_read_does_not_return_or_retry_and_slot_is_released(self):
        entered, release, finished = Event(), Event(), Event()
        def slow(*_):
            entered.set()
            try:
                release.wait(timeout=3)
                return self.history
            finally:
                finished.set()
        p = ScriptedPreview(slow)
        g = self.make(p)
        try:
            with patch.object(gateway, "CALL_SECONDS", 0.15):
                self.error("READ_TIMEOUT", g.call, "passenger_history", {"limit": 1})
            self.assertTrue(entered.is_set())
            self.error("TURN_EXPIRED", g.call, "passenger_history", {"limit": 1})
            self.assertEqual(len(p.calls), 1)
        finally:
            release.set()
            self.assertTrue(finished.wait(timeout=2))

    def test_busy_slots_fail_without_canonical_calls(self):
        acquired = 0
        try:
            for _ in range(gateway.MAX_IN_FLIGHT):
                if gateway._READ_SLOTS.acquire(timeout=2):
                    acquired += 1
            self.assertEqual(acquired, gateway.MAX_IN_FLIGHT)
            self.error("BUSY", self.make().call, "passenger_history", {"limit": 1})
            self.assertEqual(self.preview.calls, [])
        finally:
            for _ in range(acquired):
                gateway._READ_SLOTS.release()


DSN = os.environ.get("RIDEGURU_TEST_PG_DSN")
REQUIRED = os.environ.get("RIDEGURU_REQUIRE_PG_TESTS") == "1"


@unittest.skipUnless(DSN or REQUIRED, "Isolated PostgreSQL DSN not configured")
class GatewayPostgresTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not DSN:
            raise RuntimeError("Required PostgreSQL DSN missing")
        import psycopg
        from psycopg.conninfo import conninfo_to_dict
        d = conninfo_to_dict(DSN)
        if (d.get("dbname") != "rideguru_test" or d.get("host") not in ("127.0.0.1", "localhost")
                or any(k in d for k in ("hostaddr", "service", "options"))):
            raise RuntimeError("Only isolated local rideguru_test allowed")
        cls.connect = staticmethod(lambda: psycopg.connect(DSN, connect_timeout=5))

    def setUp(self):
        self.schema = "rg_test_" + uuid4().hex
        self.db = PostgresReservations(self.connect, self.schema)
        self.addCleanup(self.drop_schema)
        self.db.migrate()
        self.rider, self.other, self.driver = uid(), uid(), uid()
        self.start = datetime.now(timezone.utc) + timedelta(hours=2)
        self.end = self.start + timedelta(hours=1)

        class CacheTripwire:
            calls = 0
            def eval(self, *_):
                self.calls += 1
                raise AssertionError("Read gateway must not access Redis")
        self.cache = CacheTripwire()
        self.preview = PostgresProtectedPreview(self.connect, self.schema,
            RedisGeoPresence(self.cache, scope=self.schema), pickup_key=token_bytes(32))
        from backend.postgres_pilot_accounts import PostgresPilotAccounts
        self.accounts = PostgresPilotAccounts(self.connect, self.schema)
        with self.db.transaction() as c:
            c.executemany("INSERT INTO rider(id) VALUES (%s)", [(self.rider,), (self.other,)])
            c.execute("""INSERT INTO driver(id,eligible,verified_until,available_from,available_until,seat_capacity)
                         VALUES (%s,true,%s,%s,%s,4)""",
                      (self.driver, self.end + timedelta(days=1), self.start-timedelta(hours=3),
                       self.end+timedelta(days=1)))
        self.tokens = {}
        secret = "synthetic-test-only-passphrase"
        for name, role, actor in (("rider_one", "passenger", self.rider), ("rider_two", "passenger", self.other),
                                  ("driver_one", "driver", self.driver)):
            self.accounts.provision_test_account(name, secret, role, actor)
            self.tokens[name] = self.accounts.login(name, secret)["token"]

    def drop_schema(self):
        with self.db.transaction(setup=True) as c:
            c.execute(f'DROP SCHEMA IF EXISTS "{self.schema}" CASCADE')

    def turn(self, who, role):
        g = AgentToolGateway(self.preview, context(role, self.tokens[who]), enabled=True)
        self.addCleanup(g.close)
        return g

    def count_state(self):
        with self.db.transaction() as c:
            return c.execute("""SELECT (SELECT count(*) FROM ride), (SELECT count(*) FROM reservation),
                (SELECT count(*) FROM offer), (SELECT count(*) FROM audit_event),
                (SELECT count(*) FROM command_receipt), (SELECT count(*) FROM pilot_session)""").fetchone()

    def test_real_scoped_reads_and_rotation_no_mutation(self):
        def request(who, seats):
            return self.preview.execute("request", {"key": uid(), "start": self.start.isoformat(),
                "end": self.end.isoformat(), "seats": seats}, token=self.tokens[who])["ride_id"]
        own, other = request("rider_one", 2), request("rider_two", 3)
        before = self.count_state()
        a = self.turn("rider_one", "passenger")
        b = self.turn("rider_two", "passenger")
        one = a.call("passenger_history", {"limit": 10}).model_view()["data"]["rides"]
        two = b.call("passenger_history", {"limit": 10}).model_view()["data"]["rides"]
        self.assertEqual(len(one), 1)
        self.assertEqual(len(two), 1)
        self.assertNotEqual(one[0]["ride_handle"], two[0]["ride_handle"])
        with self.assertRaisesRegex(AgentGatewayError, "^HANDLE_UNAVAILABLE$"):
            b.call("passenger_ride", {"ride_handle": one[0]["ride_handle"]})
        d1 = a.call("passenger_ride", {"ride_handle": one[0]["ride_handle"]}).model_view()
        d2 = b.call("passenger_ride", {"ride_handle": two[0]["ride_handle"]}).model_view()
        self.assertEqual((d1["data"]["seats"], d2["data"]["seats"]), (2, 3))
        self.assertNotIn(own, json.dumps(d1))
        self.assertNotIn(other, json.dumps(d2))
        driver = self.turn("driver_one", "driver")
        dashboard = driver.call("driver_dashboard", {}).model_view()
        self.assertTrue(dashboard["data"]["eligible_now"])
        self.assertNotIn(self.driver, json.dumps(dashboard))
        # Trusted context is only a routing restriction: an incorrect/stale
        # assertion about the role cannot override the canonical DB role.
        with self.assertRaisesRegex(AgentGatewayError, "^FORBIDDEN$"):
            self.turn("rider_one", "driver").call("driver_dashboard", {})
        self.assertEqual(self.count_state(), before)
        self.assertEqual(self.cache.calls, 0)

        self.accounts.logout(self.tokens["rider_one"])
        with self.assertRaisesRegex(AgentGatewayError, "^UNAUTHENTICATED$"):
            a.call("passenger_history", {"limit": 1})
        # Expired session refuses even with syntactically correct context.
        from backend.pilot_accounts import token_digest
        with self.db.transaction() as c:
            c.execute("UPDATE pilot_session SET issued_at=clock_timestamp()-interval '2 hours', expires_at=clock_timestamp()-interval '1 second' WHERE digest=%s",
                      (token_digest(self.tokens["driver_one"]),))
        with self.assertRaisesRegex(AgentGatewayError, "^UNAUTHENTICATED$"):
            driver.call("driver_dashboard", {})
        self.assertEqual(self.cache.calls, 0)
