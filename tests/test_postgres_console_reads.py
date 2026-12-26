# SPDX-License-Identifier: AGPL-3.0-only
"""#188: real PostgreSQL tests for the driver dashboard and admin read models.
Mandatory when RIDEGURU_REQUIRE_PG_TESTS=1, like test_postgres_reservations."""
from datetime import datetime, timedelta, timezone
import json
import os
import secrets
import time
import unittest
from uuid import uuid4

from backend.postgres_console_reads import PostgresConsoleReads, ride_ref, _cursor, _filters, _need, ATTENTION
from backend.postgres_pilot_accounts import PostgresPilotAccounts
from backend.postgres_pilot_lifecycle import PostgresPilotLifecycle
from backend.postgres_reservations import PostgresReservations, ReservationError
from backend.postgres_staff_access import PostgresStaffAccess
from backend.postgres_support_compliance import PostgresSupportCompliance
from backend.postgres_trip_completion import PostgresTripCompletion, TestCaptureEvidence, TestCaptureEvidenceStore
from backend.postgres_trip_start import TestAuthorizationEvidence, TestPaymentEvidenceStore

DSN = os.environ.get("RIDEGURU_TEST_PG_DSN")
REQUIRED = os.environ.get("RIDEGURU_REQUIRE_PG_TESTS") == "1"
OPS = frozenset({"rides.read", "people.read"})
SECRET = "synthetic-testing-passphrase"


def uid():
    return str(uuid4())


class ConsoleReadBoundaryTests(unittest.TestCase):
    def test_refs_cursors_filters_and_capabilities(self):
        self.assertEqual(ride_ref("0a1b2c3d-0000-4000-8000-000000000000"), "RB-0A1B2C3D")
        for bad in ("", "x", "2030-01-01|nope", "2030-01-01T00:00:00|" + uid(), "a|b|c", 5, "z" * 90):
            with self.assertRaises(ReservationError) as e:
                _cursor(bad)
            self.assertEqual(e.exception.code, "INVALID_CURSOR")
        self.assertEqual(len(_cursor("2030-01-01T00:00:00+00:00|" + uid())), 2)
        with self.assertRaises(ReservationError):
            _filters({"status": "REQUESTED", "secret": 1}, {"status"})
        self.assertEqual(_filters({"status": ""}, {"status"}), {})
        for caps in (None, ["rides.read"], {"people.read"}, {1}):
            with self.assertRaises(ReservationError) as e:
                _need(caps, "rides.read")
            self.assertEqual(e.exception.code, "FORBIDDEN")
        self.assertEqual(set(ATTENTION), {"REQUESTED_PAST_START", "HOLD_PAST_END", "VERIFICATION_EXPIRED",
                                          "VEHICLE_EXPIRED", "VEHICLE_EXPIRING"})


