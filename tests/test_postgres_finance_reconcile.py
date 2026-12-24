# SPDX-License-Identifier: AGPL-3.0-only
"""#192: finance reconciliation over the #181 journal, on real PostgreSQL.

Rides are taken through Codex's commands (request, offer, reserve, assign, arrive, PIN,
authorization, start, complete, capture). Tampering and clock shifts use
session_replication_role=replica, which only a test superuser can set, to stand in for a
bad writer or a different day; the module under test never does this.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import secrets
import threading
import time
import unittest

import test_postgres_reservations as base
from backend.postgres_finance_reconcile import EXCEPTIONS, PostgresFinanceReconcile, evidence_digest
from backend.postgres_reservations import ReservationError
from backend.postgres_staff_access import PostgresStaffAccess
from backend.postgres_trip_completion import PostgresTripCompletion, TestCaptureEvidence, TestCaptureEvidenceStore
from backend.postgres_trip_start import TestAuthorizationEvidence, TestPaymentEvidenceStore

uid = base.uid
PW = "synthetic-testing-passphrase"


class FinanceReconcileTests(base.PostgresReservationTests):
    def setUp(self):
        super().setUp()
        _, _, members = self.authenticated()
        self.t_rider, self.t_driver = members["rider_one"][1], members["driver_one"][1]
        self.secret = secrets.token_bytes(32)
        self.api = PostgresTripCompletion(self.connect, self.schema, pickup_key=self.secret)
        with self.db.transaction() as c:
            c.execute("UPDATE driver SET available_from=%s", (datetime.now(timezone.utc) - timedelta(hours=1),))
        self.fin = PostgresFinanceReconcile(self.connect, self.schema)
        staff = PostgresStaffAccess(self.connect, self.schema)
        self.staff = staff
        for name, role in (("treasurer_one", "TREASURER"), ("treasurer_two", "TREASURER"),
                           ("auditor_one", "AUDITOR"), ("support_one", "SUPPORT")):
            staff.provision_test_member(name, PW, role)
        self.treasurer = staff.login("treasurer_one", PW)["token"]
        self.treasurer2 = staff.login("treasurer_two", PW)["token"]
        self.auditor = staff.login("auditor_one", PW)["token"]
        self.support = staff.login("support_one", PW)["token"]

    # ---------- a ride through Codex's commands ----------
    def completed(self, fare=7500, capture=True, duration=600, valid_after_end=3600):
        start = datetime.now(timezone.utc) + timedelta(seconds=1.5)
        end = start + timedelta(seconds=duration)
        ride = self.db.request(self.rider, uid(), start, end, 2)["ride_id"]
        self.invite(ride, self.driver)
        offer = self.db.offer(self.driver, uid(), ride, 1, fare)["offer_id"]
        held = self.api.reserve(self.t_rider, uid(), ride, 1, offer)
        vehicle = uid()
        with self.db.transaction() as c:
            c.execute("INSERT INTO synthetic_vehicle VALUES (%s,%s,4,true,%s)", (vehicle, self.driver, end + timedelta(hours=2)))
        self.api.assign(self.t_driver, uid(), ride, 2, vehicle)
        self.api.arrive(self.t_driver, uid(), ride, 3)
        evidence = TestAuthorizationEvidence(held["reservation_id"], uid(), held["fare_cents"], "USD",
                                             end + timedelta(seconds=valid_after_end))
        pin = self.api.issue_pickup_pin(self.t_rider, uid(), ride, 4)["pin"]
        TestPaymentEvidenceStore(self.connect, self.schema).record(ride, evidence)
        self.wait_pickup(start)
        self.api.start_ride(self.t_driver, uid(), ride, 4, pin)
        self.api.complete_ride(self.t_driver, uid(), ride, 5)
        if capture:
            self.capture(ride, evidence)
        return {"ride": ride, "reservation": held["reservation_id"], "fare": fare, "evidence": evidence}

    def capture(self, ride, evidence):
        with self.db.transaction() as c:
            now = c.execute("SELECT clock_timestamp()").fetchone()[0]
        TestCaptureEvidenceStore(self.connect, self.schema).record(
            ride, TestCaptureEvidence(evidence.reservation_id, evidence.provider_reference, uid(),
                                      evidence.fare_cents, "USD", now))

    def tamper(self, sql, args=()):
        with self.db.transaction() as c:
            c.execute("SET LOCAL session_replication_role = replica")
            c.execute(sql, args)

    def money(self):
        """Every money-bearing row, to prove reviews and reports change none."""
        with self.db.transaction() as c:
            return [c.execute(f"SELECT * FROM {t} ORDER BY 1").fetchall() for t in
                    ("reservation", "offer", "test_payment_authorization", "trip_completion", "capture_journal")]

    def row(self, reservation, **query):
        items = self.fin.rides(self.treasurer, {"limit": 100, **query})["items"]
        return next(x for x in items if x["reservation_id"] == reservation)

    # ---------- tests ----------
    def test_totals_equal_journal_and_uncaptured_is_never_collected(self):
        paid = self.completed(fare=7500)
        due = self.completed(fare=6100, capture=False)
        lapsed = self.completed(fare=4300, capture=False, duration=2, valid_after_end=1)
        time.sleep(max(0, (lapsed["evidence"].valid_until - datetime.now(timezone.utc)).total_seconds()) + .2)
        before = self.money()
        s = self.fin.summary(self.treasurer)
        self.assertEqual(self.money(), before)
        t = s["totals"]
        self.assertEqual((t["rides"], t["fare_cents"], t["collected_cents"], t["receivable_cents"]),
                         (3, 7500 + 6100 + 4300, 7500, 6100 + 4300))
        self.assertEqual(t["collected_cents"], s["journal"]["processor_receivable_debit_cents"])
        self.assertEqual(t["unallocated_cents"], s["journal"]["unallocated_ride_funds_credit_cents"])
        self.assertTrue(s["journal"]["balanced"])
        self.assertTrue(s["agrees_with_journal"])
        self.assertTrue(s["complete"])
        self.assertEqual(s["by_payment_state"], {"CAPTURED": {"rides": 1, "fare_cents": 7500},
                                                 "CAPTURE_REQUIRED": {"rides": 1, "fare_cents": 6100},
                                                 "AUTHORIZATION_EXPIRED": {"rides": 1, "fare_cents": 4300}})
        self.assertEqual(self.row(paid["reservation"])["exceptions"], [])
        self.assertEqual(self.row(due["reservation"])["exceptions"], ["NOT_CAPTURED"])
        gone = self.row(lapsed["reservation"])
        # An expired authorization is an exception, never a success.
        self.assertEqual((gone["payment_state"], gone["collected_cents"], gone["receivable_cents"], gone["exceptions"]),
                         ("AUTHORIZATION_EXPIRED", 0, 4300, ["AUTHORIZATION_EXPIRED"]))
        self.assertEqual(s["exceptions_open"], 2)
        # Filters, the driver table and the CSV come from the same rows.
        self.assertEqual(self.fin.rides(self.treasurer, {"payment_state": "CAPTURED"})["total"], 1)
        self.assertEqual(self.fin.drivers(self.treasurer)["items"][0]["collected_cents"], 7500)
        self.assertEqual(self.fin.drivers(self.treasurer)["items"][0]["uncollected_rides"], 2)
        csv = self.fin.export(self.treasurer)
        self.assertEqual(csv["rows"], 3)
        self.assertNotIn(self.rider, csv["csv"])
        self.assertTrue(csv["filename"].endswith("-test-data.csv"))
        for bad in ({"payment_state": "PAID"}, {"from": "2026-13-01"}, {"from": "2026-12-05", "to": "2026-12-01"},
                    {"from": "2025-01-01", "to": "2026-12-01"}, {"where": "1=1"}, {"limit": 0}, {"limit": 101}):
            with self.subTest(bad=bad):
                with self.assertRaises(ReservationError):
                    self.fin.rides(self.treasurer, bad)
        self.assertEqual(self.money(), before)

    def test_tampered_journal_and_records_are_detected(self):
        paid = self.completed(fare=7500)
        other = self.completed(fare=5200)
        due = self.completed(fare=6100, capture=False)
        self.tamper("UPDATE capture_journal SET amount_cents=amount_cents+100 WHERE reservation_id=%s",
                    (paid["reservation"],))
        self.tamper("DELETE FROM capture_journal WHERE reservation_id=%s", (other["reservation"],))
        self.tamper("UPDATE test_payment_authorization SET status='AUTHORIZED_TEST' WHERE reservation_id=%s",
                    (due["reservation"],))
        self.tamper("UPDATE offer SET fare_cents=fare_cents+1 WHERE ride_id=%s", (due["ride"],))
        self.assertIn("CAPTURE_ENTRY_MISMATCH", self.row(paid["reservation"])["exceptions"])
        missing = self.row(other["reservation"])
        # The payment says captured, but only the journal counts as collected.
        self.assertEqual((missing["exceptions"], missing["collected_cents"], missing["receivable_cents"]),
                         (["CAPTURE_ENTRY_MISSING"], 0, 5200))
        self.assertEqual(sorted(self.row(due["reservation"])["exceptions"]),
                         ["CAPTURE_OBLIGATION_MISSING", "QUOTE_CHANGED"])
        s = self.fin.summary(self.treasurer)
        # Totals still equal the journal as it now stands: never the payment record's claim.
        self.assertEqual(s["totals"]["collected_cents"], 7600)
        self.assertTrue(s["agrees_with_journal"])
        self.tamper("DELETE FROM trip_completion WHERE reservation_id=%s", (paid["reservation"],))
        self.assertIn("COMPLETION_MISSING", self.row(paid["reservation"])["exceptions"])

    def test_reports_are_read_only_one_snapshot_and_refuse_partial_sources(self):
        due = self.completed(fare=6100, capture=False)
        with self.assertRaises(ReservationError) as e:
            with self.fin._snapshot(self.treasurer) as s:
                s.cur.execute("UPDATE test_payment_authorization SET status='CAPTURED_TEST'")
        self.assertEqual(e.exception.code, "READ_ONLY")
        # A capture committed while a report runs is wholly outside it.
        with self.fin._snapshot(self.treasurer) as s:
            rows, _ = self.fin._rows(s, *self.fin._period({}, s.now))
            self.capture(due["ride"], due["evidence"])
            journal = self.fin._journal(s.cur, *self.fin._period({}, s.now))
        self.assertEqual((rows[0]["collected_cents"], journal["debit_cents"]), (0, 0))
        self.assertEqual(self.fin.summary(self.treasurer)["journal"]["debit_cents"], 6100)
        self.tamper("DROP VIEW capture_journal_entry")
        with self.assertRaises(ReservationError) as e:
            self.fin.summary(self.treasurer)
        self.assertEqual(e.exception.code, "FINANCE_SOURCE_MISSING")

    def test_access_follows_staff_roles(self):
        self.completed(capture=False)
        for token in (self.t_rider, self.t_driver, self.support):
            for read in (self.fin.summary, self.fin.rides, self.fin.drivers, self.fin.exceptions, self.fin.export):
                with self.subTest(read=read.__name__):
                    self.code("FORBIDDEN", lambda: read(token))
        self.assertEqual(self.fin.exceptions(self.auditor)["can_review"], False)
        self.assertEqual(self.fin.exceptions(self.treasurer)["can_review"], True)
        e = self.fin.exceptions(self.auditor)["items"][0]
        self.code("FORBIDDEN", lambda: self.fin.review(self.auditor, uid(), e["code"], e["reservation_id"], 0,
                                                       "ACKNOWLEDGE", "LOOKING_INTO_IT"))
        self.code("UNAUTHENTICATED", lambda: self.fin.summary("not-a-token"))
        # Suspending a treasurer takes effect on their next call.
        with self.db.transaction() as c:
            c.execute("""UPDATE staff_member SET status='SUSPENDED' WHERE principal_id=
                         (SELECT id FROM pilot_principal WHERE username='treasurer_two')""")
        self.code("FORBIDDEN", lambda: self.fin.summary(self.treasurer2))

    def test_review_is_versioned_idempotent_audited_and_moves_no_money(self):
        due = self.completed(fare=6100, capture=False)
        before = self.money()
        e = self.fin.exceptions(self.treasurer)["items"][0]
        self.assertEqual((e["code"], e["status"], e["version"]), ("NOT_CAPTURED", "OPEN", 0))
        key = uid()
        args = ("NOT_CAPTURED", due["reservation"], 0, "ACKNOWLEDGE", "LOOKING_INTO_IT", "Synthetic note")
        done = self.fin.review(self.treasurer, key, *args)
        self.assertEqual((done["version"], done["status"]), (1, "ACKNOWLEDGED"))
        self.assertEqual(self.fin.review(self.treasurer, key, *args), done)
        self.code("IDEMPOTENCY_MISMATCH", lambda: self.fin.review(self.treasurer, key, *args[:4], "TEST_DATA"))
        self.code("STALE_VERSION", lambda: self.fin.review(self.treasurer, uid(), *args))
        self.code("EXPLAIN_NEEDS_FINDING", lambda: self.fin.review(
            self.treasurer, uid(), "NOT_CAPTURED", due["reservation"], 1, "EXPLAIN", "LOOKING_INTO_IT"))
        self.code("NOT_FOUND", lambda: self.fin.review(self.treasurer, uid(), "MADE_UP", due["reservation"], 1,
                                                       "ACKNOWLEDGE", "TEST_DATA"))
        self.code("EXCEPTION_CLEARED", lambda: self.fin.review(self.treasurer, uid(), "QUOTE_CHANGED",
                                                               due["reservation"], 0, "ACKNOWLEDGE", "TEST_DATA"))
        # Two treasurers at the same version: exactly one review is written.
        barrier = threading.Barrier(2)

        def explain(token):
            barrier.wait(timeout=5)
            try:
                return self.fin.review(token, uid(), "NOT_CAPTURED", due["reservation"], 1, "EXPLAIN",
                                       "TIMING_DIFFERENCE")["version"]
            except ReservationError as error:
                return error.code
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = sorted(map(str, pool.map(explain, (self.treasurer, self.treasurer2))))
        self.assertEqual(results, ["2", "STALE_VERSION"])
        e = self.fin.exceptions(self.treasurer, {"status": "EXPLAINED"})["items"][0]
        self.assertEqual((e["version"], e["review"]["reason"]), (2, "TIMING_DIFFERENCE"))
        self.assertEqual(self.fin.summary(self.treasurer)["exceptions_open"], 0)
        self.assertEqual(self.money(), before)
        with self.db.transaction() as c:
            audits = c.execute("SELECT count(*) FROM staff_audit WHERE action='staff.finance_review' AND target_id=%s",
                               (due["reservation"],)).fetchone()[0]
        self.assertEqual(audits, 2)
        import psycopg
        for sql in ("UPDATE finance_exception_review SET reason_code='TEST_DATA'", "DELETE FROM finance_exception_review"):
            with self.assertRaises(psycopg.errors.CheckViolation):
                with self.db.transaction() as c:
                    c.execute(sql)
        # New evidence: once captured, the exception clears and its reviews stay as history.
        self.capture(due["ride"], due["evidence"])
        self.assertEqual(self.fin.exceptions(self.treasurer)["total"], 0)
        self.code("EXCEPTION_CLEARED", lambda: self.fin.review(self.treasurer, uid(), "NOT_CAPTURED",
                                                               due["reservation"], 2, "ACKNOWLEDGE", "TEST_DATA"))

    def test_changed_evidence_reopens_a_review(self):
        due = self.completed(fare=6100, capture=False)
        self.fin.review(self.treasurer, uid(), "NOT_CAPTURED", due["reservation"], 0, "EXPLAIN", "TEST_DATA")
        self.assertEqual(self.fin.exceptions(self.treasurer)["items"][0]["status"], "EXPLAINED")
        self.tamper("UPDATE test_payment_authorization SET valid_until=valid_until+interval '1 day' WHERE reservation_id=%s",
                    (due["reservation"],))
        e = self.fin.exceptions(self.treasurer)["items"][0]
        self.assertEqual((e["status"], e["version"]), ("OPEN", 0))

    def test_houston_day_boundary_counts_each_ride_once(self):
        late = self.completed(fare=7500)
        early = self.completed(fare=5200)
        # 05:59:59Z on Dec 2 is 23:59:59 on Dec 1 in Houston (CST); 06:00:00Z is midnight Dec 2.
        for ride, when in ((late, "2026-12-02T05:59:59+00:00"), (early, "2026-12-02T06:00:00+00:00")):
            self.tamper("UPDATE trip_completion SET completed_at=%s WHERE reservation_id=%s", (when, ride["reservation"]))
            self.tamper("UPDATE reservation SET closed_at=%s WHERE id=%s", (when, ride["reservation"]))
        dec1 = self.fin.summary(self.treasurer, {"from": "2026-12-01", "to": "2026-12-01"})
        dec2 = self.fin.summary(self.treasurer, {"from": "2026-12-02", "to": "2026-12-02"})
        both = self.fin.summary(self.treasurer, {"from": "2026-12-01", "to": "2026-12-02"})
        self.assertEqual((dec1["totals"]["collected_cents"], dec2["totals"]["collected_cents"]), (7500, 5200))
        self.assertEqual((both["totals"]["rides"], both["totals"]["collected_cents"]), (2, 12700))
        self.assertTrue(dec1["agrees_with_journal"] and dec2["agrees_with_journal"] and both["agrees_with_journal"])
        self.assertEqual(self.fin.rides(self.treasurer, {"from": "2026-12-01", "to": "2026-12-01"})["items"][0]["day"],
                         "2026-12-01")

    def test_evidence_digest_and_codes(self):
        row = {"reservation_id": "r", "fare_cents": 1, "offer_fare_cents": 1, "authorized_cents": 1,
               "authorization_status": "CAPTURE_REQUIRED", "authorization_valid_until": "t", "collected_cents": 0,
               "journal_debit_cents": 0, "journal_credit_cents": 0, "has_completion": True, "payment_state": "X"}
        self.assertNotEqual(evidence_digest("NOT_CAPTURED", row), evidence_digest("NOT_CAPTURED", {**row, "fare_cents": 2}))
        self.assertNotEqual(evidence_digest("NOT_CAPTURED", row), evidence_digest("QUOTE_CHANGED", row))
        self.assertTrue(all(len(code) <= 40 and code.isupper() for code in EXCEPTIONS))

    def code(self, expected, fn):
        with self.assertRaises(ReservationError) as e:
            fn()
        self.assertEqual(e.exception.code, expected)


def load_tests(loader, tests, pattern):
    # Only this file's tests: the base class's own are run by their own file.
    names = [n for n in vars(FinanceReconcileTests) if n.startswith("test_")]
    return unittest.TestSuite(FinanceReconcileTests(n) for n in names)
