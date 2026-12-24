# SPDX-License-Identifier: AGPL-3.0-only
"""#190: real PostgreSQL tests for staff sign-in, roles and the membership lifecycle.
Mandatory when RIDEGURU_REQUIRE_PG_TESTS=1, like test_postgres_reservations."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import shutil
import tempfile
import threading
import unittest
from uuid import uuid4

from backend.postgres_pilot_accounts import PostgresPilotAccounts
from backend.postgres_pilot_lifecycle import PostgresPilotLifecycle
from backend.postgres_reservations import MIGRATIONS, PostgresReservations, ReservationError
from backend.postgres_staff_access import MANAGERS, PostgresStaffAccess, capabilities
from backend.staff_console import STAFF_ROLES

DSN = os.environ.get("RIDEGURU_TEST_PG_DSN")
REQUIRED = os.environ.get("RIDEGURU_REQUIRE_PG_TESTS") == "1"
PW = "synthetic-testing-passphrase"


def uid():
    return str(uuid4())


class StaffAccessBoundaryTests(unittest.TestCase):
    def test_capabilities_come_from_the_137_roles(self):
        for role, (_, _, caps) in STAFF_ROLES.items():
            self.assertEqual(capabilities(role), frozenset(caps))
        self.assertEqual(capabilities("NOBODY"), frozenset())
        self.assertEqual(set(MANAGERS), {"LEAD", "ADMIN"})


@unittest.skipUnless(DSN or REQUIRED, "Isolated PostgreSQL DSN not configured")
class StaffAccessTests(unittest.TestCase):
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
        self.staff = PostgresStaffAccess(self.connect, self.schema)
        self.staff.migrate()
        self.lead = self.staff.provision_test_member("lead_one", PW, "LEAD")
        self.admin = self.staff.provision_test_member("admin_one", PW, "ADMIN")
        self.support = self.staff.provision_test_member("support_one", PW, "SUPPORT")
        self.t_lead = self.staff.login("lead_one", PW)["token"]
        self.t_admin = self.staff.login("admin_one", PW)["token"]
        self.t_support = self.staff.login("support_one", PW)["token"]

    def drop_schema(self):
        with self.db.transaction(setup=True) as c:
            c.execute(f'DROP SCHEMA IF EXISTS "{self.schema}" CASCADE')

    def code(self, expected, fn):
        with self.assertRaises(ReservationError) as e:
            fn()
        self.assertEqual(e.exception.code, expected)

    def version(self, who):
        with self.db.transaction() as c:
            return c.execute("SELECT version FROM staff_member WHERE principal_id=%s", (who,)).fetchone()[0]

    def audits(self):
        with self.db.transaction() as c:
            return c.execute("SELECT count(*) FROM staff_audit").fetchone()[0]

    def newcomer(self, name="new_staff"):
        account = self.staff.provision_test_staff_account(name, PW)
        return account, self.staff.login(name, PW)["token"]

    # ---------- sign-in and capabilities ----------
    def test_session_capabilities_match_137(self):
        for token, role in ((self.t_lead, "LEAD"), (self.t_admin, "ADMIN"), (self.t_support, "SUPPORT")):
            s = self.staff.session(token)
            self.assertEqual((s["role"], s["status"]), (role, "ACTIVE"))
            self.assertEqual(frozenset(s["capabilities"]), capabilities(role))
            self.assertEqual(self.staff.capabilities(token), capabilities(role))
        _, token = self.newcomer()
        self.assertEqual(self.staff.session(token)["capabilities"], [])
        self.code("UNAUTHENTICATED", lambda: self.staff.session("bad-token"))
        self.staff.logout(self.t_support)
        self.code("UNAUTHENTICATED", lambda: self.staff.session(self.t_support))

    def test_staff_and_ride_principals_stay_apart(self):
        rider, driver = uid(), uid()
        with self.db.transaction() as c:
            c.execute("INSERT INTO rider(id) VALUES (%s)", (rider,))
            c.execute("""INSERT INTO driver(id,eligible,verified_until,available_from,available_until,seat_capacity)
                VALUES (%s,true,clock_timestamp()+interval '9 days',clock_timestamp(),clock_timestamp()+interval '9 days',4)""",
                      (driver,))
        pilots = PostgresPilotAccounts(self.connect, self.schema)
        pilots.provision_test_account("rider_one", PW, "passenger", rider)
        t_rider = pilots.login("rider_one", PW)["token"]
        self.code("FORBIDDEN", lambda: self.staff.session(t_rider))
        self.code("FORBIDDEN", lambda: self.staff.roster(t_rider))
        start = datetime.now(timezone.utc) + timedelta(hours=2)
        self.code("FORBIDDEN", lambda: pilots.request(self.t_lead, uid(), start, start + timedelta(hours=1), 1))
        self.code("NOT_FOUND", lambda: PostgresPilotLifecycle(self.connect, self.schema).assignment(self.t_lead, uid()))
        with self.assertRaises(self.psycopg.errors.CheckViolation):
            with self.db.transaction() as c:
                c.execute("""UPDATE pilot_principal SET rider_id=%s WHERE id=%s""", (rider, self.support))
        with self.assertRaises(self.psycopg.errors.ForeignKeyViolation):
            with self.db.transaction() as c:
                c.execute("INSERT INTO staff_member(principal_id,status) SELECT id,'ACTIVE' FROM pilot_principal "
                          "WHERE username='rider_one'")

    # ---------- invitations ----------
    def test_routine_invite_accept_once_and_idempotent(self):
        account, token = self.newcomer()
        key = uid()
        before = self.audits()
        first = self.staff.invite(self.t_admin, key, account, "SAFETY", "covers weekend safety reviews")
        self.assertEqual(first["status"], "PENDING_ACCEPT")
        self.assertEqual(self.staff.invite(self.t_admin, key, account, "SAFETY", "covers weekend safety reviews"), first)
        self.code("IDEMPOTENCY_MISMATCH", lambda: self.staff.invite(self.t_admin, key, account, "SUPPORT",
                                                                    "covers weekend safety reviews"))
        self.assertEqual(self.audits(), before + 1, "one audit row, not one per replay")
        self.code("ALREADY_ON_TEAM", lambda: self.staff.invite(self.t_lead, uid(), account, "SUPPORT", "second try"))
        self.assertEqual([i["request_id"] for i in self.staff.my_invitations(token)], [first["request_id"]])
        self.code("NOT_FOUND", lambda: self.staff.answer_invitation(self.t_support, uid(), first["request_id"], True))
        self.assertEqual(self.staff.answer_invitation(token, uid(), first["request_id"], True)["status"], "ACCEPTED")
        self.code("NOT_OPEN", lambda: self.staff.answer_invitation(token, uid(), first["request_id"], True))
        self.assertEqual(self.staff.capabilities(token), capabilities("SAFETY"))

    def test_invite_rules(self):
        account, _ = self.newcomer()
        self.code("FORBIDDEN", lambda: self.staff.invite(self.t_support, uid(), account, "SUPPORT", "support can't"))
        self.code("NOT_YOURSELF", lambda: self.staff.invite(self.t_admin, uid(), self.admin, "SUPPORT", "myself"))
        self.code("INVALID_ROLE", lambda: self.staff.invite(self.t_admin, uid(), account, "LEAD", "make a lead"))
        self.code("INVALID_REASON", lambda: self.staff.invite(self.t_admin, uid(), account, "SUPPORT", "x"))
        self.code("NOT_FOUND", lambda: self.staff.invite(self.t_admin, uid(), uid(), "SUPPORT", "nobody here"))

    def test_elevated_invite_needs_a_second_admin(self):
        account, token = self.newcomer()
        req = self.staff.invite(self.t_admin, uid(), account, "TREASURER", "new treasurer for the pilot")
        self.assertEqual(req["status"], "AWAITING_APPROVAL")
        self.code("NOT_OPEN", lambda: self.staff.answer_invitation(token, uid(), req["request_id"], True))
        self.code("SECOND_ADMIN_REQUIRED", lambda: self.staff.review(self.t_admin, uid(), req["request_id"], 1,
                                                                     "APPROVE", "approving my own request"))
        self.code("FORBIDDEN", lambda: self.staff.review(self.t_support, uid(), req["request_id"], 1, "APPROVE",
                                                         "support can't approve"))
        self.code("STALE_VERSION", lambda: self.staff.review(self.t_lead, uid(), req["request_id"], 9, "APPROVE",
                                                             "stale version"))
        done = self.staff.review(self.t_lead, uid(), req["request_id"], 1, "APPROVE", "checked with the board")
        self.assertEqual(done["status"], "PENDING_ACCEPT")
        self.staff.answer_invitation(token, uid(), req["request_id"], True)
        self.assertEqual(self.staff.session(token)["role"], "TREASURER")
        with self.db.transaction() as c:
            granted_by, approved_by = c.execute("""SELECT granted_by, approved_by FROM staff_role_grant
                WHERE principal_id=%s AND ended_at IS NULL""", (account,)).fetchone()
        self.assertEqual((str(granted_by), str(approved_by)), (self.admin, self.lead))

    def test_declined_rejected_and_expired_invites(self):
        a, ta = self.newcomer("staff_a")
        b, _ = self.newcomer("staff_b")
        c_, tc = self.newcomer("staff_c")
        ra = self.staff.invite(self.t_admin, uid(), a, "SUPPORT", "front desk cover")
        self.staff.answer_invitation(ta, uid(), ra["request_id"], False)
        self.assertEqual(self.staff.capabilities(ta), frozenset())
        rb = self.staff.invite(self.t_admin, uid(), b, "AUDITOR", "elected auditor")
        self.staff.review(self.t_lead, uid(), rb["request_id"], 1, "REJECT", "not elected yet")
        rc = self.staff.invite(self.t_admin, uid(), c_, "SUPPORT", "front desk cover")
        with self.db.transaction() as c:
            c.execute("UPDATE staff_request SET created_at=created_at-interval '4 days', "
                      "expires_at=clock_timestamp()-interval '1 second' WHERE id=%s", (rc["request_id"],))
        self.code("NOT_OPEN", lambda: self.staff.answer_invitation(tc, uid(), rc["request_id"], True))
        with self.db.transaction() as c:
            states = dict(c.execute("SELECT principal_id::text, status FROM staff_member WHERE principal_id = ANY(%s)",
                                    ([a, b, c_],)).fetchall())
        self.assertEqual(states, {a: "REMOVED", b: "REMOVED", c_: "REMOVED"})

    # ---------- roles ----------
    def test_role_changes(self):
        self.code("FORBIDDEN", lambda: self.staff.change_role(self.t_support, uid(), self.admin, 1, "SUPPORT", "nope"))
        self.code("NOT_YOURSELF", lambda: self.staff.change_role(self.t_admin, uid(), self.admin, 1, "SUPPORT", "changing my own role"))
        self.code("LEAD_IS_SERVER_SET", lambda: self.staff.change_role(self.t_admin, uid(), self.lead, 1, "SUPPORT",
                                                                       "demote the lead"))
        v = self.version(self.support)
        self.code("STALE_VERSION", lambda: self.staff.change_role(self.t_admin, uid(), self.support, v + 1, "SAFETY",
                                                                  "stale"))
        out = self.staff.change_role(self.t_admin, uid(), self.support, v, "SAFETY", "moving to safety desk")
        self.assertEqual((out["status"], out["role"]), ("APPLIED", "SAFETY"))
        self.assertEqual(self.staff.capabilities(self.t_support), capabilities("SAFETY"), "applies on the next call")
        req = self.staff.change_role(self.t_admin, uid(), self.support, v + 1, "AUDITOR", "elected as auditor")
        self.assertEqual(req["status"], "AWAITING_APPROVAL")
        self.assertEqual(self.staff.session(self.t_support)["role"], "SAFETY", "elevated role waits")
        self.code("CONFLICT", lambda: self.staff.change_role(self.t_lead, uid(), self.support, v + 1, "TREASURER",
                                                             "a second open request"))
        self.staff.review(self.t_lead, uid(), req["request_id"], 1, "APPROVE", "election confirmed")
        self.assertEqual(self.staff.session(self.t_support)["role"], "AUDITOR")
        with self.db.transaction() as c:
            history = c.execute("""SELECT role, ended_at IS NULL FROM staff_role_grant WHERE principal_id=%s
                                   ORDER BY granted_at""", (self.support,)).fetchall()
        self.assertEqual(history, [("SUPPORT", False), ("SAFETY", False), ("AUDITOR", True)])

    def test_expired_grant_has_no_capabilities(self):
        self.staff.provision_test_member("temp_one", PW, "SUPPORT",
                                         expires_at=datetime.now(timezone.utc) + timedelta(seconds=1))
        token = self.staff.login("temp_one", PW)["token"]
        self.assertEqual(self.staff.capabilities(token), capabilities("SUPPORT"))
        import time
        time.sleep(1.2)
        self.assertEqual(self.staff.capabilities(token), frozenset())
        self.code("FORBIDDEN", lambda: self.staff.roster(token))

    # ---------- status ----------
    def test_suspend_reinstate_remove(self):
        v = self.version(self.support)
        out = self.staff.set_status(self.t_admin, uid(), self.support, v, "SUSPENDED", "under review")
        self.assertEqual(out["status"], "SUSPENDED")
        self.code("UNAUTHENTICATED", lambda: self.staff.session(self.t_support))
        self.code("UNAUTHENTICATED", lambda: self.staff.login("support_one", PW))
        self.code("NOT_ALLOWED", lambda: self.staff.set_status(self.t_admin, uid(), self.support, v + 1, "SUSPENDED",
                                                               "again"))
        self.staff.set_status(self.t_admin, uid(), self.support, v + 1, "ACTIVE", "review cleared")
        token = self.staff.login("support_one", PW)["token"]
        self.assertEqual(self.staff.capabilities(token), capabilities("SUPPORT"))
        self.staff.set_status(self.t_admin, uid(), self.support, v + 2, "REMOVED", "left the co-op")
        self.code("UNAUTHENTICATED", lambda: self.staff.login("support_one", PW))
        self.code("NOT_ALLOWED", lambda: self.staff.set_status(self.t_admin, uid(), self.support, v + 3, "ACTIVE",
                                                               "rejoin"))
        self.code("LEAD_IS_SERVER_SET", lambda: self.staff.set_status(self.t_admin, uid(), self.lead, 1, "SUSPENDED",
                                                                      "suspend the lead"))
        self.code("NOT_YOURSELF", lambda: self.staff.set_status(self.t_admin, uid(), self.admin, 1, "SUSPENDED", "suspending myself"))

    def test_last_manager_survives_a_race(self):
        """Two admins (no lead) suspend each other at the same moment: one ACTIVE manager remains."""
        schema = "rg_test_" + uuid4().hex
        other = PostgresStaffAccess(self.connect, schema)
        def cleanup():
            with self.db.transaction(setup=True) as c:
                c.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        self.addCleanup(cleanup)
        other.migrate()
        a = other.provision_test_member("admin_a", PW, "ADMIN")
        b = other.provision_test_member("admin_b", PW, "ADMIN")
        ta, tb = other.login("admin_a", PW)["token"], other.login("admin_b", PW)["token"]
        gate = threading.Barrier(2)

        def run(token, target):
            gate.wait(timeout=5)
            try:
                return other.set_status(token, uid(), target, 1, "SUSPENDED", "racing suspension")["status"]
            except ReservationError as e:
                return e.code
        with ThreadPoolExecutor(2) as pool:
            results = [f.result(timeout=30) for f in (pool.submit(run, ta, b), pool.submit(run, tb, a))]
        self.assertEqual(results.count("SUSPENDED"), 1, results)
        self.assertTrue(set(results) - {"SUSPENDED"} <= {"UNAUTHENTICATED", "LAST_MANAGER", "RETRY_SAME_KEY", "FORBIDDEN"},
                        results)
        with other._db.transaction() as c:
            active = c.execute("SELECT count(*) FROM staff_member WHERE status='ACTIVE'").fetchone()[0]
        self.assertEqual(active, 1)

    # ---------- reads and audit ----------
    def test_roster_audit_and_immutability(self):
        account, _ = self.newcomer()
        self.staff.invite(self.t_admin, uid(), account, "SUPPORT", "front desk cover")
        roster = self.staff.roster(self.t_admin)
        self.assertEqual({m["principal_id"] for m in roster["members"]}, {self.lead, self.admin, self.support, account})
        self.assertEqual(len(roster["open_requests"]), 1)
        page = self.staff.roster(self.t_admin, limit=2)
        rest = self.staff.roster(self.t_admin, limit=2, after=page["next"])
        self.assertEqual(len({m["principal_id"] for m in page["members"] + rest["members"]}), 4)
        self.code("FORBIDDEN", lambda: self.staff.roster(self.t_support))
        self.code("FORBIDDEN", lambda: self.staff.audit_page(self.t_support))
        audit = self.staff.audit_page(self.t_admin)
        self.assertEqual(audit["items"][0]["action"], "staff.invite")
        self.assertEqual(audit["items"][0]["reason"], "front desk cover")
        self.assertEqual(self.staff.audit_page(self.t_admin, target=account)["items"][0]["target_id"], account)
        text = str(roster) + str(audit)
        self.assertNotIn("password_hash", text)
        with self.db.transaction() as c:
            for secret in c.execute("SELECT salt, password_hash FROM pilot_principal").fetchone():
                self.assertNotIn(secret, text)
        for sql in ("UPDATE staff_audit SET reason='edited'", "DELETE FROM staff_audit"):
            with self.assertRaises(self.psycopg.errors.CheckViolation):
                with self.db.transaction() as c:
                    c.execute(sql)

    def test_upgrade_keeps_existing_principals_and_sessions(self):
        schema = "rg_test_" + uuid4().hex
        old = PostgresReservations(self.connect, schema)
        def cleanup():
            with old.transaction(setup=True) as c:
                c.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        self.addCleanup(cleanup)
        with tempfile.TemporaryDirectory() as folder:
            chain = sorted(MIGRATIONS.glob("*.sql"))
            for p in chain[:[c.name for c in chain].index(next(c.name for c in chain if "staff_access" in c.name))]:
                shutil.copy(p, Path(folder) / p.name)
            old.migrate(Path(folder))
        rider = uid()
        with old.transaction() as c:
            c.execute("INSERT INTO rider(id) VALUES (%s)", (rider,))
        pilots = PostgresPilotAccounts(self.connect, schema)
        pilots.provision_test_account("rider_one", PW, "passenger", rider)
        token = pilots.login("rider_one", PW)["token"]
        old.migrate()
        start = datetime.now(timezone.utc) + timedelta(hours=2)
        self.assertEqual(pilots.request(token, uid(), start, start + timedelta(hours=1), 1)["status"], "REQUESTED")
        with old.transaction() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM schema_migration").fetchone()[0],
                             len(list(MIGRATIONS.glob("*.sql"))))


if __name__ == "__main__":
    unittest.main()