@unittest.skipUnless(DSN or REQUIRED, "Isolated PostgreSQL DSN not configured")
class ConsoleReadTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not DSN:
            raise RuntimeError("PostgreSQL CI required but DSN missing")
        import psycopg
        from psycopg.conninfo import conninfo_to_dict
        d = conninfo_to_dict(DSN)
        if d.get("dbname") != "rideguru_test" or d.get("host") not in ("127.0.0.1", "localhost"):
            raise RuntimeError("Tests must use the isolated local rideguru_test database")
        if "hostaddr" in d or "service" in d or "options" in d:
            raise RuntimeError("Unsupported test connection options")
        cls.psycopg = psycopg
        cls.connect = staticmethod(lambda: psycopg.connect(DSN, connect_timeout=5))

    def setUp(self):
        self.schema = "rg_test_" + uuid4().hex
        self.db = PostgresReservations(self.connect, self.schema)
        self.addCleanup(self.drop_schema)
        self.db.migrate()
        self.reads = PostgresConsoleReads(self.connect, self.schema)
        self.rider, self.other, self.driver, self.driver2 = (uid() for _ in range(4))
        self.start = datetime.now(timezone.utc) + timedelta(hours=2)
        self.end = self.start + timedelta(hours=1)
        with self.db.transaction() as c:
            c.executemany("INSERT INTO rider(id) VALUES (%s)", [(self.rider,), (self.other,)])
            c.executemany("""INSERT INTO driver(id,eligible,verified_until,available_from,available_until,seat_capacity)
                VALUES (%s,true,%s,%s,%s,4)""", [(d, self.end + timedelta(days=30), self.start - timedelta(hours=3),
                                                   self.end + timedelta(days=2)) for d in (self.driver, self.driver2)])
            self.vehicle, self.vehicle2 = uid(), uid()
            c.executemany("""INSERT INTO synthetic_vehicle(id,driver_id,seat_capacity,ready,verified_until)
                VALUES (%s,%s,4,true,%s)""", [(self.vehicle, self.driver, self.end + timedelta(days=30)),
                                              (self.vehicle2, self.driver2, self.end + timedelta(days=30))])
        self.accounts = PostgresPilotAccounts(self.connect, self.schema)
        self.api = PostgresPilotLifecycle(self.connect, self.schema)
        self.tokens = {}
        for name, role, actor in (("rider_one", "passenger", self.rider), ("rider_two", "passenger", self.other),
                                  ("driver_one", "driver", self.driver), ("driver_two", "driver", self.driver2)):
            principal = self.accounts.provision_test_account(name, SECRET, role, actor)
            self.tokens[name] = (principal, self.accounts.login(name, SECRET)["token"])
        self.rt, self.dt = self.tokens["rider_one"][1], self.tokens["driver_one"][1]

    def drop_schema(self):
        with self.db.transaction(setup=True) as c:
            c.execute(f'DROP SCHEMA IF EXISTS "{self.schema}" CASCADE')

    def invite(self, ride, driver, version=1, minutes=10):
        with self.db.transaction() as c:
            c.execute("""INSERT INTO invitation(ride_id,ride_version,driver_id,expires_at)
                VALUES (%s,%s,%s,clock_timestamp()+%s*interval '1 minute')""", (ride, version, driver, minutes))

    def requested(self, rider=None, start=None, end=None):
        return self.db.request(rider or self.rider, uid(), start or self.start, end or self.end, 2)["ride_id"]

    def offered(self, **kw):
        ride = self.requested(**kw)
        self.invite(ride, self.driver)
        return ride, self.db.offer(self.driver, uid(), ride, 1, 7500)["offer_id"]

    def counts(self):
        with self.db.transaction() as c:
            return c.execute("""SELECT (SELECT count(*) FROM ride),(SELECT count(*) FROM reservation),
                (SELECT count(*) FROM offer),(SELECT count(*) FROM invitation),(SELECT count(*) FROM audit_event),
                (SELECT count(*) FROM outbox),(SELECT count(*) FROM command_receipt),
                (SELECT count(*) FROM schema_migration),(SELECT count(*) FROM pilot_session),
                (SELECT max(version) FROM ride)""").fetchone()

    def code(self, expected, fn):
        with self.assertRaises(ReservationError) as e:
            fn()
        self.assertEqual(e.exception.code, expected)

    # ---------- driver dashboard ----------
    def test_dashboard_follows_each_committed_command(self):
        board = self.reads.driver_dashboard(self.dt)
        self.assertEqual((board["invitations"], board["offers"], board["schedule"], board["closed"]), ([], [], [], []))
        self.assertTrue(board["profile"]["eligible_now"])
        self.assertEqual(board["counts"]["vehicles_ready"], 1)
        ride = self.requested()
        self.invite(ride, self.driver)
        board = self.reads.driver_dashboard(self.dt)
        self.assertEqual([i["ride_id"] for i in board["invitations"]], [ride])
        self.assertEqual(board["invitations"][0]["ride_ref"], ride_ref(ride))
        self.assertEqual(self.reads.driver_dashboard(self.tokens["driver_two"][1])["invitations"], [])
        offer = self.db.offer(self.driver, uid(), ride, 1, 7500)["offer_id"]
        board = self.reads.driver_dashboard(self.dt)
        self.assertEqual(board["invitations"], [])
        self.assertEqual([(o["offer_id"], o["fare_cents"], o["state"]) for o in board["offers"]],
                         [(offer, 7500, "WAITING_FOR_RIDER")])
        self.accounts.reserve(self.rt, uid(), ride, 1, offer)
        board = self.reads.driver_dashboard(self.dt)
        self.assertEqual(board["offers"], [])
        self.assertEqual([(s["ride_id"], s["phase"], s["vehicle_id"]) for s in board["schedule"]],
                         [(ride, "RESERVED_TEST", None)])
        self.api.assign(self.dt, uid(), ride, 2, self.vehicle)
        self.assertEqual(self.reads.driver_dashboard(self.dt)["schedule"][0]["phase"], "ASSIGNED_TEST")
        self.assertEqual(self.reads.driver_dashboard(self.dt)["schedule"][0]["vehicle_id"], self.vehicle)
        self.api.arrive(self.dt, uid(), ride, 3)
        self.assertEqual(self.reads.driver_dashboard(self.dt)["schedule"][0]["phase"], "ARRIVED_TEST")
        self.assertEqual(self.reads.driver_dashboard(self.tokens["driver_two"][1])["schedule"], [])

    def test_stale_expired_released_and_paged_history(self):
        stale, offer = self.offered()
        self.accounts.reserve(self.rt, uid(), stale, 1, offer)
        self.db.release(self.driver, uid(), stale, 2)             # back to REQUESTED at version 3
        expired = self.requested()
        self.invite(expired, self.driver, minutes=-1)
        board = self.reads.driver_dashboard(self.dt)
        self.assertEqual(board["invitations"], [], "an invite for an old version or an expired one is not open")
        self.assertEqual(board["offers"], [], "an offer on an old version is not pending")
        self.assertEqual([(c["ride_id"], c["status"]) for c in board["closed"]], [(stale, "RELEASED")])
        for _ in range(3):
            ride, offer = self.offered()
            self.accounts.reserve(self.rt, uid(), ride, 1, offer)
            self.db.cancel(self.rider, uid(), ride, 2)
        first = self.reads.driver_dashboard(self.dt, closed_limit=2)
        self.assertEqual(first["counts"]["closed"], 4)
        self.assertIsNotNone(first["closed_next"])
        second = self.reads.driver_dashboard(self.dt, closed_limit=2, closed_before=first["closed_next"])
        ids = [c["reservation_id"] for c in first["closed"] + second["closed"]]
        self.assertEqual(len(ids), 4)
        self.assertEqual(len(set(ids)), 4)
        self.assertIsNone(second["closed_next"])
        # Existing default read shape stays unchanged. These legacy holds lack
        # authorization evidence; new full-schema callers must not infer earnings.
        self.assertNotIn("payment_status",first["closed"][0])
        enriched = self.reads.driver_dashboard(self.dt, closed_limit=4, include_payments=True)
        self.assertEqual({r["reservation_id"] for r in enriched["closed"]},set(ids))
        for row in enriched["closed"]:
            self.assertIsNone(row["payment_status"])
            self.assertIsNone(row["captured_gross_cents"])
            self.assertIsNone(row["currency"])
        self.code("INVALID_NUMBER", lambda: self.reads.driver_dashboard(self.dt, closed_limit=51))
        self.code("INVALID_CURSOR", lambda: self.reads.driver_dashboard(self.dt, closed_before=uid()))
        self.assertEqual(self.reads.driver_statement(self.dt)["items"], [])

    def test_driver_statement_reconciles_exact_completed_reservations(self):
        lifecycle = PostgresTripCompletion(self.connect, self.schema, pickup_key=secrets.token_bytes(32))
        auth_store = TestPaymentEvidenceStore(self.connect, self.schema)
        capture_store = TestCaptureEvidenceStore(self.connect, self.schema)

        def complete(fare, *, release_first=False):
            self.start = datetime.now(timezone.utc) + timedelta(seconds=2)
            self.end = self.start + timedelta(minutes=10)
            ride = self.requested()
            self.invite(ride, self.driver)
            offer = self.db.offer(self.driver, uid(), ride, 1, fare)["offer_id"]
            held = lifecycle.reserve(self.rt, uid(), ride, 1, offer)
            old_reservation = None
            if release_first:
                old_reservation = held["reservation_id"]
                version = self.db.release(self.driver, uid(), ride, held["version"])["version"]
                self.invite(ride, self.driver, version=version)
                offer = self.db.offer(self.driver, uid(), ride, version, fare)["offer_id"]
                held = lifecycle.reserve(self.rt, uid(), ride, version, offer)
            assigned = lifecycle.assign(self.dt, uid(), ride, held["version"], self.vehicle)
            arrived = lifecycle.arrive(self.dt, uid(), ride, assigned["version"])
            authorization = TestAuthorizationEvidence(held["reservation_id"], uid(), fare, "USD", self.end)
            auth_store.record(ride, authorization)
            pin = lifecycle.issue_pickup_pin(self.rt, uid(), ride, arrived["version"])["pin"]
            time.sleep(max(0, (self.start - datetime.now(timezone.utc)).total_seconds()) + .05)
            started = lifecycle.start_ride(self.dt, uid(), ride, arrived["version"], pin)
            lifecycle.complete_ride(self.dt, uid(), ride, started["version"])
            return ride, authorization, old_reservation

        ride, paid, old = complete(7500, release_first=True)
        with self.db.transaction() as cur:
            captured_at = cur.execute("SELECT clock_timestamp()").fetchone()[0]
        evidence = TestCaptureEvidence(paid.reservation_id, paid.provider_reference, uid(),
                                       paid.fare_cents, "USD", captured_at)
        self.assertEqual(capture_store.record(ride, evidence), capture_store.record(ride, evidence))
        _, due, _ = complete(6100)
        first = self.reads.driver_statement(self.dt, limit=1)
        second = self.reads.driver_statement(self.dt, limit=1, before=first["next"])
        self.assertIsNone(second["next"])
        self.assertEqual(first["totals"], second["totals"])
        with self.db.transaction() as cur:
            debit = cur.execute("SELECT sum(cents) FROM capture_journal_entry WHERE side='DEBIT'").fetchone()[0]
        self.assertEqual(first["totals"], {"completed_rides": 2, "fare_cents": 13600,
                                           "captured_gross_cents": debit, "tips_cents": 0, "net_cents": None,
                                           "settled_cents": None})
        unpaid, captured = first["items"][0], second["items"][0]
        self.assertEqual((unpaid["reservation_id"], unpaid["payment_state"], unpaid["captured_gross_cents"]),
                         (due.reservation_id, "CAPTURE_REQUIRED", None))
        self.assertEqual((captured["reservation_id"], captured["payment_state"], captured["captured_gross_cents"]),
                         (paid.reservation_id, "CAPTURED_TEST", 7500))
        self.assertNotIn(old, json.dumps([first, second]))
        self.assertNotIn(paid.provider_reference, json.dumps([first, second]))
        self.assertIsNone(captured["net_cents"])
        self.assertIsNone(captured["settled_cents"])
        with self.db.transaction() as cur:
            cur.execute("""UPDATE test_payment_authorization SET status='CAPTURE_EXCEPTION'
                           WHERE reservation_id=%s AND status='CAPTURE_REQUIRED' RETURNING reservation_id""",
                        (due.reservation_id,))
            self.assertEqual(str(cur.fetchone()[0]), due.reservation_id)
        exception = self.reads.driver_statement(self.dt, limit=1)
        self.assertEqual(exception["items"][0]["payment_state"], "CAPTURE_EXCEPTION")
        self.assertIsNone(exception["items"][0]["captured_gross_cents"])
        self.assertEqual(exception["totals"], first["totals"])
        other = self.reads.driver_statement(self.tokens["driver_two"][1], before=first["next"])
        self.assertEqual((other["items"], other["totals"]["captured_gross_cents"]), ([], 0))
        future = self.reads.driver_statement(self.dt, date_from="2099-01-01", date_to="2099-01-01")
        self.assertEqual(future["totals"]["completed_rides"], 0)
        self.code("FORBIDDEN", lambda: self.reads.driver_statement(self.rt))
        self.code("INVALID_PERIOD", lambda: self.reads.driver_statement(self.dt, date_from="2026-02-30"))
        self.code("INVALID_CURSOR", lambda: self.reads.driver_statement(self.dt, before=uid()))
        self.accounts.logout(self.dt)
        self.code("UNAUTHENTICATED", lambda: self.reads.driver_statement(self.dt))

    def test_dashboard_access_and_no_secrets(self):
        self.code("FORBIDDEN", lambda: self.reads.driver_dashboard(self.rt))
        self.code("UNAUTHENTICATED", lambda: self.reads.driver_dashboard("not-a-token"))
        self.code("UNAUTHENTICATED", lambda: self.reads.driver_dashboard(None))
        ride, offer = self.offered()
        self.accounts.reserve(self.rt, uid(), ride, 1, offer)
        text = json.dumps(self.reads.driver_dashboard(self.dt))
        with self.db.transaction() as c:
            secrets = [v for row in c.execute("SELECT salt,password_hash FROM pilot_principal").fetchall() for v in row]
            secrets += [r[0] for r in c.execute("SELECT digest FROM pilot_session").fetchall()]
        for value in secrets + [self.rider, self.other, "rider_one", self.dt]:
            self.assertNotIn(value, text)
        self.accounts.disable_test_account(self.tokens["driver_one"][0])
        self.code("UNAUTHENTICATED", lambda: self.reads.driver_dashboard(self.dt))
        token = self.tokens["driver_two"][1]
        with self.db.transaction() as c:
            c.execute("UPDATE pilot_session SET expires_at = issued_at + interval '1 microsecond'")
        self.code("UNAUTHENTICATED", lambda: self.reads.driver_dashboard(token))

    # ---------- read-only ----------
    def test_reads_change_nothing_and_cannot_write(self):
        ride, offer = self.offered()
        self.accounts.reserve(self.rt, uid(), ride, 1, offer)
        self.api.assign(self.dt, uid(), ride, 2, self.vehicle)
        before = self.counts()
        self.reads.driver_dashboard(self.dt)
        self.reads.ops_overview(OPS)
        self.reads.ops_rides(OPS)
        self.reads.ops_ride(OPS, ride)
        self.reads.ops_drivers(OPS)
        self.reads.ops_riders(OPS)
        self.reads.ops_attention(OPS)
        self.assertEqual(self.counts(), before)
        with self.reads._snapshot() as (cur, _):
            self.assertEqual(cur.execute("SHOW transaction_isolation").fetchone()[0], "repeatable read")
            self.assertEqual(cur.execute("SHOW transaction_read_only").fetchone()[0], "on")
        with self.assertRaises(self.psycopg.errors.ReadOnlySqlTransaction):
            with self.reads._snapshot() as (cur, _):
                cur.execute("UPDATE ride SET version = version + 1")
        self.assertEqual(self.counts(), before)

    def test_database_unavailable_is_a_bounded_error(self):
        psycopg = self.psycopg
        down = PostgresConsoleReads(lambda: psycopg.connect("postgresql://rideguru_test@127.0.0.1:1/rideguru_test",
                                                            connect_timeout=1), self.schema)
        self.code("UNAVAILABLE", lambda: down.ops_overview(OPS))
        self.code("UNAVAILABLE", lambda: down.driver_dashboard(self.dt))

    # ---------- admin ----------
    def test_admin_capabilities_are_enforced(self):
        for fn in (lambda c: self.reads.ops_overview(c), lambda c: self.reads.ops_rides(c),
                   lambda c: self.reads.ops_ride(c, uid()), lambda c: self.reads.ops_attention(c)):
            self.code("FORBIDDEN", lambda: fn(frozenset({"people.read"})))
        for fn in (lambda c: self.reads.ops_drivers(c), lambda c: self.reads.ops_riders(c)):
            self.code("FORBIDDEN", lambda: fn(frozenset({"rides.read"})))
        self.code("FORBIDDEN", lambda: self.reads.ops_overview(["rides.read"]))

    def test_staff_ops_reads_require_active_session_membership_and_grant(self):
        staff = PostgresStaffAccess(self.connect, self.schema)
        operations = staff.provision_test_member("ops_one", SECRET, "OPERATIONS")
        token = staff.login("ops_one", SECRET)["token"]
        ride = self.requested()
        other = self.requested(rider=self.other)
        self.assertEqual(self.reads.staff_ops_overview(token)["rides"], 2)
        self.assertEqual(self.reads.staff_ops_attention(token, limit=1)["items"], [])
        detail = self.reads.staff_ops_ride(token, ride)
        self.assertEqual(detail["ride_id"], ride)
        self.assertFalse(detail["reservations_truncated"])
        self.assertFalse(detail["assignments_truncated"])
        first = self.reads.staff_ops_rides(token, limit=1)
        second = self.reads.staff_ops_rides(token, limit=1, before=first["next"])
        self.assertIsNone(second["next"])
        self.assertEqual({first["items"][0]["ride_id"], second["items"][0]["ride_id"]}, {ride, other})
        self.assertEqual(len(self.reads.staff_ops_drivers(token)["items"]), 2)
        self.assertEqual(len(self.reads.staff_ops_riders(token)["items"]), 2)
        for unauthorized in (self.rt, self.dt):
            self.code("FORBIDDEN", lambda: self.reads.staff_ops_rides(unauthorized))
        self.code("UNAUTHENTICATED", lambda: self.reads.staff_ops_rides({"rides.read"}))
        self.code("INVALID_FILTER", lambda: self.reads.staff_ops_rides(token, filters={"caps": ["rides.read"]}))
        self.code("INVALID_NUMBER", lambda: self.reads.staff_ops_attention(token, limit=101))

        staff.provision_test_staff_account("nonmember_one", SECRET)
        self.code("FORBIDDEN", lambda: self.reads.staff_ops_overview(staff.login("nonmember_one", SECRET)["token"]))
        expired = staff.provision_test_staff_account("expired_one", SECRET)
        with self.db.transaction() as cur:
            cur.execute("INSERT INTO staff_member(principal_id,status) VALUES (%s,'ACTIVE')", (expired,))
            cur.execute("""INSERT INTO staff_role_grant(id,principal_id,role,granted_at,expires_at)
                           VALUES (%s,%s,'SUPPORT',clock_timestamp()-interval '2 hours',
                                                  clock_timestamp()-interval '1 hour')""", (uid(), expired))
        expired_token = staff.login("expired_one", SECRET)["token"]
        self.code("FORBIDDEN", lambda: self.reads.staff_ops_overview(expired_token))
        staff.logout(token)
        self.code("UNAUTHENTICATED", lambda: self.reads.staff_ops_rides(token, before=first["next"]))
        session = staff.login("ops_one", SECRET)["token"]
        with self.db.transaction() as cur:
            cur.execute("""UPDATE pilot_session SET issued_at=clock_timestamp()-interval '2 hours',
                               expires_at=clock_timestamp()-interval '1 hour' WHERE principal_id=%s""", (operations,))
        self.code("UNAUTHENTICATED", lambda: self.reads.staff_ops_overview(session))

    def test_staff_ops_authorization_and_ride_data_share_one_read_only_snapshot(self):
        staff = PostgresStaffAccess(self.connect, self.schema)
        staff.provision_test_member("lead_one", SECRET, "LEAD")
        operations = staff.provision_test_member("ops_one", SECRET, "OPERATIONS")
        lead_token = staff.login("lead_one", SECRET)["token"]
        ops_token = staff.login("ops_one", SECRET)["token"]
        self.requested()
        test = self

        class SnapshotProbe(PostgresConsoleReads):
            @staticmethod
            def _ride_phases(cur):
                cur.execute("SELECT current_setting('transaction_isolation'), current_setting('transaction_read_only')")
                test.assertEqual(cur.fetchone(), ("repeatable read", "on"))
                # The real concurrent commits advance the data and revoke the
                # caller after the report took its snapshot.
                test.requested(rider=test.other)
                staff.set_status(lead_token, uid(), operations, 1, "SUSPENDED", "test membership review")
                return PostgresConsoleReads._ride_phases(cur)

        probe = SnapshotProbe(self.connect, self.schema)
        self.assertEqual(probe.staff_ops_overview(ops_token)["rides"], 1)
        self.assertEqual(self.reads.staff_ops_overview(lead_token)["rides"], 2)
        self.code("UNAUTHENTICATED", lambda: self.reads.staff_ops_overview(ops_token))

    def test_ride_search_filters_paging_and_detail(self):
        ride, offer = self.offered()
        self.accounts.reserve(self.rt, uid(), ride, 1, offer)
        self.api.assign(self.dt, uid(), ride, 2, self.vehicle)
        self.api.arrive(self.dt, uid(), ride, 3)
        others = [self.requested(rider=self.other) for _ in range(4)]
        later = self.requested(start=self.start + timedelta(hours=5), end=self.end + timedelta(hours=5))
        seen, cursor = [], None
        while True:
            page = self.reads.ops_rides(OPS, limit=2, before=cursor)
            self.assertEqual(page["total"], 6)
            seen += [i["ride_id"] for i in page["items"]]
            cursor = page["next"]
            if not cursor:
                break
        self.assertEqual(sorted(seen), sorted([ride, later] + others))
        self.assertEqual(len(seen), len(set(seen)))
        self.assertEqual([i["ride_id"] for i in self.reads.ops_rides(OPS, {"status": "ARRIVED_TEST"})["items"]], [ride])
        self.assertEqual([i["driver_id"] for i in self.reads.ops_rides(OPS, {"driver": self.driver})["items"]],
                         [self.driver])
        self.assertEqual(self.reads.ops_rides(OPS, {"rider": self.other})["total"], 4)
        window = self.reads.ops_rides(OPS, {"window_from": self.start + timedelta(hours=4)})
        self.assertEqual([i["ride_id"] for i in window["items"]], [later])
        self.code("INVALID_FILTER", lambda: self.reads.ops_rides(OPS, {"status": "DONE"}))
        self.code("INVALID_FILTER", lambda: self.reads.ops_rides(OPS, {"phone": "x"}))
        self.code("INVALID_FILTER", lambda: self.reads.ops_rides(OPS, {"window_from": "tomorrow"}))
        self.code("INVALID_ID", lambda: self.reads.ops_rides(OPS, {"driver": "nope"}))
        self.code("INVALID_NUMBER", lambda: self.reads.ops_rides(OPS, limit=101))
        detail = self.reads.ops_ride(OPS, ride)
        self.assertEqual([e["kind"] for e in detail["timeline"]],
                         ["REQUESTED", "OFFERED", "RESERVED_TEST", "ASSIGNED_TEST", "ARRIVED_TEST"])
        self.assertEqual([e["ride_version"] for e in detail["timeline"]], [1, 1, 2, 3, 4])
        self.assertEqual((detail["status"], detail["version"]), ("ARRIVED_TEST", 4))
        self.assertEqual([(a["vehicle_id"], a["fare_cents"]) for a in detail["assignments"]], [(self.vehicle, 7500)])
        self.assertEqual([h["status"] for h in detail["reservations"]], ["HELD_TEST"])
        self.assertEqual((detail["offers"]["total"], detail["invitations"]["total"]), (1, 1))
        self.code("NOT_FOUND", lambda: self.reads.ops_ride(OPS, uid()))
        overview = self.reads.ops_overview(OPS)
        self.assertEqual(overview["rides_by_phase"]["REQUESTED"], 5)
        self.assertEqual(overview["rides_by_phase"]["ARRIVED_TEST"], 1)
        self.assertEqual(overview["rides_by_phase"]["CANCELED"], 0)
        self.assertEqual((overview["rides"], overview["active_holds"], overview["drivers"], overview["riders"]),
                         (6, 1, 2, 2))

    def test_attention_flags_raised_exactly_when_due(self):
        self.assertEqual(self.reads.ops_attention(OPS)["items"], [])
        soon = datetime.now(timezone.utc) + timedelta(seconds=3)
        held, offer = self.offered(start=soon, end=soon + timedelta(seconds=1))
        self.accounts.reserve(self.rt, uid(), held, 1, offer)
        waiting = self.requested(start=soon, end=soon + timedelta(seconds=1))
        lapsed, expiring, expired = uid(), uid(), uid()
        now = datetime.now(timezone.utc)
        with self.db.transaction() as c:
            c.execute("""INSERT INTO driver(id,eligible,verified_until,available_from,available_until,seat_capacity)
                VALUES (%s,true,%s,%s,%s,4)""", (lapsed, now - timedelta(days=1), now, now + timedelta(days=1)))
            c.executemany("""INSERT INTO synthetic_vehicle(id,driver_id,seat_capacity,ready,verified_until)
                VALUES (%s,%s,4,true,%s)""", [(expiring, self.driver2, now + timedelta(days=2)),
                                              (expired, self.driver2, now - timedelta(hours=1))])
        early = {(a["kind"], a.get("ride_id") or a.get("vehicle_id") or a.get("driver_id"))
                 for a in self.reads.ops_attention(OPS)["items"]}
        self.assertEqual(early, {("VERIFICATION_EXPIRED", lapsed), ("VEHICLE_EXPIRING", expiring),
                                 ("VEHICLE_EXPIRED", expired)})
        time.sleep(max(0, (soon + timedelta(seconds=1.5) - datetime.now(timezone.utc)).total_seconds()))
        late = {(a["kind"], a.get("ride_id") or a.get("vehicle_id") or a.get("driver_id"))
                for a in self.reads.ops_attention(OPS)["items"]}
        self.assertEqual(late - early, {("REQUESTED_PAST_START", waiting), ("HOLD_PAST_END", held)})
        flags = {i["ride_id"]: i["flags"] for i in self.reads.ops_rides(OPS)["items"]}
        self.assertEqual((flags[held], flags[waiting]), (["HOLD_PAST_END"], ["REQUESTED_PAST_START"]))
        counts = self.reads.ops_overview(OPS)["attention"]
        self.assertEqual(counts, {k: 1 for k in ATTENTION})
        self.assertEqual(self.reads.ops_overview(OPS)["drivers_eligible_now"], 2)

    def test_eligible_now_follows_the_canonical_compliance_hold_predicate(self):
        # Reported on #240: a driver whose only vehicle had an active hold still read eligible_now.
        staff = PostgresStaffAccess(self.connect, self.schema)
        staff.provision_test_member("lead_one", SECRET, "LEAD")
        lead = staff.login("lead_one", SECRET)["token"]
        support = PostgresSupportCompliance(self.connect, self.schema)
        spare = uid()
        with self.db.transaction() as c:
            c.execute("""INSERT INTO synthetic_vehicle(id,driver_id,seat_capacity,ready,verified_until)
                VALUES (%s,%s,4,true,%s)""", (spare, self.driver2, self.end + timedelta(days=30)))

        def view():
            o = self.reads.ops_overview(OPS)
            return o, {d["driver_id"]: d for d in self.reads.ops_drivers(OPS, limit=10)["items"]}

        o, d = view()
        self.assertEqual((o["drivers_eligible_now"], o["compliance_holds"], o["drivers_on_hold"]), (2, 0, 0))
        self.assertEqual((d[self.driver]["eligible_now"], d[self.driver]["compliance_holds"]), (True, 0))
        # A hold on the driver's only vehicle: not dispatchable, so not eligible now.
        held = support.place_hold(lead, uid(), self.driver, "VEHICLE_INSPECTION", vehicle=self.vehicle)
        # A hold on one of two vehicles: still dispatchable with the other one.
        support.place_hold(lead, uid(), self.driver2, "VEHICLE_INSPECTION", vehicle=self.vehicle2)
        o, d = view()
        self.assertEqual((d[self.driver]["eligible_now"], d[self.driver]["vehicles_dispatchable"],
                          d[self.driver]["compliance_holds"], d[self.driver]["flags"]), (False, 0, 1, ["COMPLIANCE_HOLD"]))
        self.assertEqual((d[self.driver2]["eligible_now"], d[self.driver2]["vehicles_dispatchable"]), (True, 1))
        self.assertEqual((o["drivers_eligible_now"], o["compliance_holds"], o["drivers_on_hold"]), (1, 2, 2))
        # Compliance holds are not reservation holds.
        self.assertEqual((o["held_reservations"], o["active_holds"], d[self.driver]["held_reservations"]), (0, 0, 0))
        # A driver-wide hold blocks every vehicle.
        support.place_hold(lead, uid(), self.driver2, "SAFETY_REVIEW")
        o, d = view()
        self.assertEqual((d[self.driver2]["eligible_now"], d[self.driver2]["vehicles_dispatchable"]), (False, 0))
        self.assertEqual(o["drivers_eligible_now"], 0)
        # Lifting the vehicle hold restores eligibility, from the same canonical view.
        support.lift_hold(lead, uid(), held["hold_id"], "Inspection passed")
        o, d = view()
        self.assertEqual((d[self.driver]["eligible_now"], d[self.driver]["compliance_holds"]), (True, 0))
        self.assertEqual(o["drivers_eligible_now"], 1)

    def test_driver_and_rider_lists(self):
        ride, offer = self.offered()
        self.accounts.reserve(self.rt, uid(), ride, 1, offer)
        self.db.cancel(self.other, uid(), self.requested(rider=self.other), 1)
        extra = uid()
        with self.db.transaction() as c:
            c.execute("""INSERT INTO driver(id,eligible,verified_until,available_from,available_until,seat_capacity)
                VALUES (%s,false,%s,%s,%s,2)""", (extra, self.end, self.start, self.end))
        self.accounts.disable_test_account(self.tokens["driver_two"][0])
        seen, cursor = [], None
        while True:
            page = self.reads.ops_drivers(OPS, limit=1, after=cursor)
            seen += page["items"]
            cursor = page["next"]
            if not cursor:
                break
        by_id = {d["driver_id"]: d for d in seen}
        self.assertEqual(len(seen), 3)
        self.assertEqual((by_id[self.driver]["active_holds"], by_id[self.driver]["vehicles_ready"],
                          by_id[self.driver]["account"]), (1, 1, "ACTIVE"))
        self.assertEqual(by_id[self.driver2]["account"], "DISABLED")
        self.assertEqual((by_id[extra]["account"], by_id[extra]["eligible_now"]), ("NONE", False))
        self.assertEqual({d["driver_id"] for d in self.reads.ops_drivers(OPS, {"eligible": False})["items"]}, {extra})
        self.code("INVALID_FILTER", lambda: self.reads.ops_drivers(OPS, {"eligible": "yes"}))
        self.code("INVALID_FILTER", lambda: self.reads.ops_riders(OPS, {"eligible": True}))
        riders = {r["rider_id"]: r for r in self.reads.ops_riders(OPS, limit=100)["items"]}
        self.assertEqual((riders[self.rider]["rides"], riders[self.rider]["open_rides"]), (1, 1))
        self.assertEqual((riders[self.other]["rides"], riders[self.other]["canceled_rides"]), (1, 1))
        self.assertEqual(riders[self.other]["account"], "ACTIVE")
        text = json.dumps(seen)
        self.assertNotIn("password_hash", text)
        self.assertNotIn("salt", text)


if __name__ == "__main__":
    unittest.main()
