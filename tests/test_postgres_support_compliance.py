# SPDX-License-Identifier: AGPL-3.0-only
"""#191: real PostgreSQL tests for support cases and compliance holds.
Mandatory when RIDEGURU_REQUIRE_PG_TESTS=1, like test_postgres_reservations."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
import os
import threading
import unittest
from uuid import uuid4

from backend.case_queue import CLOSURE, TEMPLATES
from backend.postgres_pilot_accounts import PostgresPilotAccounts
from backend.postgres_pilot_lifecycle import PostgresPilotLifecycle
from backend.postgres_reservations import PostgresReservations, ReservationError
from backend.postgres_staff_access import PostgresStaffAccess
from backend.postgres_support_compliance import PostgresSupportCompliance, needed, case_ref

DSN = os.environ.get("RIDEGURU_TEST_PG_DSN")
REQUIRED = os.environ.get("RIDEGURU_REQUIRE_PG_TESTS") == "1"
PW = "synthetic-testing-passphrase"


def uid():
    return str(uuid4())


class SupportBoundaryTests(unittest.TestCase):
    def test_who_can_work_a_case(self):
        self.assertEqual(needed("PAYMENT", None), "support.decide")
        self.assertEqual(needed("SAFETY", None), "cases.decide")
        self.assertEqual(needed("PAYMENT", "SAFETY"), "cases.decide")
        self.assertEqual(needed("PAYMENT", "FINANCE"), "finance.decide")
        self.assertTrue(case_ref(uid()).startswith("CS-"))


@unittest.skipUnless(DSN or REQUIRED, "Isolated PostgreSQL DSN not configured")
class SupportComplianceTests(unittest.TestCase):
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
        self.cases = PostgresSupportCompliance(self.connect, self.schema)
        self.cases.migrate()
        staff = PostgresStaffAccess(self.connect, self.schema)
        self.ids, self.t = {}, {}
        for name, role in (("lead_one", "LEAD"), ("support_one", "SUPPORT"), ("support_two", "SUPPORT"),
                           ("safety_one", "SAFETY"), ("member_one", "MEMBERSHIP"), ("treasurer_one", "TREASURER")):
            self.ids[name] = staff.provision_test_member(name, PW, role)
            self.t[name] = staff.login(name, PW)["token"]
        self.rider, self.other, self.driver = uid(), uid(), uid()
        self.start = datetime.now(timezone.utc) + timedelta(hours=2)
        self.end = self.start + timedelta(hours=1)
        self.vehicle, self.vehicle2 = uid(), uid()
        with self.db.transaction() as c:
            c.executemany("INSERT INTO rider(id) VALUES (%s)", [(self.rider,), (self.other,)])
            c.execute("""INSERT INTO driver(id,eligible,verified_until,available_from,available_until,seat_capacity)
                VALUES (%s,true,%s,%s,%s,4)""", (self.driver, self.end + timedelta(days=9), self.start - timedelta(hours=3),
                                                  self.end + timedelta(days=2)))
            c.executemany("""INSERT INTO synthetic_vehicle(id,driver_id,seat_capacity,ready,verified_until)
                VALUES (%s,%s,4,true,%s)""", [(v, self.driver, self.end + timedelta(days=9)) for v in (self.vehicle, self.vehicle2)])
        self.pilots = PostgresPilotAccounts(self.connect, self.schema)
        for name, role, actor in (("rider_one", "passenger", self.rider), ("rider_two", "passenger", self.other),
                                  ("driver_one", "driver", self.driver)):
            self.pilots.provision_test_account(name, PW, role, actor)
            self.t[name] = self.pilots.login(name, PW)["token"]
        self.life = PostgresPilotLifecycle(self.connect, self.schema)

    def drop_schema(self):
        with self.db.transaction(setup=True) as c:
            c.execute(f'DROP SCHEMA IF EXISTS "{self.schema}" CASCADE')

    def code(self, expected, fn):
        with self.assertRaises(ReservationError) as e:
            fn()
        self.assertEqual(e.exception.code, expected)

    def held(self, fn):
        """Refused for a hold: RG001 (Codex's candidate-local dispatch code, #199) from SQL, which
        Codex's commands report as DISPATCH_STALE."""
        try:
            fn()
        except ReservationError as e:
            self.assertEqual(e.code, "DISPATCH_STALE")
        except self.psycopg.Error as e:
            self.assertEqual((e.sqlstate, e.diag.message_primary), ("RG001", "COMPLIANCE_HOLD"))
        else:
            self.fail("not refused for the hold")

    def ride(self, rider=None, shift=0):
        r = self.db.request(rider or self.rider, uid(), self.start + timedelta(hours=shift),
                            self.end + timedelta(hours=shift), 2)["ride_id"]
        with self.db.transaction() as c:
            c.execute("""INSERT INTO invitation(ride_id,ride_version,driver_id,expires_at)
                VALUES (%s,1,%s,clock_timestamp()+interval '10 minutes')""", (r, self.driver))
        return r, self.db.offer(self.driver, uid(), r, 1, 7500)["offer_id"]

    def open(self, category="PAYMENT", ride=None, who="rider_one", details=None):
        return self.cases.open_case(self.t[who], uid(), category, ride, details)

    def version(self, case_id):
        with self.db.transaction() as c:
            return c.execute("SELECT version FROM support_case WHERE id=%s", (case_id,)).fetchone()[0]

    def act(self, who, case_id, action, **args):
        return self.cases.act(self.t[who], uid(), case_id, self.version(case_id), action, **args)

    # ---------- opening ----------
    def test_reporters_open_cases_about_their_own_rides(self):
        ride, offer = self.ride()
        self.pilots.reserve(self.t["rider_one"], uid(), ride, 1, offer)
        key = uid()
        first = self.cases.open_case(self.t["rider_one"], key, "LOST_ITEM", ride,
                                     "Left a bag; reach me at someone@example.test or 555 010 0199")
        self.assertEqual(self.cases.open_case(self.t["rider_one"], key, "LOST_ITEM", ride,
                                              "Left a bag; reach me at someone@example.test or 555 010 0199"), first)
        mine = self.cases.my_cases(self.t["rider_one"])
        self.assertEqual(len(mine), 1)
        self.assertNotIn("example.test", json.dumps(mine))
        self.assertNotIn("0199", json.dumps(mine))
        self.assertEqual((mine[0]["status"], mine[0]["ride_ref"]), ("Received", "RB-" + ride.replace("-", "")[:8].upper()))
        self.code("NOT_FOUND", lambda: self.open("LOST_ITEM", ride, who="rider_two"))
        self.code("RIDE_REQUIRED", lambda: self.open("MISMATCH"))
        self.code("INVALID_CATEGORY", lambda: self.open("REFUND_ME"))
        self.assertEqual(self.open("SAFETY", ride, who="driver_one")["status"], "Received")
        self.code("FORBIDDEN", lambda: self.cases.open_case(self.t["support_one"], uid(), "SERVICE"))
        q = {i["category"]: i for i in self.cases.queue(self.t["support_one"])["items"]}
        self.assertEqual((q["SAFETY"]["priority"], q["LOST_ITEM"]["priority"]), ("P1", "P2"))
        detail = self.cases.detail(self.t["support_one"], first["case_id"])
        due = datetime.fromisoformat(detail["due_at"]) - datetime.fromisoformat(detail["events"][0]["at"])
        self.assertAlmostEqual(due.total_seconds(), 24 * 3600, delta=5)

    # ---------- the work ----------
    def test_support_lifecycle_and_what_the_reporter_sees(self):
        cid = self.open("PAYMENT")["case_id"]
        self.code("NOT_OWNER", lambda: self.act("support_one", cid, "message", template="NEED_DETAILS"))
        self.act("support_one", cid, "claim")
        self.code("ALREADY_OWNED", lambda: self.act("support_two", cid, "claim"))
        self.code("NOT_OWNER", lambda: self.act("support_two", cid, "resolve", closure="NO_ACTION_REQUIRED"))
        self.act("support_two", cid, "note", text="Called them on 555 010 0199, see a@b.test")
        self.act("support_one", cid, "message", template="NEED_DETAILS")
        mine = self.cases.my_cases(self.t["rider_one"])[0]
        self.assertEqual((mine["status"], mine["actions"]), ("Waiting for your reply", ["REPLY", "WITHDRAW"]))
        self.assertIn(TEMPLATES["NEED_DETAILS"], [m["text"] for m in mine["messages"]])
        text = json.dumps(self.cases.my_cases(self.t["rider_one"]))
        for hidden in ("Called them", self.ids["support_one"], self.ids["support_two"], "NOTE", "CLAIMED"):
            self.assertNotIn(hidden, text)
        note = [e for e in self.cases.detail(self.t["lead_one"], cid)["events"] if e["kind"] == "NOTE"][0]
        self.assertNotIn("0199", note["text"])
        self.assertNotIn("a@b.test", note["text"])
        self.code("STALE_VERSION", lambda: self.cases.reply(self.t["rider_one"], uid(), cid, 1, "STILL_NEED_HELP"))
        self.code("NOT_FOUND", lambda: self.cases.reply(self.t["rider_two"], uid(), cid, self.version(cid),
                                                        "STILL_NEED_HELP"))
        self.cases.reply(self.t["rider_one"], uid(), cid, self.version(cid), "STILL_NEED_HELP")
        self.assertEqual(self.cases.detail(self.t["support_one"], cid)["state"], "ASSIGNED")
        self.act("support_one", cid, "resolve", closure="INFORMATION_PROVIDED")
        mine = self.cases.my_cases(self.t["rider_one"])[0]
        self.assertEqual((mine["status"], mine["closure"], mine["actions"]),
                         ("Closed", CLOSURE["INFORMATION_PROVIDED"], ["REOPEN"]))
        self.code("NOT_OPEN", lambda: self.act("support_one", cid, "note", text="after closing"))
        self.cases.reopen(self.t["rider_one"], uid(), cid, self.version(cid))
        self.assertEqual(self.cases.detail(self.t["support_one"], cid)["state"], "ASSIGNED", "owner kept on reopen")
        self.act("support_one", cid, "resolve", closure="NO_ACTION_REQUIRED")
        self.code("NOT_ALLOWED", lambda: self.cases.reopen(self.t["rider_one"], uid(), cid, self.version(cid)))
        kinds = [e["kind"] for e in self.cases.detail(self.t["lead_one"], cid)["events"]]
        self.assertEqual(kinds, ["OPENED", "CLAIMED", "NOTE", "MESSAGE", "REPLY", "RESOLVED", "REOPENED", "RESOLVED"])
        other = self.open("SERVICE")["case_id"]
        self.cases.withdraw(self.t["rider_one"], uid(), other, self.version(other))
        self.cases.reopen(self.t["rider_one"], uid(), other, self.version(other))
        self.cases.withdraw(self.t["rider_one"], uid(), other, self.version(other))
        self.code("NOT_ALLOWED", lambda: self.cases.reopen(self.t["rider_one"], uid(), other, self.version(other)))
        sos = self.open("SAFETY")["case_id"]
        self.code("NOT_ALLOWED", lambda: self.cases.withdraw(self.t["rider_one"], uid(), sos, self.version(sos)))
        for sql in ("UPDATE case_event SET body='x'", "DELETE FROM case_event"):
            with self.assertRaises(self.psycopg.errors.CheckViolation):
                with self.db.transaction() as c:
                    c.execute(sql)

    def test_who_sees_and_works_which_case(self):
        safety = self.open("SAFETY")["case_id"]
        pay = self.open("PAYMENT")["case_id"]
        self.code("FORBIDDEN", lambda: self.act("support_one", safety, "claim"))
        flags = {i["case_id"]: i["may_work"] for i in self.cases.queue(self.t["support_one"])["items"]}
        self.assertEqual(flags, {safety: False, pay: True})
        self.act("safety_one", safety, "claim")
        self.code("FORBIDDEN", lambda: self.cases.queue(self.t["member_one"]))
        self.assertEqual(self.cases.queue(self.t["treasurer_one"])["items"], [], "finance sees only its escalations")
        self.code("NOT_FOUND", lambda: self.cases.detail(self.t["treasurer_one"], pay))
        self.act("support_one", pay, "claim")
        self.act("support_one", pay, "escalate", to="FINANCE", reason="FARE_DISPUTE")
        self.assertEqual([i["case_id"] for i in self.cases.queue(self.t["treasurer_one"])["items"]], [pay])
        self.code("FORBIDDEN", lambda: self.act("support_one", pay, "claim"))
        self.act("treasurer_one", pay, "claim")
        self.act("treasurer_one", pay, "resolve", closure="REFERRED_TO_FINANCE")
        self.code("NOT_ALLOWED", lambda: self.act("safety_one", safety, "escalate", to="FINANCE", reason="FARE_DISPUTE"))
        self.code("INVALID_ACTION", lambda: self.cases.act(self.t["safety_one"], uid(), safety, 1, "claim", to="x"))
        self.code("INVALID_FILTER", lambda: self.cases.queue(self.t["support_one"], {"phone": "x"}))
        self.code("INVALID_FILTER", lambda: self.cases.queue(self.t["support_one"], {"state": "DONE"}))
        self.assertEqual(self.cases.queue(self.t["support_one"], {"state": "RESOLVED"})["total"], 1)
        self.assertEqual(self.cases.queue(self.t["safety_one"], {"owner": "me"})["total"], 1)

    def test_escalation_to_safety_handoff_and_priority(self):
        cid = self.open("BOOKING")["case_id"]
        self.act("support_one", cid, "claim")
        self.act("support_one", cid, "priority", priority="P2", reason="TIME_SENSITIVE")
        self.code("INVALID_REASON", lambda: self.act("support_one", cid, "handoff", to=self.ids["member_one"],
                                                     reason="BORED"))
        self.code("CANNOT_TAKE_CASE", lambda: self.act("support_one", cid, "handoff", to=self.ids["member_one"],
                                                       reason="WORKLOAD"))
        self.act("support_one", cid, "handoff", to=self.ids["support_two"], reason="SHIFT_END")
        self.act("support_two", cid, "escalate", to="SAFETY", reason="UNSAFE_DRIVING")
        d = self.cases.detail(self.t["safety_one"], cid)
        self.assertEqual((d["state"], d["priority"], d["owner_id"], d["escalated_to"]), ("ESCALATED", "P1", None, "SAFETY"))
        created = datetime.fromisoformat(d["events"][0]["at"])
        self.assertAlmostEqual((datetime.fromisoformat(d["due_at"]) - created).total_seconds(), 3600, delta=5)
        self.code("FORBIDDEN", lambda: self.act("support_two", cid, "claim"))
        self.act("safety_one", cid, "claim")
        self.code("ALREADY_ESCALATED", lambda: self.act("safety_one", cid, "escalate", to="FINANCE",
                                                        reason="FARE_DISPUTE"))
        self.assertIn(TEMPLATES["WITH_TEAM"], [m["text"] for m in self.cases.my_cases(self.t["rider_one"])[0]["messages"]])
        with self.db.transaction() as c:
            owners = c.execute("""SELECT owner_id::text, ended_at IS NULL FROM case_owner_history WHERE case_id=%s
                                  ORDER BY assigned_at""", (cid,)).fetchall()
        self.assertEqual(owners, [(self.ids["support_one"], False), (self.ids["support_two"], False),
                                  (self.ids["safety_one"], True)])

    def test_two_staff_claim_at_once(self):
        cid = self.open("PAYMENT")["case_id"]
        start = self.version(cid)
        gate = threading.Barrier(2)

        def claim(who):
            gate.wait(timeout=5)
            try:
                return self.cases.act(self.t[who], uid(), cid, start, "claim")["version"]
            except ReservationError as e:
                return e.code
        with ThreadPoolExecutor(2) as pool:
            results = sorted(str(f.result(timeout=30)) for f in (pool.submit(claim, "support_one"),
                                                                 pool.submit(claim, "support_two")))
        self.assertEqual(results, [str(start + 1), "STALE_VERSION"])

    # ---------- compliance holds ----------
    def test_driver_hold_blocks_new_work_until_lifted(self):
        ride, offer = self.ride()
        self.code("FORBIDDEN", lambda: self.cases.place_hold(self.t["support_one"], uid(), self.driver, "DOCUMENT_EXPIRED"))
        self.code("FORBIDDEN", lambda: self.cases.place_hold(self.t["safety_one"], uid(), self.driver, "DOCUMENT_EXPIRED"))
        hold = self.cases.place_hold(self.t["member_one"], uid(), self.driver, "DOCUMENT_EXPIRED", "licence photo expired")
        self.code("ALREADY_HELD", lambda: self.cases.place_hold(self.t["member_one"], uid(), self.driver,
                                                                "DOCUMENT_EXPIRED"))
        self.held(lambda: self.pilots.reserve(self.t["rider_one"], uid(), ride, 1, offer))
        other = self.db.request(self.other, uid(), self.start, self.end, 2)["ride_id"]
        def invite():
            with self.db.transaction() as c:
                c.execute("INSERT INTO invitation VALUES (%s,1,%s,clock_timestamp()+interval '5 minutes')",
                          (other, self.driver))
        self.held(invite)
        self.assertEqual([h["status"] for h in self.cases.holds(self.t["member_one"])],
                         ["ACTIVE"])
        self.code("FORBIDDEN", lambda: self.cases.lift_hold(self.t["support_one"], uid(), hold["hold_id"], "cleared"))
        self.cases.lift_hold(self.t["member_one"], uid(), hold["hold_id"], "new licence checked")
        self.code("NOT_OPEN", lambda: self.cases.lift_hold(self.t["member_one"], uid(), hold["hold_id"], "again"))
        self.assertEqual(self.pilots.reserve(self.t["rider_one"], uid(), ride, 1, offer)["status"], "RESERVED_TEST")
        with self.db.transaction() as c:
            actions = [r[0] for r in c.execute("SELECT action FROM staff_audit WHERE target_id=%s ORDER BY occurred_at",
                                               (self.driver,)).fetchall()]
        self.assertEqual(actions, ["staff.hold", "staff.hold_lift"])
        for sql in ("UPDATE compliance_hold SET note='x'", "DELETE FROM compliance_hold_lift"):
            with self.assertRaises(self.psycopg.errors.CheckViolation):
                with self.db.transaction() as c:
                    c.execute(sql)

    def test_vehicle_hold_and_safety_review(self):
        ride, offer = self.ride()
        self.pilots.reserve(self.t["rider_one"], uid(), ride, 1, offer)
        case = self.open("SAFETY", ride)["case_id"]
        self.cases.place_hold(self.t["member_one"], uid(), self.driver, "VEHICLE_INSPECTION", vehicle=self.vehicle)
        self.held(lambda: self.life.assign(self.t["driver_one"], uid(), ride, 2, self.vehicle))
        self.assertEqual(self.life.assign(self.t["driver_one"], uid(), ride, 2, self.vehicle2)["status"], "ASSIGNED_TEST")
        review = self.cases.place_hold(self.t["safety_one"], uid(), self.driver, "SAFETY_REVIEW", case_id=case)
        self.assertEqual([h["hold_id"] for h in self.cases.detail(self.t["safety_one"], case)["holds"]], [review["hold_id"]])
        self.code("NOT_FOUND", lambda: self.cases.place_hold(self.t["member_one"], uid(), self.driver, "VEHICLE_INSPECTION",
                                                             vehicle=uid()))
        self.code("NOT_FOUND", lambda: self.cases.place_hold(self.t["member_one"], uid(), uid(), "IDENTITY_CHECK"))

    def test_hold_wins_against_a_concurrent_assignment(self):
        for n in range(3):
            ride, offer = self.ride(shift=2 * n)
            self.pilots.reserve(self.t["rider_one"], uid(), ride, 1, offer)
            gate = threading.Barrier(2)

            def assign():
                gate.wait(timeout=5)
                try:
                    return self.life.assign(self.t["driver_one"], uid(), ride, 2, self.vehicle)["status"]
                except ReservationError as e:
                    return e.code

            def hold():
                gate.wait(timeout=5)
                return self.cases.place_hold(self.t["member_one"], uid(), self.driver, "IDENTITY_CHECK")["hold_id"]
            with ThreadPoolExecutor(2) as pool:
                a, h = pool.submit(assign), pool.submit(hold)
                a, h = a.result(timeout=30), h.result(timeout=30)
            with self.db.transaction() as c:
                placed = c.execute("SELECT placed_at FROM compliance_hold WHERE id=%s", (h,)).fetchone()[0]
                row = c.execute("SELECT assigned_at FROM synthetic_assignment_snapshot WHERE ride_id=%s", (ride,)).fetchone()
            if row is None:
                self.assertEqual(a, "DISPATCH_STALE")
            else:
                self.assertEqual(a, "ASSIGNED_TEST")
                self.assertLess(row[0], placed, "an assignment can only exist if it committed before the hold")
            self.cases.lift_hold(self.t["member_one"], uid(), h, "race round finished")
            if row is not None:
                self.life.cancel_assignment(self.t["rider_one"], uid(), ride, 3)


if __name__ == "__main__":
    unittest.main()
