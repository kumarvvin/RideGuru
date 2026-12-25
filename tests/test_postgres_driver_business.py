# SPDX-License-Identifier: AGPL-3.0-only
"""#189: driver businesses on real PostgreSQL (customers, codes, preferences, owner-entered rides)."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import threading
import unittest

import test_postgres_reservations as base
from backend.postgres_driver_business import JOIN_TRIES_PER_HOUR, PostgresDriverBusiness
from backend.postgres_reservations import ReservationError

uid = base.uid
OPEN_ALL_DAY = {"name": "Synthetic Airport Rides", "booking_days": 7, "notice_minutes": 30, "buffer_minutes": 15,
                "max_rides_per_day": 13, "marketplace": "FILL_GAPS", "workdays": [0, 1, 2, 3, 4, 5, 6],
                "day_start": "00:00", "day_end": "23:59"}


class DriverBusinessTests(base.PostgresReservationTests):
    def setUp(self):
        super().setUp()
        _, _, members = self.authenticated()
        self.t_rider, self.t_other = members["rider_one"][1], members["rider_two"][1]
        self.t_driver, self.t_driver2 = members["driver_one"][1], members["driver_two"][1]
        self.biz = PostgresDriverBusiness(self.connect, self.schema)

    # ---------- helpers ----------
    def code(self, expected, fn):
        with self.assertRaises(ReservationError) as e:
            fn()
        self.assertEqual(e.exception.code, expected)

    def guarded(self, reason, fn, state=None):
        """A guard on Codex's tables refused: RG001 for dispatch guards, RGB01 for the hold rules."""
        state = state or ("RGB01" if reason in ("OUTSIDE_WORKING_HOURS", "BUFFER", "DAILY_LIMIT") else "RG001")
        import psycopg
        with self.assertRaises(psycopg.Error) as e:
            fn()
        self.assertEqual((e.exception.sqlstate, e.exception.diag.message_primary), (state, reason))

    def tamper(self, sql, args=()):
        with self.db.transaction() as c:
            c.execute("SET LOCAL session_replication_role = replica")
            c.execute(sql, args)

    def open_business(self, **changes):
        return self.biz.configure(self.t_driver, uid(), 0, {**OPEN_ALL_DAY, **changes})

    def customer(self, token=None):
        code = self.biz.issue_code(self.t_driver, uid())["code"]
        return self.biz.join(token or self.t_rider, uid(), code, True)

    def propose(self, offset=timedelta(0), minutes=60, token=None, rider=None):
        start = self.start + offset
        return self.biz.propose(token or self.t_driver, uid(), rider or self.rider, start,
                                start + timedelta(minutes=minutes), 2, 6800)

    def parallel(self, *fns):
        barrier = threading.Barrier(len(fns))

        def run(fn):
            barrier.wait(timeout=5)
            try:
                return fn()
            except ReservationError as error:
                return error.code
        with ThreadPoolExecutor(max_workers=len(fns)) as pool:
            return [f.result(timeout=25) for f in [pool.submit(run, fn) for fn in fns]]

    def count(self, sql, args=()):
        with self.db.transaction() as c:
            return c.execute(sql, args).fetchone()[0]

    # ---------- tests ----------
    def test_settings_are_versioned_validated_and_owner_only(self):
        self.assertEqual(self.biz.business(self.t_driver)["enabled"], False)
        key = uid()
        made = self.biz.configure(self.t_driver, key, 0, OPEN_ALL_DAY)
        self.assertEqual((made["version"], made["day_start"], made["workdays"]), (1, "00:00", [0, 1, 2, 3, 4, 5, 6]))
        self.assertEqual(self.biz.configure(self.t_driver, key, 0, OPEN_ALL_DAY)["replayed"], True)
        self.code("IDEMPOTENCY_MISMATCH", lambda: self.biz.configure(self.t_driver, key, 0, {**OPEN_ALL_DAY, "name": "Other"}))
        self.code("STALE_VERSION", lambda: self.biz.configure(self.t_driver, uid(), 0, OPEN_ALL_DAY))
        self.assertEqual(self.biz.configure(self.t_driver, uid(), 1, {**OPEN_ALL_DAY, "buffer_minutes": 30})["version"], 2)
        for bad in ({"name": "X"}, {"booking_days": 8}, {"notice_minutes": 10}, {"buffer_minutes": 61},
                    {"max_rides_per_day": 0}, {"marketplace": "ALL"}, {"workdays": []}, {"workdays": [1, 1]},
                    {"workdays": [7]}, {"day_start": "25:00"}, {"day_start": "21:00", "day_end": "04:00"},
                    {"booking_days": True}, {"extra": 1}):
            with self.subTest(bad=bad):
                self.code("INVALID_SETTINGS", lambda: self.biz.configure(self.t_driver, uid(), 2, {**OPEN_ALL_DAY, **bad}))
        self.code("FORBIDDEN", lambda: self.biz.configure(self.t_rider, uid(), 0, OPEN_ALL_DAY))
        self.code("UNAUTHENTICATED", lambda: self.biz.business("not-a-token"))
        self.assertEqual(self.biz.business(self.t_driver)["customers"], 0)

    def test_codes_are_single_use_digest_only_and_expire(self):
        self.open_business()
        key = uid()
        issued = self.biz.issue_code(self.t_driver, key)
        code = issued["code"]
        self.assertRegex(code, r"^RG-[A-HJ-NP-Z2-9]{10}$")
        # Shown once: a replay doesn't repeat it, and the database never holds it.
        self.assertNotIn("code", self.biz.issue_code(self.t_driver, key))
        with self.db.transaction() as c:
            dump = str(c.execute("SELECT * FROM business_invite_code").fetchall()) + \
                str(c.execute("SELECT response FROM business_command_receipt").fetchall())
        self.assertNotIn(code, dump)
        self.code("CONSENT_REQUIRED", lambda: self.biz.join(self.t_rider, uid(), code, False))
        self.assertEqual(self.biz.join(self.t_rider, uid(), code.lower(), True)["status"], "ACTIVE")
        self.code("CODE_USED", lambda: self.biz.join(self.t_other, uid(), code, True))
        stale = self.biz.issue_code(self.t_driver, uid(), hours=1)["code"]
        self.tamper("UPDATE business_invite_code SET created_at=created_at-interval '3 hours', "
                    "expires_at=expires_at-interval '2 hours' WHERE used_at IS NULL")
        self.code("CODE_EXPIRED", lambda: self.biz.join(self.t_other, uid(), stale, True))
        self.code("FORBIDDEN", lambda: self.biz.join(self.t_driver2, uid(), code, True))
        self.code("FORBIDDEN", lambda: self.biz.issue_code(self.t_rider, uid()))
        self.code("BUSINESS_REQUIRED", lambda: self.biz.issue_code(self.t_driver2, uid()))
        # Wrong guesses count even though each is refused; then even a good code waits an hour.
        for _ in range(JOIN_TRIES_PER_HOUR - 2):
            self.code("NO_SUCH_CODE", lambda: self.biz.join(self.t_other, uid(), "RG-WRONGCODE", True))
        good = self.biz.issue_code(self.t_driver, uid())["code"]
        self.code("TOO_MANY_TRIES", lambda: self.biz.join(self.t_other, uid(), good, True))
        self.assertEqual(self.count("SELECT count(*) FROM business_customer"), 1)

    def test_only_is_never_offered_to_another_driver(self):
        self.open_business()
        self.customer()
        ride = self.db.request(self.rider, uid(), self.start, self.end, 2)["ride_id"]
        self.code("NOT_YOUR_DRIVER", lambda: self.biz.prefer(self.t_rider, uid(), ride, 1, self.driver2, "ONLY"))
        self.code("NOT_FOUND", lambda: self.biz.prefer(self.t_other, uid(), ride, 1, self.driver, "ONLY"))
        self.code("STALE_RIDE", lambda: self.biz.prefer(self.t_rider, uid(), ride, 2, self.driver, "ONLY"))
        self.assertEqual(self.biz.prefer(self.t_rider, uid(), ride, 1, self.driver, "ONLY")["policy"], "ONLY")
        self.guarded("PREFERRED_DRIVER", lambda: self.invite(ride, self.driver2))
        self.invite(ride, self.driver)
        offer = self.db.offer(self.driver, uid(), ride, 1, 6800)["offer_id"]
        self.assertEqual(self.db.reserve(self.rider, uid(), ride, 1, offer)["status"], "RESERVED_TEST")
        # Already offered to someone else: too late to make it ONLY.
        other = self.db.request(self.rider, uid(), self.start + timedelta(hours=3), self.end + timedelta(hours=3), 2)["ride_id"]
        self.invite(other, self.driver2)
        self.code("ALREADY_OFFERED", lambda: self.biz.prefer(self.t_rider, uid(), other, 1, self.driver, "ONLY"))
        # Notice: ONLY needs the owner's notice; FIRST doesn't.
        self.biz.configure(self.t_driver, uid(), 1, {**OPEN_ALL_DAY, "notice_minutes": 1440})
        soon = self.db.request(self.rider, uid(), self.start + timedelta(hours=1), self.end + timedelta(hours=1), 2)["ride_id"]
        self.code("NOTICE_REQUIRED", lambda: self.biz.prefer(self.t_rider, uid(), soon, 1, self.driver, "ONLY"))
        self.assertEqual(self.biz.prefer(self.t_rider, uid(), soon, 1, self.driver, "FIRST")["policy"], "FIRST")
        self.biz.configure(self.t_driver, uid(), 2, {**OPEN_ALL_DAY, "booking_days": 1})
        far = self.db.request(self.rider, uid(), self.start + timedelta(days=2), self.end + timedelta(days=2), 2)["ride_id"]
        self.code("TOO_FAR_AHEAD", lambda: self.biz.prefer(self.t_rider, uid(), far, 1, self.driver, "FIRST"))

    def test_first_falls_back_only_after_its_window(self):
        self.open_business()
        self.customer()
        ride = self.db.request(self.rider, uid(), self.start, self.end, 2)["ride_id"]
        pref = self.biz.prefer(self.t_rider, uid(), ride, 1, self.driver, "FIRST")
        self.assertIsNotNone(pref["first_until"])
        self.guarded("PREFERRED_DRIVER", lambda: self.invite(ride, self.driver2))
        self.tamper("UPDATE ride_driver_preference SET first_until=clock_timestamp()-interval '1 second'")
        self.invite(ride, self.driver2)
        self.assertEqual(self.count("SELECT count(*) FROM invitation WHERE ride_id=%s", (ride,)), 1)

    def test_own_only_owner_gets_only_their_customers(self):
        self.open_business(marketplace="OWN_ONLY")
        market = self.db.request(self.other, uid(), self.start, self.end, 2)["ride_id"]
        self.guarded("OWN_CUSTOMERS_ONLY", lambda: self.invite(market, self.driver))
        self.invite(market, self.driver2)

    def test_dispatch_predicate_reasons_and_stale_offer_at_hold(self):
        """#207 migration 011: one ride-scoped rule for discovery and for the durable guards."""
        def reason(ride, driver):
            with self.db.transaction() as c:
                return c.execute("SELECT ride_driver_dispatch_reason(%s,%s), ride_driver_dispatch_blocked(%s,%s)",
                                 (ride, driver, ride, driver)).fetchone()
        market = self.db.request(self.other, uid(), self.start, self.end, 2)["ride_id"]
        self.assertEqual(reason(market, self.driver), (None, False))       # no business: marketplace as before
        # An offer made while the owner still filled gaps...
        self.open_business()
        self.invite(market, self.driver)
        offer = self.db.offer(self.driver, uid(), market, 1, 5000)["offer_id"]
        # ...can't be held once they take only their own customers.
        self.biz.configure(self.t_driver, uid(), 1, {**OPEN_ALL_DAY, "marketplace": "OWN_ONLY"})
        self.assertEqual(reason(market, self.driver), ("OWN_CUSTOMERS_ONLY", True))
        self.code("DISPATCH_STALE", lambda: self.db.reserve(self.other, uid(), market, 1, offer))
        self.assertEqual(self.count("SELECT count(*) FROM reservation WHERE ride_id=%s", (market,)), 0)
        # Their own customer's ONLY ride is theirs alone; another driver is refused.
        self.customer()
        ride = self.db.request(self.rider, uid(), self.start + timedelta(hours=1), self.end + timedelta(hours=1),
                               2)["ride_id"]
        self.biz.prefer(self.t_rider, uid(), ride, 1, self.driver, "ONLY")
        self.assertEqual(reason(ride, self.driver), (None, False))
        self.assertEqual(reason(ride, self.driver2), ("PREFERRED_DRIVER", True))
        # Outside working hours the owner isn't offered the ride at all.
        with self.db.transaction() as c:
            weekday = c.execute("SELECT extract(isodow FROM %s::timestamptz AT TIME ZONE 'America/Chicago')::int - 1",
                                (self.start + timedelta(hours=1),)).fetchone()[0]
        self.biz.configure(self.t_driver, uid(), 2, {**OPEN_ALL_DAY, "marketplace": "OWN_ONLY",
                                                      "workdays": [d for d in range(7) if d != weekday]})
        self.assertEqual(reason(ride, self.driver), ("OUTSIDE_WORKING_HOURS", True))

    def test_confirmed_proposal_books_through_canonical_ride_creation(self):
        """#207: confirmation uses Codex's _create_ride; one ride, one audit event, one outbox row."""
        from backend.postgres_staff_access import PostgresStaffAccess
        from backend.postgres_support_compliance import PostgresSupportCompliance
        self.open_business()
        self.customer()
        p = self.propose()
        before = [self.count(f"SELECT count(*) FROM {t}") for t in ("ride", "audit_event", "outbox")]
        key = uid()
        confirmed = self.biz.answer(self.t_rider, key, p["proposal_id"], 1, True)
        self.assertEqual(confirmed["status"], "CONFIRMED")
        ride = confirmed["ride_id"]
        # A duplicate confirmation (same key) returns the same answer and books nothing more.
        self.assertEqual(self.biz.answer(self.t_rider, key, p["proposal_id"], 1, True), {**confirmed, "replayed": True})
        self.code("STALE_VERSION", lambda: self.biz.answer(self.t_rider, uid(), p["proposal_id"], 1, True))
        self.code("NOT_OPEN", lambda: self.biz.answer(self.t_rider, uid(), p["proposal_id"], 2, True))
        after = [self.count(f"SELECT count(*) FROM {t}") for t in ("ride", "audit_event", "outbox")]
        self.assertEqual([a - b for a, b in zip(after, before)], [1, 1, 1])
        with self.db.transaction() as c:
            row = c.execute("""SELECT r.rider_id::text, r.status, r.version, r.seats,
                                      r.window_start = q.window_start AND r.window_end = q.window_end
                               FROM ride r JOIN business_proposal q ON q.ride_id = r.id WHERE r.id=%s""",
                            (ride,)).fetchone()
            events = c.execute("""SELECT e.ride_version, e.actor_id::text, e.kind, count(o.event_id)
                                  FROM audit_event e LEFT JOIN outbox o ON o.event_id = e.id
                                  WHERE e.ride_id=%s GROUP BY e.id""", (ride,)).fetchall()
        self.assertEqual(row, (self.rider, "REQUESTED", 1, 2, True))
        self.assertEqual(events, [(1, self.rider, "REQUESTED", 1)])
        # Preferred driver: the ride is the owner's alone.
        self.guarded("PREFERRED_DRIVER", lambda: self.invite(ride, self.driver2))
        # An expired offer can't be held; a live one can.
        self.invite(ride, self.driver)
        offer = self.db.offer(self.driver, uid(), ride, 1, 6800)["offer_id"]
        self.tamper("UPDATE offer SET expires_at=clock_timestamp()-interval '1 second' WHERE id=%s", (offer,))
        self.code("OFFER_EXPIRED", lambda: self.db.reserve(self.rider, uid(), ride, 1, offer))
        self.tamper("UPDATE offer SET expires_at=clock_timestamp()+interval '10 minutes' WHERE id=%s", (offer,))
        self.assertEqual(self.db.reserve(self.rider, uid(), ride, 1, offer)["status"], "RESERVED_TEST")
        # A second hold overlapping the owner's booked ride is refused by the buffer rule.
        market = self.db.request(self.other, uid(), self.start + timedelta(minutes=30),
                                 self.start + timedelta(minutes=90), 2)["ride_id"]
        self.invite(market, self.driver)
        market_offer = self.db.offer(self.driver, uid(), market, 1, 5000)["offer_id"]
        self.code("BUFFER", lambda: self.db.reserve(self.other, uid(), market, 1, market_offer))
        self.assertEqual(self.count("SELECT count(*) FROM reservation WHERE ride_id=%s", (market,)), 0)
        # Business rules: a proposal that would break the owner's buffer isn't even made.
        self.code("BUFFER", lambda: self.propose(offset=timedelta(minutes=70)))
        # Compliance: while a driver-wide hold is active nothing is proposed or booked; lifting it allows it.
        q = self.propose(offset=timedelta(hours=6))
        staff = PostgresStaffAccess(self.connect, self.schema)
        staff.provision_test_member("membership_one", "synthetic-testing-passphrase", "MEMBERSHIP")
        st = staff.login("membership_one", "synthetic-testing-passphrase")["token"]
        support = PostgresSupportCompliance(self.connect, self.schema)
        hold = support.place_hold(st, uid(), self.driver, "INSURANCE_LAPSE")
        rides = self.count("SELECT count(*) FROM ride")
        self.code("DRIVER_INELIGIBLE", lambda: self.biz.answer(self.t_rider, uid(), q["proposal_id"], 1, True))
        self.code("DRIVER_INELIGIBLE", lambda: self.propose(offset=timedelta(hours=9)))
        self.assertEqual(self.count("SELECT count(*) FROM ride"), rides)
        self.assertEqual(self.count("SELECT status FROM business_proposal WHERE id=%s", (q["proposal_id"],)), "PROPOSED")
        support.lift_hold(st, uid(), hold["hold_id"], "Insurance renewed (synthetic)")
        self.assertEqual(self.biz.answer(self.t_rider, uid(), q["proposal_id"], 1, True)["status"], "CONFIRMED")

    def test_proposal_confirms_once_and_races_make_one_ride(self):
        self.open_business()
        self.customer()
        p = self.propose()
        self.assertEqual((p["status"], p["rider_id"]), ("PROPOSED", self.rider))
        self.code("NOT_FOUND", lambda: self.biz.answer(self.t_other, uid(), p["proposal_id"], 1, True))
        self.code("FORBIDDEN", lambda: self.biz.answer(self.t_driver, uid(), p["proposal_id"], 1, True))
        self.code("STALE_VERSION", lambda: self.biz.answer(self.t_rider, uid(), p["proposal_id"], 2, True))
        self.code("NOT_YOUR_CUSTOMER", lambda: self.propose(rider=self.other))
        self.code("INVALID_WINDOW", lambda: self.propose(offset=-timedelta(hours=1, minutes=45)))
        rides = self.count("SELECT count(*) FROM ride")
        results = self.parallel(lambda: self.biz.answer(self.t_rider, uid(), p["proposal_id"], 1, True),
                                lambda: self.biz.answer(self.t_rider, uid(), p["proposal_id"], 1, True))
        confirmed = [r for r in results if isinstance(r, dict)]
        self.assertEqual(len(confirmed), 1)
        self.assertIn(next(r for r in results if not isinstance(r, dict)), ("STALE_VERSION", "NOT_OPEN"))
        ride = confirmed[0]["ride_id"]
        self.assertEqual(self.count("SELECT count(*) FROM ride"), rides + 1)
        self.assertEqual(self.count("SELECT policy FROM ride_driver_preference WHERE ride_id=%s", (ride,)), "ONLY")
        self.assertEqual(self.count("SELECT count(*) FROM audit_event WHERE ride_id=%s AND kind='REQUESTED'", (ride,)), 1)
        self.guarded("PREFERRED_DRIVER", lambda: self.invite(ride, self.driver2))
        # Owner withdrawing races the rider confirming: exactly one wins, and no ride unless confirmed.
        q = self.propose(offset=timedelta(hours=4))
        rides = self.count("SELECT count(*) FROM ride")
        a, b = self.parallel(lambda: self.biz.withdraw(self.t_driver, uid(), q["proposal_id"], 1),
                             lambda: self.biz.answer(self.t_rider, uid(), q["proposal_id"], 1, True))
        self.assertEqual(sum(isinstance(x, dict) for x in (a, b)), 1)
        self.assertEqual(self.count("SELECT count(*) FROM ride"), rides + (1 if isinstance(b, dict) else 0))
        d = self.propose(offset=timedelta(hours=8))
        self.assertEqual(self.biz.answer(self.t_rider, uid(), d["proposal_id"], 1, False)["status"], "DECLINED")
        self.code("NOT_OPEN", lambda: self.biz.withdraw(self.t_driver, uid(), d["proposal_id"], 2))
        # A proposal past its wait expires instead of booking.
        e = self.propose(offset=timedelta(hours=10))
        self.tamper("UPDATE business_proposal SET expires_at=clock_timestamp()-interval '1 second' WHERE id=%s",
                    (e["proposal_id"],))
        self.assertEqual(self.biz.answer(self.t_rider, uid(), e["proposal_id"], 1, True)["status"], "EXPIRED")
        self.assertIsNone(self.count("SELECT ride_id FROM business_proposal WHERE id=%s", (e["proposal_id"],)))

    def test_hours_buffer_and_daily_limit_hold_under_concurrency(self):
        self.open_business(buffer_minutes=30, max_rides_per_day=13)
        self.customer()
        # Two proposals 20 minutes apart, confirmed at once: the buffer lets exactly one through.
        a, b = self.propose(minutes=30), self.propose(offset=timedelta(minutes=50), minutes=30)
        results = self.parallel(lambda: self.biz.answer(self.t_rider, uid(), a["proposal_id"], 1, True),
                                lambda: self.biz.answer(self.t_rider, uid(), b["proposal_id"], 1, True))
        self.assertEqual(sorted((r["status"], r["unavailable_reason"]) for r in results),
                         [("CONFIRMED", None), ("UNAVAILABLE", "BUFFER")])
        # A marketplace hold that would break the buffer is refused at the database.
        market = self.db.request(self.other, uid(), self.start + timedelta(minutes=40),
                                 self.start + timedelta(minutes=70), 2)["ride_id"]
        self.invite(market, self.driver)
        offer = self.db.offer(self.driver, uid(), market, 1, 5000)["offer_id"]
        # The command reports the canonical domain code (#207/#208)...
        self.code("BUFFER", lambda: self.db.reserve(self.other, uid(), market, 1, offer))
        # ...and the guard itself still refuses the row in SQL, with RGB01 and the reason.
        def raw_hold():
            with self.db.transaction() as c:
                c.execute("""INSERT INTO reservation(id,ride_id,offer_id,driver_id,ride_version,fare_cents,
                               window_start,window_end,status)
                             SELECT %s,o.ride_id,o.id,o.driver_id,o.ride_version,o.fare_cents,
                                    r.window_start,r.window_end,'HELD_TEST'
                             FROM offer o JOIN ride r ON r.id=o.ride_id WHERE o.id=%s""", (uid(), offer))
        self.guarded("BUFFER", raw_hold)
        self.assertEqual(self.count("SELECT count(*) FROM reservation WHERE ride_id=%s", (market,)), 0)
        # Daily limit.
        self.biz.configure(self.t_driver, uid(), 1, {**OPEN_ALL_DAY, "buffer_minutes": 0, "max_rides_per_day": 1})
        # A second ride on the same Houston calendar day as the confirmed one (the race above
        # confirms either proposal), not overlapping it: an hour after it, or 75 minutes before
        # it when an hour after would cross Houston midnight. The two never both cross, and
        # AT TIME ZONE handles daylight saving. Both stay past the 30-minute proposal lead.
        with self.db.transaction() as c:
            booked, later = c.execute("""SELECT window_start, ((window_start + interval '1 hour')
                                            AT TIME ZONE 'America/Chicago')::date
                                          = (window_start AT TIME ZONE 'America/Chicago')::date
                                          FROM business_proposal WHERE status='CONFIRMED'""").fetchone()
        same_day = booked + (timedelta(hours=1) if later else -timedelta(minutes=75)) - self.start
        self.code("DAILY_LIMIT", lambda: self.propose(offset=same_day, minutes=30))
        # Working hours (Houston time): every day but the pickup's.
        with self.db.transaction() as c:
            weekday = c.execute("SELECT extract(isodow FROM (%s::timestamptz + interval '1 day') AT TIME ZONE "
                                "'America/Chicago')::int - 1", (self.start,)).fetchone()[0]
        self.biz.configure(self.t_driver, uid(), 2, {**OPEN_ALL_DAY, "workdays": [d for d in range(7) if d != weekday]})
        self.code("OUTSIDE_WORKING_HOURS", lambda: self.propose(offset=timedelta(days=1)))

    def test_leaving_removal_and_disabled_accounts(self):
        self.open_business()
        self.customer()
        p = self.propose()
        self.biz.leave(self.t_rider, uid(), self.driver)
        self.assertEqual(self.biz.proposals(self.t_driver, "driver")[0]["status"], "WITHDRAWN")
        self.code("NOT_OPEN", lambda: self.biz.answer(self.t_rider, uid(), p["proposal_id"], 2, True))
        ride = self.db.request(self.rider, uid(), self.start, self.end, 2)["ride_id"]
        self.code("NOT_YOUR_DRIVER", lambda: self.biz.prefer(self.t_rider, uid(), ride, 1, self.driver, "ONLY"))
        self.assertEqual(self.customer()["status"], "ACTIVE")    # rejoin with a new code
        self.customer(self.t_other)
        version = self.biz.customers(self.t_driver)["customers"][-1 if self.other > self.rider else 0]["version"]
        self.code("STALE_VERSION", lambda: self.biz.remove_customer(self.t_driver, uid(), self.other, version + 1))
        self.biz.remove_customer(self.t_driver, uid(), self.other, version)
        self.code("NO_SUCH_CODE", lambda: self.customer(self.t_other))
        self.code("NOT_YOUR_CUSTOMER", lambda: self.propose(rider=self.other))
        with self.db.transaction() as c:
            c.execute("UPDATE pilot_principal SET disabled=true WHERE rider_id=%s", (self.rider,))
        self.code("UNAUTHENTICATED", lambda: self.biz.my_drivers(self.t_rider))

    def test_read_models_show_riders_only_as_references(self):
        self.open_business()
        self.customer()
        self.customer(self.t_other)
        page = self.biz.customers(self.t_driver, limit=1)
        self.assertEqual(len(page["customers"]), 1)
        rest = self.biz.customers(self.t_driver, limit=1, after=page["next_after"])
        self.assertIsNone(rest["next_after"])
        self.assertEqual({page["customers"][0]["rider_id"], rest["customers"][0]["rider_id"]}, {self.rider, self.other})
        c = next(x for x in page["customers"] + rest["customers"] if x["rider_id"] == self.rider)
        noted = self.biz.set_note(self.t_driver, uid(), self.rider, c["version"], "Prefers the back seat")
        self.assertEqual(noted["version"], c["version"] + 1)
        self.code("INVALID_NOTE", lambda: self.biz.set_note(self.t_driver, uid(), self.rider, noted["version"], "x" * 201))
        p = self.propose()
        ride = self.biz.answer(self.t_rider, uid(), p["proposal_id"], 1, True)["ride_id"]
        upcoming = self.biz.upcoming(self.t_driver)
        self.assertEqual([u["ride_id"] for u in upcoming], [ride])
        self.assertTrue(upcoming[0]["booking_ref"].startswith("RB-"))
        self.assertNotIn(self.rider, str(upcoming))
        self.assertEqual(self.biz.my_drivers(self.t_rider)[0]["business_name"], "Synthetic Airport Rides")
        self.assertNotIn("rider_id", self.biz.proposals(self.t_rider, "passenger")[0])
        self.assertEqual(self.biz.proposals(self.t_driver, "driver")[0]["rider_id"], self.rider)
        self.code("FORBIDDEN", lambda: self.biz.upcoming(self.t_rider))
        self.code("FORBIDDEN", lambda: self.biz.customers(self.t_rider))
        self.assertEqual(self.biz.customers(self.t_driver2)["customers"], [])

    def test_business_events_are_append_only(self):
        import psycopg
        self.open_business()
        for sql in ("UPDATE business_event SET kind='X_Y_Z'", "DELETE FROM business_event"):
            with self.assertRaises(psycopg.errors.CheckViolation):
                with self.db.transaction() as c:
                    c.execute(sql)


def load_tests(loader, tests, pattern):
    # Only this file's tests: the base class's own are run by their own file.
    names = [n for n in vars(DriverBusinessTests) if n.startswith("test_")]
    return unittest.TestSuite(DriverBusinessTests(n) for n in names)
