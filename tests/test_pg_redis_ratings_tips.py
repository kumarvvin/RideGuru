# SPDX-License-Identifier: AGPL-3.0-only
"""#246 post-trip rating and one synthetic tip on real PostgreSQL 16 and Redis 7.

Every ride is a real journey through the protected facade: Redis presence and discovery, offer,
booking, PIN start and completion with the simulated capture. Nothing is inserted behind it.
"""
from datetime import datetime, timedelta, timezone
import threading
import time
import unittest
from unittest.mock import patch

import test_pg_redis_return_advisory as advisory
from backend import postgres_ratings_tips as rt
from backend.postgres_console_reads import PostgresConsoleReads
from backend.postgres_finance_reconcile import PostgresFinanceReconcile
from backend.postgres_staff_access import PostgresStaffAccess
from backend.postgres_reservations import ReservationError

uid = advisory.uid


class RatingsTipsTests(advisory.ReturnAdvisoryTests):
    def completed(self, fare=6000, capture=True, rider=None):
        """driver_one completes one ride IAH -> Katy for `rider` (default rider_one)."""
        token = rider or self.rider_t
        start = datetime.now(timezone.utc) + timedelta(seconds=3)
        ride = self.ride(token, start, "IAH", "Katy")
        self.lease("IAH")
        self.invite(ride, token)
        self.book(ride, token, fare=fare)
        self.cmd("arrive", ride, 3, self.driver_t)
        pin = self.cmd("issue_pickup_pin", ride, 4, token)["pin"]
        time.sleep(max(0, (start - datetime.now(timezone.utc)).total_seconds()) + .05)
        self.cmd("start_ride", ride, 4, self.driver_t, pin=pin)
        if capture:
            self.cmd("complete_ride", ride, 5, self.driver_t)
        else:
            with patch.object(self.preview._capture, "record", side_effect=ReservationError("CAPTURE_NOT_ALLOWED")):
                self.assertEqual(self.cmd("complete_ride", ride, 5, self.driver_t)["payment_status"], "UNCONFIRMED_TEST")
        return ride

    def rate(self, ride, stars=5, tags=(), token=None, key=None):
        return self.run_("rate_ride", {"key": key or uid(), "ride_id": ride, "stars": stars, "tags": list(tags)},
                         token or self.rider_t)

    def tip(self, ride, choice="AMOUNT", amount=500, token=None, key=None):
        return self.run_("tip_ride", {"key": key or uid(), "ride_id": ride, "choice": choice, "amount_cents": amount},
                         token or self.rider_t)

    def staff_token(self):
        staff = PostgresStaffAccess(self.connect, self.schema)
        staff.provision_test_member("lead_tips", "synthetic-lead-passphrase", "LEAD")
        return staff.login("lead_tips", "synthetic-lead-passphrase")["token"]

    def err(self, code, fn):
        with self.assertRaises(ReservationError) as caught:
            fn()
        self.assertEqual(caught.exception.code, code)

    def fares_and_holds(self):
        with self.db.transaction() as c:
            out = {}
            for t in ("ride", "reservation", "trip_completion", "test_payment_authorization", "capture_journal"):
                c.execute(f"""SELECT md5(coalesce(string_agg(x::text, '|' ORDER BY x::text), '')) FROM "{t}" x""")
                out[t] = c.fetchone()[0]
            return out

    def test_rating_rules_privacy_and_thresholds(self):
        ride = self.completed()
        self.err("FORBIDDEN", lambda: self.rate(ride, token=self.driver_t))
        self.err("NOT_FOUND", lambda: self.rate(ride, token=self.other_t))
        self.err("INVALID_NUMBER", lambda: self.rate(ride, stars=0))
        self.err("INVALID_NUMBER", lambda: self.rate(ride, stars=6))
        self.err("INVALID_TAGS", lambda: self.rate(ride, tags=["Nice driver"]))      # no free text
        self.err("INVALID_TAGS", lambda: self.rate(ride, tags=["ON_TIME", "ON_TIME"]))
        self.err("INVALID_TAGS", lambda: self.rate(ride, tags=["ON_TIME", "FRIENDLY", "CLEAN_CAR", "SAFE_DRIVING"]))
        key = uid()
        first = self.rate(ride, 4, ["SAFE_DRIVING", "ON_TIME"], key=key)
        self.assertEqual((first["stars"], first["tags"], first["replayed"]), (4, ["ON_TIME", "SAFE_DRIVING"], False))
        self.assertTrue(self.rate(ride, 4, ["ON_TIME", "SAFE_DRIVING"], key=key)["replayed"])   # exact replay
        self.err("IDEMPOTENCY_CONFLICT", lambda: self.rate(ride, 5, ["ON_TIME", "SAFE_DRIVING"], key=key))
        self.err("ALREADY_RATED", lambda: self.rate(ride, 5))
        with self.db.transaction() as c, self.assertRaises(Exception):
            c.execute(f'UPDATE "{self.schema}".trip_rating SET stars=1 WHERE ride_id=%s', (ride,))
        # The passenger's receipt shows their own rating; the driver's never does.
        mine = self.run_("completion_status", {"ride_id": ride}, self.rider_t)
        self.assertEqual(mine["rating"], {"stars": 4, "tags": ["ON_TIME", "SAFE_DRIVING"], "rated_at": first["rated_at"]})
        theirs = self.run_("completion_status", {"ride_id": ride}, self.driver_t)
        self.assertNotIn("rating", theirs)
        statement = self.run_("driver_statement", {"from": None, "to": None, "limit": 20, "before": None}, self.driver_t)
        self.assertNotIn("stars", str(statement))
        # Below 3 ratings the driver sees nothing, not even the count.
        self.assertEqual(self.run_("driver_rating", {}, self.driver_t),
                         {"count": None, "average": None, "minimum": 3, "shown": False, "synthetic": True})
        self.err("FORBIDDEN", lambda: self.run_("driver_rating", {}, self.rider_t))
        # Not completed yet: refused. Window closed: refused.
        pending = self.ride(self.rider_t, datetime.now(timezone.utc) + timedelta(hours=2), "IAH", "Katy")
        self.err("RIDE_NOT_COMPLETED", lambda: self.rate(pending))
        late = self.completed()
        with patch.object(rt, "RATING_WINDOW_S", 0):
            self.err("RATING_WINDOW_CLOSED", lambda: self.rate(late))
        # The database refuses a writer that skips the service (window and ownership).
        with self.db.transaction() as c:
            c.execute(f"""SELECT h.id, h.driver_id, c.completed_at FROM "{self.schema}".reservation h
                          JOIN "{self.schema}".trip_completion c ON c.reservation_id=h.id WHERE h.ride_id=%s""", (late,))
            res, driver, done = c.fetchone()
        for rider, at in ((self.rider, done + timedelta(days=8)), (self.other, done + timedelta(minutes=1))):
            with self.assertRaises(Exception) as caught, self.db.transaction() as c:
                c.execute(f"""INSERT INTO "{self.schema}".trip_rating (reservation_id, ride_id, rider_id, driver_id,
                              stars, command_key, rated_at) VALUES (%s,%s,%s,%s,5,%s,%s)""",
                          (res, late, rider, driver, uid(), at))
            self.assertEqual(getattr(caught.exception, "sqlstate", None), "RG002")
        # Third rating: the driver now sees count and average.
        third = self.completed()
        self.rate(third, 3)
        self.rate(late, 5)
        self.assertEqual(self.run_("driver_rating", {}, self.driver_t),
                         {"count": 3, "average": 4.0, "minimum": 3, "shown": True, "synthetic": True})

    def test_offer_shows_driver_average_only_from_five_ratings(self):
        for stars in (5, 4, 5, 4):
            self.rate(self.completed(), stars)
        ride = self.ride(self.other_t, datetime.now(timezone.utc) + timedelta(minutes=30), "IAH", "Katy")
        self.lease("IAH")
        self.invite(ride, self.other_t)
        self.cmd("offer", ride, 1, self.driver_t, fare_cents=7000)
        offers = self.run_("passenger_ride", {"ride_id": ride}, self.other_t)["offers"]
        self.assertEqual([o["driver_rating"] for o in offers], [None])               # 4 ratings: hidden
        self.rate(self.completed(), 5)
        self.lease("IAH")
        offers = self.run_("passenger_ride", {"ride_id": ride}, self.other_t)["offers"]
        self.assertEqual([o["driver_rating"] for o in offers], [{"average": 4.6, "count": 5}])
        self.assertNotIn(str(self.driver), str(offers))                              # never the driver's id

    def test_tip_rules_ledger_statement_finance(self):
        ride = self.completed(fare=6000)
        before = self.fares_and_holds()
        self.err("FORBIDDEN", lambda: self.tip(ride, token=self.driver_t))
        self.err("NOT_FOUND", lambda: self.tip(ride, token=self.other_t))
        self.err("INVALID_TIP", lambda: self.tip(ride, "AMOUNT", 99))
        self.err("INVALID_NUMBER", lambda: self.tip(ride, "AMOUNT", 5001))
        self.err("INVALID_TIP", lambda: self.tip(ride, "NONE", 100))
        self.err("INVALID_TIP", lambda: self.tip(ride, "PERCENT_15", 900))     # the server computes percentages
        self.err("INVALID_FIELDS", lambda: self.tip(ride, "PERCENT_25", 0))
        key = uid()
        tipped = self.tip(ride, "PERCENT_15", 0, key=key)
        self.assertEqual((tipped["tip_cents"], tipped["fare_cents"], tipped["total_cents"], tipped["label"]),
                         (900, 6000, 6900, "Test tip, no real payment"))
        self.assertTrue(self.tip(ride, "PERCENT_15", 0, key=key)["replayed"])
        self.err("IDEMPOTENCY_CONFLICT", lambda: self.tip(ride, "PERCENT_20", 0, key=key))
        self.err("ALREADY_TIPPED", lambda: self.tip(ride, "AMOUNT", 500))
        self.assertEqual(self.fares_and_holds(), before)          # fare, hold, completion and capture unchanged
        with self.db.transaction() as c, self.assertRaises(Exception):
            c.execute(f'UPDATE "{self.schema}".trip_tip SET amount_cents=5000 WHERE ride_id=%s', (ride,))
        # Receipt, driver statement and staff finance: tip apart from the fare.
        receipt = self.run_("completion_status", {"ride_id": ride}, self.rider_t)
        self.assertEqual((receipt["fare_cents"], receipt["tip"]["tip_cents"], receipt["total_cents"]), (6000, 900, 6900))
        self.assertEqual(self.run_("completion_status", {"ride_id": ride}, self.driver_t)["tip"]["tip_cents"], 900)
        statement = self.run_("driver_statement", {"from": None, "to": None, "limit": 20, "before": None}, self.driver_t)
        self.assertEqual((statement["totals"]["fare_cents"], statement["totals"]["captured_gross_cents"],
                          statement["totals"]["tips_cents"]), (6000, 6000, 900))
        self.assertEqual(statement["items"][0]["tip_cents"], 900)
        summary = PostgresFinanceReconcile(self.connect, self.schema).summary(self.staff_token(), {})
        self.assertEqual(summary["tips"]["tip_cents"], 900)
        self.assertEqual(summary["tips"]["tipped_rides"], 1)
        self.assertTrue(summary["tips"]["balanced"])
        self.assertEqual(summary["journal"]["processor_receivable_debit_cents"], 6000)   # fares alone
        self.assertTrue(summary["agrees_with_journal"])
        with self.db.transaction() as c:
            c.execute(f"""SELECT account, side, sum(cents) FROM "{self.schema}".tip_journal_entry GROUP BY 1, 2
                          ORDER BY 2, 1""")
            self.assertEqual(c.fetchall(), [("DRIVER_TIPS_PAYABLE_TEST", "CREDIT", 900),
                                            ("PROCESSOR_RECEIVABLE", "DEBIT", 900)])
            c.execute(f'SELECT side, sum(cents) FROM "{self.schema}".capture_journal_entry GROUP BY 1 ORDER BY 1')
            self.assertEqual(c.fetchall(), [("CREDIT", 6000), ("DEBIT", 6000)])
        # Cap: 20% of $400 is $80, capped at $50. "No tip" is recorded and posts nothing.
        big = self.completed(fare=40000)
        self.assertEqual(self.tip(big, "PERCENT_20", 0)["tip_cents"], 5000)
        none = self.completed(fare=6000)
        self.assertEqual(self.tip(none, "NONE", 0)["tip_cents"], 0)
        with self.db.transaction() as c:
            c.execute(f'SELECT count(*) FROM "{self.schema}".tip_journal_entry WHERE reservation_id IN '
                      f'(SELECT reservation_id FROM "{self.schema}".trip_tip WHERE ride_id=%s)', (none,))
            self.assertEqual(c.fetchone(), (0,))
        # A percent tip below $1 is refused, not rounded up.
        small = self.completed(fare=500)
        self.err("TIP_TOO_SMALL", lambda: self.tip(small, "PERCENT_10", 0))
        self.assertEqual(self.tip(small, "AMOUNT", 100)["tip_cents"], 100)

    def test_tip_needs_confirmed_capture_and_window(self):
        unconfirmed = self.completed(capture=False)
        self.err("TIP_NOT_AVAILABLE", lambda: self.tip(unconfirmed))
        self.assertEqual(self.rate(unconfirmed, 5)["stars"], 5)        # rating does not depend on payment
        late = self.completed()
        with patch.object(rt, "TIP_WINDOW_S", 0):
            self.err("TIP_WINDOW_CLOSED", lambda: self.tip(late))
        canceled = self.ride(self.rider_t, datetime.now(timezone.utc) + timedelta(hours=2), "IAH", "Katy")
        self.cmd("cancel", canceled, 1, self.rider_t)
        self.err("RIDE_NOT_COMPLETED", lambda: self.tip(canceled))
        self.err("RIDE_NOT_COMPLETED", lambda: self.rate(canceled))
        # Revoked session: refused.
        self.run_("logout", {}, self.rider_t)
        with self.assertRaises(ReservationError):
            self.tip(late)

    def test_concurrent_tips_and_ratings_record_once(self):
        ride = self.completed()
        results, errors = [], []

        def attempt(fn):
            try:
                results.append(fn())
            except ReservationError as exc:
                errors.append(exc.code)
        # Different keys at once: exactly one tip wins.
        threads = [threading.Thread(target=attempt, args=(lambda a=a: self.tip(ride, "AMOUNT", a),))
                   for a in (300, 400, 500, 600)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(len(results), 1)
        self.assertEqual(sorted(set(errors)), ["ALREADY_TIPPED"])
        # The same key at once: one write, every caller gets that one result.
        key, results[:], errors[:] = uid(), [], []
        threads = [threading.Thread(target=attempt, args=(lambda: self.rate(ride, 5, ["ON_TIME"], key=key),))
                   for _ in range(4)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(errors, [])
        self.assertEqual({r["rated_at"] for r in results}, {results[0]["rated_at"]})
        with self.db.transaction() as c:
            c.execute(f'SELECT count(*) FROM "{self.schema}".trip_tip WHERE ride_id=%s', (ride,))
            self.assertEqual(c.fetchone(), (1,))
            c.execute(f'SELECT count(*) FROM "{self.schema}".trip_rating WHERE ride_id=%s', (ride,))
            self.assertEqual(c.fetchone(), (1,))
            c.execute(f'SELECT side, sum(cents) FROM "{self.schema}".tip_journal_entry GROUP BY 1 ORDER BY 1')
            rows = c.fetchall()
            self.assertEqual(rows[0][1], rows[1][1])

    def test_staff_ride_detail_shows_rating_and_tip(self):
        ride = self.completed()
        self.rate(ride, 5, ["CLEAN_CAR"])
        self.tip(ride, "AMOUNT", 700)
        staff = self.staff_token()
        detail = PostgresConsoleReads(self.connect, self.schema).staff_ops_ride(staff, ride)
        self.assertEqual(detail["rating"], {"stars": 5, "tags": ["CLEAN_CAR"]})
        self.assertEqual(detail["tip"], {"basis": "AMOUNT", "tip_cents": 700, "label": "Test tip, no real payment"})
        with self.assertRaises(ReservationError):                     # staff cannot rate or tip
            self.preview.execute("rate_ride", {"key": uid(), "ride_id": ride, "stars": 1, "tags": []}, token=staff)


def load_tests(loader, tests, pattern):
    return unittest.TestSuite(RatingsTipsTests(n) for n in (
        "test_rating_rules_privacy_and_thresholds", "test_offer_shows_driver_average_only_from_five_ratings",
        "test_tip_rules_ledger_statement_finance", "test_tip_needs_confirmed_capture_and_window",
        "test_concurrent_tips_and_ratings_record_once", "test_staff_ride_detail_shows_rating_and_tip"))


if __name__ == "__main__":
    unittest.main()
