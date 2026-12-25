# SPDX-License-Identifier: AGPL-3.0-only
"""Real PostgreSQL tests, mandatory when RIDEGURU_REQUIRE_PG_TESTS=1."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import os
from dataclasses import replace
import time
import secrets
from pathlib import Path
import shutil
import tempfile
import threading
import unittest
from uuid import uuid4
from types import SimpleNamespace

from backend.postgres_pilot_lifecycle import PostgresPilotLifecycle
from backend.postgres_trip_completion import (PostgresTripCompletion, TestCaptureEvidence,
                                              TestCaptureEvidenceStore)
from backend.postgres_trip_start import (PostgresTripStart, TestAuthorizationEvidence,
                                         TestPaymentEvidenceStore)
from backend.postgres_pilot_accounts import PostgresPilotAccounts, _SessionReservations
from backend import pilot_accounts
from backend.postgres_reservations import (PostgresReservations, ReservationError,
                                           business_rejection, fingerprint, schema_name, instant, MIGRATIONS)

DSN = os.environ.get("RIDEGURU_TEST_PG_DSN")
REQUIRED = os.environ.get("RIDEGURU_REQUIRE_PG_TESTS") == "1"


def uid():
    return str(uuid4())


class PostgresBoundaryTests(unittest.TestCase):
    def test_migration_inventory_is_contiguous(self):
        names = sorted(p.name for p in MIGRATIONS.glob("*.sql"))
        self.assertEqual([int(name[:3]) for name in names],
                         list(range(1, len(names) + 1)))
        self.assertEqual(names[6:10], [
            "007_staff_access.sql", "008_driver_business.sql",
            "009_support_compliance.sql", "010_finance_review.sql",
        ])

    def test_synthetic_schema_only(self):
        for bad in ["public","rideguru","rg_test_","rg_test_x;drop table rider","rg_test_../x"]:
            with self.assertRaises(ValueError):
                schema_name(bad)
        self.assertEqual(schema_name("rg_test_example"),"rg_test_example")

    def test_fingerprint_canonical_and_distinct(self):
        self.assertEqual(fingerprint({"a":1,"b":2}),fingerprint({"b":2,"a":1}))
        self.assertNotEqual(fingerprint([1,2]),fingerprint([2,1]))
        with self.assertRaises(ReservationError):
            instant(datetime(2030,1,1))

    def test_business_error_contract_is_bounded(self):
        def fault(state,reason):
            return SimpleNamespace(sqlstate=state,diag=SimpleNamespace(message_primary=reason))
        self.assertEqual(business_rejection(fault("RGB01","PREFERRED_DRIVER")),"PREFERRED_DRIVER")
        self.assertEqual(business_rejection(fault("RGB01","BUFFER")),"BUFFER")
        self.assertIsNone(business_rejection(fault("RGB01","unrecognized internal diagnostic")))
        self.assertIsNone(business_rejection(fault("P0001","PREFERRED_DRIVER")))


@unittest.skipUnless(DSN or REQUIRED, "Isolated PostgreSQL DSN not configured")
class PostgresReservationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not DSN:
            raise RuntimeError("PostgreSQL CI required but DSN missing")
        import psycopg
        from psycopg.conninfo import conninfo_to_dict
        d = conninfo_to_dict(DSN)
        if d.get("dbname") != "rideguru_test" or d.get("host") not in ("127.0.0.1","localhost"):
            raise RuntimeError("Tests must use the isolated local rideguru_test database")
        # Explicit host and database only; no alternate host or raw options.
        if "hostaddr" in d or "service" in d or "options" in d:
            raise RuntimeError("Unsupported test connection options")
        cls.connect = staticmethod(lambda: psycopg.connect(DSN,connect_timeout=5))

    def setUp(self):
        self.schema = "rg_test_"+uuid4().hex
        self.db = PostgresReservations(self.connect,self.schema)
        self.addCleanup(self.drop_schema)
        self.db.migrate()
        self.rider,self.other,self.driver,self.driver2 = (uid() for _ in range(4))
        self.start=datetime.now(timezone.utc)+timedelta(hours=2)
        self.end=self.start+timedelta(hours=1)
        with self.db.transaction() as c:
            c.executemany("INSERT INTO rider(id) VALUES (%s)",[(self.rider,),(self.other,)])
            c.executemany("""INSERT INTO driver(id,eligible,verified_until,available_from,
                available_until,seat_capacity) VALUES (%s,true,%s,%s,%s,4)""",
                [(d,self.end+timedelta(hours=5),self.start-timedelta(hours=1),
                  self.end+timedelta(hours=5)) for d in (self.driver,self.driver2)])

    def drop_schema(self):
        with self.db.transaction(setup=True) as c:
            c.execute(f'DROP SCHEMA IF EXISTS "{self.schema}" CASCADE')

    def invite(self,rid,driver,version=1):
        with self.db.transaction() as c:
            c.execute("""INSERT INTO invitation(ride_id,ride_version,driver_id,expires_at)
                VALUES (%s,%s,%s,clock_timestamp()+interval '10 minutes')""",(rid,version,driver))

    def ride_offer(self,rider=None,driver=None,start=None,end=None,version=1):
        rider,driver=rider or self.rider,driver or self.driver
        r=self.db.request(rider,uid(),start or self.start,end or self.end,2)["ride_id"]
        self.invite(r,driver,version)
        o=self.db.offer(driver,uid(),r,version,7500)["offer_id"]
        return r,o

    def counts(self):
        with self.db.transaction() as c:
            return tuple(c.execute("SELECT (SELECT count(*) FROM ride), "
                "(SELECT count(*) FROM reservation WHERE status='HELD_TEST'), "
                "(SELECT count(*) FROM audit_event),(SELECT count(*) FROM outbox), "
                "(SELECT count(*) FROM command_receipt)").fetchone())

    def assert_error(self,code,fn):
        with self.assertRaises(ReservationError) as ex:
            fn()
        self.assertEqual(ex.exception.code,code)

    def parallel(self,left,right):
        barrier=threading.Barrier(2)
        def run(fn):
            barrier.wait(timeout=5)
            try:
                return fn()
            except ReservationError as e:
                return e.code
        with ThreadPoolExecutor(max_workers=2) as pool:
            a=pool.submit(run,left);b=pool.submit(run,right)
            return a.result(timeout=25),b.result(timeout=25)

    def test_migration_repeat_checksum_drift(self):
        self.assertTrue((MIGRATIONS/"006_dispatch_presence.sql").is_file())
        self.assertGreaterEqual(len(list(MIGRATIONS.glob("*.sql"))),6)
        self.db.migrate()
        with self.db.transaction() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM schema_migration").fetchone()[0],
                             len(list(MIGRATIONS.glob("*.sql"))))
        with tempfile.TemporaryDirectory() as d:
            for migration in MIGRATIONS.glob("*.sql"):
                shutil.copy(migration, Path(d)/migration.name)
            p=Path(d)/"001_reservations.sql"
            p.write_text(p.read_text()+"\n-- changed\n")
            with self.assertRaisesRegex(RuntimeError,"checksum"):
                self.db.migrate(Path(d))
        self.db.migrate()

    def test_forward_upgrade_keeps_p1a_records(self):
        schema = "rg_test_" + uuid4().hex
        old = PostgresReservations(self.connect, schema)
        def cleanup():
            with old.transaction(setup=True) as c:
                c.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        self.addCleanup(cleanup)
        with tempfile.TemporaryDirectory() as folder:
            shutil.copy(MIGRATIONS/"001_reservations.sql", Path(folder)/"001_reservations.sql")
            old.migrate(Path(folder))
        with old.transaction() as c:
            c.execute("INSERT INTO rider(id) VALUES (%s)", (self.rider,))
        ride = old.request(self.rider, uid(), self.start, self.end, 2)
        old.migrate()
        self.assertEqual(old.history(self.rider)[0]["ride_id"], ride["ride_id"])
        with old.transaction() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM schema_migration").fetchone()[0],
                             len(list(MIGRATIONS.glob("*.sql"))))

    def test_forward_upgrade_from_driver_business_preserves_history_and_checksums(self):
        schema = "rg_test_" + uuid4().hex
        old = PostgresReservations(self.connect, schema)

        def cleanup():
            with old.transaction(setup=True) as c:
                c.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')

        self.addCleanup(cleanup)
        with tempfile.TemporaryDirectory() as folder:
            prefix = sorted(MIGRATIONS.glob("*.sql"))[:8]
            for migration in prefix:
                shutil.copy(migration, Path(folder) / migration.name)
            old.migrate(Path(folder))
        with old.transaction() as c:
            c.execute("INSERT INTO rider(id) VALUES (%s)", (self.rider,))
        ride = old.request(self.rider, uid(), self.start, self.end, 2)
        with old.transaction() as c:
            before = c.execute(
                "SELECT name, sha256, applied_at FROM schema_migration ORDER BY name"
            ).fetchall()
        self.assertEqual(len(before), 8)
        old.migrate()
        old.migrate()
        with old.transaction() as c:
            after = c.execute(
                "SELECT name, sha256, applied_at FROM schema_migration ORDER BY name"
            ).fetchall()
        self.assertEqual(after[:8], before)
        self.assertEqual([row[0] for row in after[8:10]],
                         ["009_support_compliance.sql", "010_finance_review.sql"])
        self.assertEqual(len(after), len(list(MIGRATIONS.glob("*.sql"))))
        self.assertEqual(old.history(self.rider)[0]["ride_id"], ride["ride_id"])

    def authenticated(self):
        facade = PostgresPilotAccounts(self.connect, self.schema)
        secret = "synthetic-testing-passphrase"
        members = {}
        for name, role, actor in (("rider_one", "passenger", self.rider),
                                  ("rider_two", "passenger", self.other),
                                  ("driver_one", "driver", self.driver),
                                  ("driver_two", "driver", self.driver2)):
            principal = facade.provision_test_account(name, secret, role, actor)
            login = facade.login(name, secret)
            self.assertEqual(login["principal_id"], principal)
            self.assertEqual(login["role"], role)
            members[name] = (principal, login["token"])
        return facade, secret, members

    def test_decline_is_immutable_version_scoped_and_replayable(self):
        import psycopg
        api, _, members = self.authenticated()
        rider, driver, other = [members[n][1] for n in ("rider_one","driver_one","driver_two")]
        ride = api.request(rider,uid(),self.start,self.end,2)["ride_id"]
        self.invite(ride,self.driver)
        err_decline = lambda code, token, version=1: self.assert_error(code,
            lambda:api.decline_invitation(token,uid(),ride,version))
        err_decline("FORBIDDEN",rider)
        err_decline("NOT_FOUND",other)
        err_decline("NOT_FOUND",driver,2)
        key=uid()
        result=api.decline_invitation(driver,key,ride,1)
        self.assertEqual(result["status"],"DECLINED")
        self.assertEqual(api.decline_invitation(driver,key,ride,1),result)
        self.assert_error("IDEMPOTENCY_MISMATCH",lambda:api.decline_invitation(driver,key,ride,2))
        err_decline("DISPATCH_STALE",driver)
        self.assert_error("DISPATCH_STALE",lambda:api.offer(driver,uid(),ride,1,7500))
        with self.db.transaction() as c:
            self.assertEqual(c.execute("SELECT status,version FROM ride WHERE id=%s",(ride,)).fetchone(),
                             ("REQUESTED",1))
            self.assertEqual(c.execute("SELECT count(*) FROM invitation_decline").fetchone()[0],1)
            self.assertEqual(c.execute("SELECT count(*) FROM audit_event WHERE kind='INVITATION_DECLINED'").fetchone()[0],1)
            self.assertEqual(c.execute("SELECT count(*) FROM command_receipt WHERE command='decline_invitation'").fetchone()[0],1)
        with self.assertRaises(psycopg.Error), self.db.transaction() as c:
            c.execute("""INSERT INTO offer(id,ride_id,ride_version,driver_id,fare_cents,expires_at)
                         VALUES (%s,%s,1,%s,7500,clock_timestamp()+interval '1 minute')""",
                      (uid(),ride,self.driver))
        with self.assertRaises(psycopg.Error), self.db.transaction() as c:
            c.execute("DELETE FROM invitation_decline WHERE ride_id=%s",(ride,))
        self.invite(ride,self.driver2)
        offer=api.offer(other,uid(),ride,1,7500)
        held=api.reserve(rider,uid(),ride,1,offer["offer_id"])
        fresh=api.release(other,uid(),ride,held["version"])
        self.invite(ride,self.driver,fresh["version"])
        self.assertEqual(api.offer(driver,uid(),ride,fresh["version"],7500)["version"],fresh["version"])

    def test_decline_cannot_withdraw_offer_and_races_exactly_one_winner(self):
        api, _, members=self.authenticated()
        rider,driver=[members[n][1] for n in ("rider_one","driver_one")]
        ride=api.request(rider,uid(),self.start,self.end,2)["ride_id"]
        self.invite(ride,self.driver)
        outcomes=self.parallel(lambda:api.decline_invitation(driver,uid(),ride,1),
                               lambda:api.offer(driver,uid(),ride,1,7500))
        self.assertEqual(sum(isinstance(v,dict) for v in outcomes),1)
        self.assertIn("DISPATCH_STALE",outcomes)
        with self.db.transaction() as c:
            self.assertEqual(c.execute("""SELECT (SELECT count(*) FROM offer WHERE ride_id=%s)
                       +(SELECT count(*) FROM invitation_decline WHERE ride_id=%s)""",(ride,ride)).fetchone()[0],1)
        offered,oid=self.ride_offer()
        self.assert_error("DISPATCH_STALE",lambda:api.decline_invitation(driver,uid(),offered,1))
        held=api.reserve(rider,uid(),offered,1,oid)
        self.assert_error("STALE_RIDE",lambda:api.decline_invitation(driver,uid(),offered,1))
        expired=api.request(rider,uid(),self.start,self.end,2)["ride_id"]
        self.invite(expired,self.driver)
        with self.db.transaction() as c:
            c.execute("UPDATE invitation SET expires_at=clock_timestamp()-interval '1 second' WHERE ride_id=%s",(expired,))
        self.assert_error("NOT_FOUND",lambda:api.decline_invitation(driver,uid(),expired,1))

    def test_authenticated_lifecycle_and_cross_account(self):
        api, _, members = self.authenticated()
        rider, other, driver, driver2 = [members[name][1] for name in
            ("rider_one","rider_two","driver_one","driver_two")]
        key = uid()
        ride = api.request(rider, key, self.start, self.end, 2)["ride_id"]
        self.assertEqual(api.request(rider, key, self.start, self.end, 2)["ride_id"], ride)
        self.assertEqual(api.history(other), [])
        self.assertEqual(api.history(rider)[0]["ride_id"], ride)
        self.assert_error("FORBIDDEN", lambda: api.request(driver, uid(), self.start, self.end, 2))
        self.invite(ride, self.driver)
        self.assert_error("NOT_FOUND", lambda: api.offer(driver2, uid(), ride, 1, 7000))
        offer = api.offer(driver, uid(), ride, 1, 7500)["offer_id"]
        self.assert_error("NOT_FOUND", lambda: api.reserve(other, uid(), ride, 1, offer))
        result = api.reserve(rider, uid(), ride, 1, offer)
        self.assertEqual(result["status"], "RESERVED_TEST")
        self.assert_error("NOT_FOUND", lambda: api.release(driver2, uid(), ride, 2))
        self.assertEqual(api.release(driver, uid(), ride, 2)["status"], "REQUESTED")
        self.assertEqual(api.cancel(rider, uid(), ride, 3)["status"], "CANCELED")
        self.assertEqual(api.history(rider)[0]["status"], "CANCELED")
        self.assertEqual(self.counts()[:4], (1,0,5,5))

    def test_login_rotation_expiry_logout_disable_and_replay(self):
        api, secret, members = self.authenticated()
        principal, token = members["rider_one"]
        self.assert_error("UNAUTHENTICATED", lambda: api.login("unknown_rider", secret))
        self.assert_error("UNAUTHENTICATED", lambda: api.login("rider_one", "different-secret"))
        self.assert_error("UNAUTHENTICATED", lambda: api.history("not-a-token"))
        key = uid()
        original = api.request(token, key, self.start, self.end, 2)
        other_worker = PostgresPilotAccounts(self.connect, self.schema)
        self.assertEqual(other_worker.history(token)[0]["ride_id"], original["ride_id"])
        with self.db.transaction() as c:
            digest, = c.execute("SELECT digest FROM pilot_session WHERE principal_id=%s",
                                (principal,)).fetchone()
            self.assertEqual(digest, pilot_accounts.token_digest(token))
            self.assertNotEqual(digest, token)
        replacement = other_worker.login("rider_one", secret)["token"]
        self.assert_error("UNAUTHENTICATED", lambda: api.request(token, key, self.start, self.end, 2))
        # Simulate rotation between actor resolution and the command transaction;
        # the bound authorization hook must also reject a receipt replay.
        stale_engine = _SessionReservations(self.connect, self.schema,
                                             pilot_accounts.token_digest(token))
        self.assert_error("UNAUTHENTICATED", lambda:
            stale_engine.request(self.rider, key, self.start, self.end, 2))
        self.assertEqual(api.request(replacement, key, self.start, self.end, 2), original)
        with self.db.transaction() as c:
            c.execute("""UPDATE pilot_session SET issued_at=clock_timestamp()-interval '2 hours',
                expires_at=clock_timestamp()-interval '1 hour' WHERE principal_id=%s""", (principal,))
        self.assert_error("UNAUTHENTICATED", lambda: api.history(replacement))
        new = api.login("rider_one", secret)["token"]
        api.logout(new)
        self.assert_error("UNAUTHENTICATED", lambda: api.history(new))
        fresh = api.login("rider_one", secret)["token"]
        api.disable_test_account(principal)
        self.assert_error("UNAUTHENTICATED", lambda: api.history(fresh))
        self.assert_error("UNAUTHENTICATED", lambda: api.login("rider_one", secret))
        self.assertEqual(self.counts(), (1,0,1,1,1))

    def test_authenticated_two_workers_reserve_race(self):
        api, _, members = self.authenticated()
        rider=members["rider_one"][1]
        ride=api.request(rider,uid(),self.start,self.end,2)["ride_id"]
        offers=[]
        for name,actor in (("driver_one",self.driver),("driver_two",self.driver2)):
            self.invite(ride,actor)
            offers.append(api.offer(members[name][1],uid(),ride,1,8000)["offer_id"])
        worker=PostgresPilotAccounts(self.connect,self.schema)
        a,b=self.parallel(lambda:api.reserve(rider,uid(),ride,1,offers[0]),
                          lambda:worker.reserve(rider,uid(),ride,1,offers[1]))
        self.assertEqual(sum(isinstance(x,dict) for x in (a,b)),1)
        self.assertIn("STALE_RIDE",(a,b))
        self.assertEqual(self.counts(),(1,1,4,4,4))

    def test_request_idempotency_and_scope(self):
        key=uid()
        first=self.db.request(self.rider,key,self.start,self.end,2)
        self.assertEqual(first,self.db.request(self.rider,key,self.start,self.end,2))
        self.assert_error("IDEMPOTENCY_MISMATCH",lambda:self.db.request(
            self.rider,key,self.start,self.end,3))
        self.assertEqual(self.counts(),(1,0,1,1,1))
        self.assertEqual(self.db.history(self.other),[])
        self.assert_error("NOT_FOUND",lambda:self.db.cancel(self.other,uid(),first["ride_id"],1))
        self.assertEqual(self.counts(),(1,0,1,1,1))

    def test_internal_ride_creation_contract_and_atomic_rollback(self):
        # Caller owns authentication/receipt; helper runs in its transaction.
        # A failed proposal must not leave a ride, event, or outbox record.
        now=datetime.now(timezone.utc)
        with self.assertRaisesRegex(RuntimeError,"abort synthetic confirmation"):
            with self.db.transaction() as c:
                made=self.db._create_ride(c,self.rider,self.start,self.end,2)
                self.assertEqual(made["status"],"REQUESTED")
                raise RuntimeError("abort synthetic confirmation")
        self.assertEqual(self.counts(),(0,0,0,0,0))
        for rider,start,end,seats,code in (
            (self.rider,now-timedelta(minutes=1),self.end,2,"INVALID_WINDOW"),
            (uid(),self.start,self.end,2,"NOT_FOUND"),
            (self.rider,self.start,self.end,7,"INVALID_NUMBER"),
        ):
            with self.assertRaises(ReservationError) as exc:
                with self.db.transaction() as c:
                    self.db._create_ride(c,rider,start,end,seats)
            self.assertEqual(exc.exception.code,code)
            self.assertEqual(self.counts(),(0,0,0,0,0))
        with self.db.transaction() as c:
            made=self.db._create_ride(c,self.rider,self.start,self.end,2)
            self.assertEqual(made["version"],1)
            row=c.execute("SELECT kind,ride_version,actor_id FROM audit_event WHERE ride_id=%s",
                          (made["ride_id"],)).fetchone()
            self.assertEqual((row[0],row[1],str(row[2])),("REQUESTED",1,self.rider))
        self.assertEqual(self.counts(),(1,0,1,1,0))

    def test_concurrent_identical_request(self):
        key=uid()
        a,b=self.parallel(lambda:self.db.request(self.rider,key,self.start,self.end,2),
                          lambda:self.db.request(self.rider,key,self.start,self.end,2))
        self.assertEqual(a,b)
        self.assertIsInstance(a,dict)
        self.assertEqual(self.counts(),(1,0,1,1,1))

    def test_one_booking_two_concurrent_accepts(self):
        r,o=self.ride_offer()
        self.invite(r,self.driver2)
        o2=self.db.offer(self.driver2,uid(),r,1,7000)["offer_id"]
        a,b=self.parallel(lambda:self.db.reserve(self.rider,uid(),r,1,o),
                          lambda:self.db.reserve(self.rider,uid(),r,1,o2))
        self.assertEqual(sum(isinstance(x,dict) for x in (a,b)),1)
        self.assertIn("STALE_RIDE",(a,b))
        self.assertEqual(self.counts(),(1,1,4,4,4))

    def test_driver_overlap_prevented_by_database(self):
        r,o=self.ride_offer()
        r2,o2=self.ride_offer(self.other,self.driver,self.start+timedelta(minutes=20),
                             self.end+timedelta(minutes=20))
        a,b=self.parallel(lambda:self.db.reserve(self.rider,uid(),r,1,o),
                          lambda:self.db.reserve(self.other,uid(),r2,1,o2))
        self.assertEqual(sum(isinstance(x,dict) for x in (a,b)),1)
        self.assertIn("RESERVATION_CONFLICT",(a,b))
        self.assertEqual(self.counts(),(2,1,5,5,5))
        winner=a if isinstance(a,dict) else b
        self.db.release(self.driver,uid(),winner["ride_id"],2)
        loser=(self.other,r2,o2) if isinstance(a,dict) else (self.rider,r,o)
        self.assertEqual(self.db.reserve(loser[0],uid(),loser[1],1,loser[2])["status"],"RESERVED_TEST")

    def test_cancel_racing_reserve(self):
        r,o=self.ride_offer()
        a,b=self.parallel(lambda:self.db.reserve(self.rider,uid(),r,1,o),
                          lambda:self.db.cancel(self.rider,uid(),r,1))
        self.assertEqual(sum(isinstance(x,dict) for x in (a,b)),1)
        self.assertIn("STALE_RIDE",(a,b))
        self.assertEqual(self.counts(),(1,int(isinstance(a,dict)),3,3,3))
        if isinstance(a,dict):
            self.db.cancel(self.rider,uid(),r,2)
        self.assertEqual(self.counts()[1],0)

    def test_invitation_expiry_and_vehicle_capacity_rechecked(self):
        r,o=self.ride_offer()
        with self.db.transaction() as c:
            c.execute("UPDATE driver SET seat_capacity=1 WHERE id=%s",(self.driver,))
        self.assert_error("DRIVER_INELIGIBLE",lambda:self.db.reserve(self.rider,uid(),r,1,o))
        with self.db.transaction() as c:
            c.execute("UPDATE driver SET seat_capacity=4 WHERE id=%s",(self.driver,))
            c.execute("UPDATE invitation SET expires_at=clock_timestamp()-interval '1 second' WHERE ride_id=%s",(r,))
        self.assert_error("OFFER_EXPIRED",lambda:self.db.reserve(self.rider,uid(),r,1,o))
        self.assertEqual(self.counts(),(1,0,2,2,2))

    def test_adjacent_blocked_windows_allowed(self):
        r,o=self.ride_offer()
        r2,o2=self.ride_offer(self.other,self.driver,self.end,self.end+timedelta(hours=1))
        self.db.reserve(self.rider,uid(),r,1,o)
        self.db.reserve(self.other,uid(),r2,1,o2)
        self.assertEqual(self.counts()[1],2)

    def test_expired_ineligible_wrong_actor_and_replay(self):
        r,o=self.ride_offer()
        self.assert_error("NOT_FOUND",lambda:self.db.reserve(self.other,uid(),r,1,o))
        self.assert_error("NOT_FOUND",lambda:self.db.offer(self.driver2,uid(),r,1,1))
        with self.db.transaction() as c:
            c.execute("UPDATE driver SET eligible=false WHERE id=%s",(self.driver,))
        self.assert_error("DRIVER_INELIGIBLE",lambda:self.db.reserve(self.rider,uid(),r,1,o))
        with self.db.transaction() as c:
            c.execute("UPDATE driver SET eligible=true WHERE id=%s",(self.driver,))
            c.execute("UPDATE offer SET expires_at=clock_timestamp()-interval '1 second' WHERE id=%s",(o,))
        self.assert_error("OFFER_EXPIRED",lambda:self.db.reserve(self.rider,uid(),r,1,o))
        self.assertEqual(self.counts(),(1,0,2,2,2))

    def test_release_reoffer_and_cancel(self):
        r,o=self.ride_offer()
        key=uid()
        first=self.db.reserve(self.rider,key,r,1,o)
        self.assertTrue(first["synthetic"])
        self.assertEqual(first,self.db.reserve(self.rider,key,r,1,o))
        self.assert_error("NOT_FOUND",lambda:self.db.release(self.driver2,uid(),r,2))
        self.db.release(self.driver,uid(),r,2)
        self.assert_error("STALE_RIDE",lambda:self.db.reserve(self.rider,uid(),r,1,o))
        self.assert_error("NOT_FOUND",lambda:self.db.reserve(self.rider,uid(),r,3,o))
        self.invite(r,self.driver2,3)
        fresh=self.db.offer(self.driver2,uid(),r,3,6500)["offer_id"]
        self.db.reserve(self.rider,uid(),r,3,fresh)
        self.db.cancel(self.rider,uid(),r,4)
        self.assertEqual(self.counts()[:4],(1,0,7,7))
        self.assertEqual(self.db.history(self.rider)[0]["status"],"CANCELED")

    def test_rollback_event_and_command_receipt(self):
        r,o=self.ride_offer()
        original=self.db._event
        def fail(*args):
            original(*args)
            raise RuntimeError("synthetic crash after outbox insert")
        self.db._event=fail
        key=uid()
        before=self.counts()
        with self.assertRaisesRegex(RuntimeError,"synthetic crash"):
            self.db.reserve(self.rider,key,r,1,o)
        self.assertEqual(before,self.counts())
        self.db._event=original
        result=self.db.reserve(self.rider,key,r,1,o)
        restarted=PostgresReservations(self.connect,self.schema)
        self.assertEqual(result,restarted.reserve(self.rider,key,r,1,o))
        self.assertEqual(self.counts(),(1,1,3,3,3))

    def test_rider_history_pagination_and_same_timestamp(self):
        ids=[self.db.request(self.rider,uid(),self.start,self.end,1)["ride_id"] for _ in range(5)]
        self.db.request(self.other,uid(),self.start,self.end,1)
        with self.db.transaction() as c:
            c.execute("UPDATE ride SET created_at=%s WHERE rider_id=%s",(self.start,self.rider))
        seen=[]
        before=None
        while True:
            page=self.db.history(self.rider,2,before)
            if not page:
                break
            seen.extend(x["ride_id"] for x in page)
            before=(page[-1]["created_at"],page[-1]["ride_id"])
            self.assertLessEqual(len(seen),5)
        self.assertEqual(seen,sorted(ids,reverse=True))


    def assignment_fixture(self):
        _, _, members = self.authenticated()
        api = PostgresPilotLifecycle(self.connect, self.schema)
        rider = members["rider_one"][1]
        other = members["rider_two"][1]
        driver = members["driver_one"][1]
        driver2 = members["driver_two"][1]
        ride, offer = self.ride_offer()
        held = api.reserve(rider, uid(), ride, 1, offer)
        vehicle, foreign, small, not_ready = (uid() for _ in range(4))
        with self.db.transaction() as c:
            c.executemany("""INSERT INTO synthetic_vehicle(id,driver_id,seat_capacity,ready,verified_until)
                    VALUES (%s,%s,%s,%s,%s)""",
                [(vehicle,self.driver,4,True,self.end+timedelta(hours=1)),
                 (foreign,self.driver2,4,True,self.end+timedelta(hours=1)),
                 (small,self.driver,1,True,self.end+timedelta(hours=1)),
                 (not_ready,self.driver,4,False,self.end+timedelta(hours=1))])
        return api, rider, other, driver, driver2, ride, held, vehicle, foreign, small, not_ready

    def test_assignment_auth_snapshot_and_arrival(self):
        api,rider,other,driver,d2,ride,held,vehicle,foreign,small,bad = self.assignment_fixture()
        key = uid()
        before = self.counts()
        self.assert_error("FORBIDDEN", lambda: api.assign(rider,key,ride,2,vehicle))
        self.assert_error("NOT_FOUND", lambda: api.assign(d2,key,ride,2,foreign))
        for v in (foreign, small, bad):
            self.assert_error("VEHICLE_INELIGIBLE", lambda: api.assign(driver,key,ride,2,v))
        self.assert_error("STALE_RIDE", lambda: api.arrive(driver,key,ride,2))
        self.assertEqual(self.counts(), before)
        result = api.assign(driver,key,ride,2,vehicle)
        self.assertEqual(result["status"],"ASSIGNED_TEST")
        self.assertEqual(result["fare_cents"],held["fare_cents"])
        self.assertEqual(result["reservation_id"],held["reservation_id"])
        second = PostgresPilotLifecycle(self.connect,self.schema)
        self.assertEqual(second.assign(driver,key,ride,2,vehicle),result)
        self.assert_error("IDEMPOTENCY_MISMATCH", lambda: second.assign(driver,key,ride,2,small))
        self.assert_error("NOT_FOUND", lambda: api.assignment(other,ride))
        self.assert_error("NOT_FOUND", lambda: api.assignment(d2,ride))
        self.assertEqual(second.assignment(rider,ride),second.assignment(driver,ride))
        self.assert_error("STALE_RIDE", lambda: api.release(driver,uid(),ride,3))
        self.assert_error("STALE_RIDE", lambda: api.cancel(rider,uid(),ride,3))
        # Changes in live readiness/capacity do not mutate the frozen snapshot.
        with self.db.transaction() as c:
            c.execute("UPDATE synthetic_vehicle SET seat_capacity=3,ready=false WHERE id=%s",(vehicle,))
        self.assertEqual(second.assignment(rider,ride)["vehicle_seats"],4)
        self.assert_error("VEHICLE_INELIGIBLE", lambda: second.arrive(driver,uid(),ride,3))
        with self.db.transaction() as c:
            c.execute("UPDATE synthetic_vehicle SET ready=true WHERE id=%s",(vehicle,))
        arrived = second.arrive(driver,uid(),ride,3)
        self.assertEqual(arrived["status"],"ARRIVED_TEST")
        self.assertEqual(api.assignment(rider,ride)["version"],4)
        self.assertFalse(hasattr(api,"start"))
        self.assertFalse(hasattr(api,"complete"))
        self.assert_error("STALE_RIDE", lambda: api.assign(driver,uid(),ride,4,vehicle))
        # Direct database mutation is rejected, not merely hidden by the facade.
        import psycopg
        for statement in ("UPDATE synthetic_assignment_snapshot SET vehicle_seats=5",
                          "DELETE FROM synthetic_assignment_snapshot"):
            with self.assertRaises(psycopg.errors.CheckViolation):
                with self.db.transaction() as c:
                    c.execute(statement)
        closed = second.cancel_assignment(rider,uid(),ride,4)
        self.assertEqual(closed["status"],"CANCELED")
        self.assertEqual(self.counts()[:4],(1,0,6,6))
        with self.db.transaction() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM synthetic_assignment_snapshot").fetchone()[0],1)

    def test_assignment_release_race_and_reoffer(self):
        api,rider,other,driver,d2,ride,held,vehicle,foreign,small,bad = self.assignment_fixture()
        second = PostgresPilotLifecycle(self.connect,self.schema)
        results = self.parallel(lambda: api.assign(driver,uid(),ride,2,vehicle),
                                lambda: second.release(driver,uid(),ride,2))
        self.assertEqual(sum(isinstance(x,dict) for x in results),1)
        selected = next(x for x in results if isinstance(x,dict))
        if selected["status"] == "ASSIGNED_TEST":
            self.assertEqual(api.release_assignment(driver,uid(),ride,3)["status"],"REQUESTED")
            version = 4
        else:
            self.assertEqual(selected["status"],"REQUESTED")
            version = 3
        self.invite(ride,self.driver2,version)
        offer = second.offer(d2,uid(),ride,version,8200)["offer_id"]
        new_hold = second.reserve(rider,uid(),ride,version,offer)
        self.assertNotEqual(new_hold["reservation_id"],held["reservation_id"])
        assigned = api.assign(d2,uid(),ride,version+1,foreign)
        self.assertEqual(assigned["fare_cents"],8200)
        self.assertEqual(assigned["vehicle_id"],foreign)
        self.assert_error("NOT_FOUND", lambda: api.assignment(driver,ride))
        # Release/cancel race serializes on the same ride lock.
        a,b = self.parallel(lambda: api.release_assignment(d2,uid(),ride,version+2),
                           lambda: second.cancel_assignment(rider,uid(),ride,version+2))
        self.assertEqual(sum(isinstance(x,dict) for x in [a,b]),1)
        self.assertEqual(self.counts()[1],0)

    def test_assignment_rollback_and_expiry(self):
        api,rider,other,driver,d2,ride,held,vehicle,foreign,small,bad = self.assignment_fixture()
        before = self.counts()
        key = uid()
        with self.db.transaction() as c:
            c.execute("UPDATE synthetic_vehicle SET verified_until=clock_timestamp()-interval '1 minute' WHERE id=%s",(vehicle,))
        self.assert_error("VEHICLE_INELIGIBLE", lambda: api.assign(driver,key,ride,2,vehicle))
        with self.db.transaction() as c:
            c.execute("UPDATE synthetic_vehicle SET verified_until=%s WHERE id=%s",(self.end+timedelta(hours=1),vehicle))
            c.execute("""CREATE FUNCTION deny_assignment_outbox() RETURNS trigger LANGUAGE plpgsql AS $$
                        BEGIN RAISE EXCEPTION 'test rollback'; END; $$""")
            c.execute("""CREATE TRIGGER deny_outbox BEFORE INSERT ON outbox FOR EACH ROW
                         EXECUTE FUNCTION deny_assignment_outbox()""")
        import psycopg
        with self.assertRaises(psycopg.errors.RaiseException):
            api.assign(driver,key,ride,2,vehicle)
        self.assertEqual(self.counts(),before)
        with self.db.transaction() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM synthetic_assignment_snapshot").fetchone()[0],0)
            c.execute("DROP TRIGGER deny_outbox ON outbox")
        result = api.assign(driver,key,ride,2,vehicle)
        self.assertEqual(result["status"],"ASSIGNED_TEST")
        api.logout(driver)
        self.assert_error("UNAUTHENTICATED",lambda: api.assign(driver,key,ride,2,vehicle))

    def test_upgrade_002_preserves_held_reservation(self):
        schema = "rg_test_"+uuid4().hex
        old = PostgresReservations(self.connect,schema)
        def cleanup():
            with old.transaction(setup=True) as c:
                c.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        self.addCleanup(cleanup)
        with tempfile.TemporaryDirectory() as folder:
            for name in ("001_reservations.sql","002_synthetic_principals.sql"):
                shutil.copy(MIGRATIONS/name,Path(folder)/name)
            old.migrate(Path(folder))
        with old.transaction() as c:
            c.execute("INSERT INTO rider(id) VALUES (%s)",(self.rider,))
            c.execute("""INSERT INTO driver(id,eligible,verified_until,available_from,available_until,seat_capacity)
                         VALUES (%s,true,%s,%s,%s,4)""",
                      (self.driver,self.end+timedelta(hours=2),self.start-timedelta(hours=1),self.end+timedelta(hours=2)))
        ride = old.request(self.rider,uid(),self.start,self.end,2)["ride_id"]
        with old.transaction() as c:
            c.execute("INSERT INTO invitation VALUES (%s,1,%s,clock_timestamp()+interval '5 minutes')",(ride,self.driver))
        offer = old.offer(self.driver,uid(),ride,1,7500)["offer_id"]
        key = uid()
        held = old.reserve(self.rider,key,ride,1,offer)
        old.migrate()
        self.assertEqual(old.reserve(self.rider,key,ride,1,offer),held)
        self.assertEqual(old.history(self.rider)[0]["status"],"RESERVED_TEST")
        self.assertEqual(old.release(self.driver,uid(),ride,2)["status"],"REQUESTED")

    def test_concurrent_assignment_same_hold(self):
        api,rider,other,driver,d2,ride,held,vehicle,foreign,small,bad = self.assignment_fixture()
        second = PostgresPilotLifecycle(self.connect,self.schema)
        with self.db.transaction() as c:
            c.execute("UPDATE synthetic_vehicle SET ready=true WHERE id=%s",(bad,))
        left,right = self.parallel(lambda: api.assign(driver,uid(),ride,2,vehicle),
                                   lambda: second.assign(driver,uid(),ride,2,bad))
        self.assertEqual(sum(isinstance(x,dict) for x in (left,right)),1)
        self.assertIn("STALE_RIDE",(left,right))
        self.assertEqual(self.counts()[:4],(1,1,4,4))
        with self.db.transaction() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM synthetic_assignment_snapshot").fetchone()[0],1)


    def start_fixture(self, *, future_seconds=3, duration_seconds=3600):
        _, _, members = self.authenticated()
        rider, other, driver, d2 = [members[name][1] for name in
            ("rider_one","rider_two","driver_one","driver_two")]
        secret = secrets.token_bytes(32)
        api = PostgresTripStart(self.connect,self.schema,pickup_key=secret)
        now = datetime.now(timezone.utc)
        with self.db.transaction() as c:
            c.execute("UPDATE driver SET available_from=%s", (now-timedelta(hours=1),))
        start = datetime.now(timezone.utc)+timedelta(seconds=future_seconds)
        end = start+timedelta(seconds=duration_seconds)
        ride, offer = self.ride_offer(start=start,end=end)
        held = api.reserve(rider,uid(),ride,1,offer)
        vehicle=uid()
        with self.db.transaction() as c:
            c.execute("INSERT INTO synthetic_vehicle VALUES (%s,%s,4,true,%s)",
                      (vehicle,self.driver,end+timedelta(hours=1)))
        api.assign(driver,uid(),ride,2,vehicle)
        self.assert_error("STALE_RIDE",lambda:api.start_ride(driver,uid(),ride,3,"000000"))
        self.assert_error("STALE_RIDE",lambda:api.issue_pickup_pin(rider,uid(),ride,3))
        api.arrive(driver,uid(),ride,3)
        evidence=TestAuthorizationEvidence(held["reservation_id"],uid(),held["fare_cents"],"USD",end+timedelta(hours=1))
        return api, secret, rider, other, driver, d2, ride, vehicle, start, end, evidence

    def wait_pickup(self, start):
        time.sleep(max(0,(start-datetime.now(timezone.utc)).total_seconds())+.08)

    def test_pickup_start_authority_payment_and_replay(self):
        api, secret, rider, other, driver, d2, ride, vehicle, start, end, evidence = self.start_fixture(future_seconds=5)
        pay = TestPaymentEvidenceStore(self.connect,self.schema)
        issue_key = uid()
        self.assert_error("FORBIDDEN", lambda: api.issue_pickup_pin(driver,issue_key,ride,4))
        self.assert_error("NOT_FOUND", lambda: api.issue_pickup_pin(other,issue_key,ride,4))
        issued = api.issue_pickup_pin(rider,issue_key,ride,4)
        pin = issued["pin"]
        self.assertRegex(pin,r"^[0-9]{6}$")
        second = PostgresTripStart(self.connect,self.schema,pickup_key=secret)
        self.assertEqual(issued, second.issue_pickup_pin(rider,issue_key,ride,4))
        self.assert_error("PIN_ALREADY_ISSUED", lambda: api.issue_pickup_pin(rider,uid(),ride,4))
        self.assert_error("PICKUP_WINDOW", lambda: api.start_ride(driver,uid(),ride,4,pin))
        self.wait_pickup(start)
        self.assert_error("PAYMENT_REQUIRED", lambda: api.start_ride(driver,uid(),ride,4,pin))
        for wrong in (replace(evidence, fare_cents=evidence.fare_cents+1),
                      replace(evidence, currency="EUR"), replace(evidence,reservation_id=uid())):
            self.assert_error("PAYMENT_MISMATCH", lambda: pay.record(ride,wrong))
        self.assert_error("PAYMENT_EXPIRED", lambda: pay.record(ride,replace(evidence,valid_until=end-timedelta(seconds=1))))
        self.assert_error("INVALID_PAYMENT_EVIDENCE", lambda: pay.record(ride,{"authorized": True}))
        recorded = pay.record(ride,evidence)
        self.assertEqual(pay.record(ride,evidence),recorded)
        self.assert_error("PAYMENT_EVIDENCE_CONFLICT", lambda: pay.record(ride,replace(evidence,provider_reference=uid())))
        self.assert_error("FORBIDDEN", lambda: api.start_ride(rider,uid(),ride,4,pin))
        self.assert_error("NOT_FOUND", lambda: api.start_ride(d2,uid(),ride,4,pin))
        self.assert_error("STALE_RIDE", lambda: api.start_ride(driver,uid(),ride,3,pin))
        with self.db.transaction() as c:
            c.execute("UPDATE synthetic_vehicle SET ready=false WHERE id=%s",(vehicle,))
        self.assert_error("VEHICLE_INELIGIBLE", lambda: api.start_ride(driver,uid(),ride,4,pin))
        with self.db.transaction() as c:
            c.execute("UPDATE synthetic_vehicle SET ready=true WHERE id=%s",(vehicle,))
            c.execute("UPDATE driver SET eligible=false WHERE id=%s",(self.driver,))
        self.assert_error("DRIVER_INELIGIBLE", lambda: api.start_ride(driver,uid(),ride,4,pin))
        with self.db.transaction() as c:
            c.execute("UPDATE driver SET eligible=true WHERE id=%s",(self.driver,))
        key = uid()
        result = api.start_ride(driver,key,ride,4,pin)
        self.assertEqual(result["status"],"IN_PROGRESS_TEST")
        self.assertEqual(second.start_ride(driver,key,ride,4,pin),result)
        self.assert_error("STALE_RIDE", lambda: second.start_ride(driver,uid(),ride,4,pin))
        self.assert_error("STALE_RIDE", lambda: api.release_assignment(driver,uid(),ride,5))
        self.assert_error("STALE_RIDE", lambda: api.cancel_assignment(rider,uid(),ride,5))
        with self.db.transaction() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM trip_start").fetchone()[0],1)
            self.assertEqual(c.execute("SELECT count(*) FROM pickup_pin WHERE consumed_at IS NOT NULL").fetchone()[0],1)
            receipt = c.execute("SELECT payload_sha256,response FROM command_receipt WHERE command='start_ride'").fetchone()
            self.assertNotEqual(receipt[0],fingerprint([ride,4,pin]))
            self.assertNotIn("pin",receipt[1])
            self.assertNotIn("pin",c.execute("SELECT response FROM command_receipt WHERE command='issue_pickup_pin'").fetchone()[0])
            self.assertEqual(c.execute("SELECT count(*) FROM audit_event WHERE kind='IN_PROGRESS_TEST'").fetchone()[0],1)
        self.assertEqual(self.counts()[1],1)
        api.logout(driver)
        self.assert_error("UNAUTHENTICATED", lambda: second.start_ride(driver,key,ride,4,pin))

    def test_pickup_pin_wrong_attempts_are_durable_and_bounded(self):
        api, secret, rider, other, driver, d2, ride, vehicle, start, end, evidence = self.start_fixture()
        pin=api.issue_pickup_pin(rider,uid(),ride,4)["pin"]
        bad="000000" if pin!="000000" else "111111"
        TestPaymentEvidenceStore(self.connect,self.schema).record(ride,evidence)
        self.wait_pickup(start)
        key=uid()
        result=api.start_ride(driver,key,ride,4,bad)
        self.assertEqual(result["status"],"PIN_DENIED")
        second=PostgresTripStart(self.connect,self.schema,pickup_key=secret)
        self.assertEqual(second.start_ride(driver,key,ride,4,bad),result)
        self.assert_error("IDEMPOTENCY_MISMATCH",lambda:second.start_ride(driver,key,ride,4,pin))
        with self.db.transaction() as c:
            self.assertEqual(c.execute("SELECT attempts FROM pickup_pin").fetchone()[0],1)
        for _ in range(4):
            self.assertEqual(api.start_ride(driver,uid(),ride,4,bad)["status"],"PIN_DENIED")
        self.assert_error("PIN_LOCKED", lambda: second.start_ride(driver,uid(),ride,4,pin))
        with self.db.transaction() as c:
            self.assertEqual(c.execute("SELECT attempts FROM pickup_pin").fetchone()[0],5)
            self.assertEqual(c.execute("SELECT count(*) FROM trip_start").fetchone()[0],0)

    def test_pickup_expiry_and_release_revoke(self):
        api, secret, rider, other, driver, d2, ride, vehicle, start, end, evidence = self.start_fixture()
        pin=api.issue_pickup_pin(rider,uid(),ride,4)["pin"]
        pay=TestPaymentEvidenceStore(self.connect,self.schema)
        pay.record(ride,evidence)
        self.wait_pickup(start)
        with self.db.transaction() as c:
            c.execute("UPDATE pickup_pin SET expires_at=issued_at+interval '1 microsecond'")
        self.assert_error("PIN_UNAVAILABLE", lambda: api.start_ride(driver,uid(),ride,4,pin))
        self.assertEqual(api.release_assignment(driver,uid(),ride,4)["status"],"REQUESTED")
        with self.db.transaction() as c:
            self.assertEqual(c.execute("SELECT status FROM test_payment_authorization").fetchone()[0],"VOID_REQUIRED")
            self.assertTrue(c.execute("SELECT revoked_at IS NOT NULL FROM pickup_pin").fetchone()[0])
        self.assert_error("STALE_RIDE", lambda: pay.record(ride,evidence))
        self.assert_error("NOT_FOUND", lambda: api.start_ride(driver,uid(),ride,4,pin))

    def test_start_cancel_race_and_rollback(self):
        api, secret, rider, other, driver, d2, ride, vehicle, start, end, evidence = self.start_fixture()
        pin=api.issue_pickup_pin(rider,uid(),ride,4)["pin"]
        TestPaymentEvidenceStore(self.connect,self.schema).record(ride,evidence)
        self.wait_pickup(start)
        key=uid()
        before=self.counts()
        with self.db.transaction() as c:
            c.execute("""CREATE FUNCTION deny_start_outbox() RETURNS trigger LANGUAGE plpgsql AS $$
                       BEGIN RAISE EXCEPTION 'test rollback'; END; $$""")
            c.execute("CREATE TRIGGER deny_outbox BEFORE INSERT ON outbox FOR EACH ROW EXECUTE FUNCTION deny_start_outbox()")
        import psycopg
        with self.assertRaises(psycopg.errors.RaiseException):
            api.start_ride(driver,key,ride,4,pin)
        self.assertEqual(before,self.counts())
        with self.db.transaction() as c:
            self.assertFalse(c.execute("SELECT consumed_at IS NOT NULL FROM pickup_pin").fetchone()[0])
            self.assertEqual(c.execute("SELECT count(*) FROM trip_start").fetchone()[0],0)
            c.execute("DROP TRIGGER deny_outbox ON outbox")
        second=PostgresTripStart(self.connect,self.schema,pickup_key=secret)
        a,b=self.parallel(lambda:api.start_ride(driver,key,ride,4,pin),lambda:second.cancel_assignment(rider,uid(),ride,4))
        self.assertEqual(sum(isinstance(x,dict) for x in (a,b)),1)
        with self.db.transaction() as c:
            if isinstance(a,dict):
                self.assertEqual(a["status"],"IN_PROGRESS_TEST")
                self.assertEqual(c.execute("SELECT status FROM test_payment_authorization").fetchone()[0],"AUTHORIZED_TEST")
                self.assertEqual(c.execute("SELECT count(*) FROM trip_start").fetchone()[0],1)
            else:
                self.assertEqual(b["status"],"CANCELED")
                self.assertEqual(c.execute("SELECT status FROM test_payment_authorization").fetchone()[0],"VOID_REQUIRED")
                self.assertEqual(c.execute("SELECT count(*) FROM trip_start").fetchone()[0],0)

    def test_two_concurrent_starts(self):
        api, secret, rider, other, driver, d2, ride, vehicle, start, end, evidence = self.start_fixture()
        pin=api.issue_pickup_pin(rider,uid(),ride,4)["pin"]
        TestPaymentEvidenceStore(self.connect,self.schema).record(ride,evidence)
        self.wait_pickup(start)
        second=PostgresTripStart(self.connect,self.schema,pickup_key=secret)
        results=self.parallel(lambda:api.start_ride(driver,uid(),ride,4,pin),
                              lambda:second.start_ride(driver,uid(),ride,4,pin))
        self.assertEqual(sum(isinstance(x,dict) for x in results),1)
        self.assertIn("STALE_RIDE",results)
        with self.db.transaction() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM trip_start").fetchone()[0],1)

    def test_old_authorization_cannot_fund_new_reservation(self):
        api, secret, rider, other, driver, d2, ride, vehicle, start, end, evidence = self.start_fixture(future_seconds=8)
        pay=TestPaymentEvidenceStore(self.connect,self.schema)
        pay.record(ride,evidence)
        api.issue_pickup_pin(rider,uid(),ride,4)
        api.release_assignment(driver,uid(),ride,4)
        self.invite(ride,self.driver2,5)
        offer=api.offer(d2,uid(),ride,5,7500)["offer_id"]
        held=api.reserve(rider,uid(),ride,5,offer)
        second_car=uid()
        with self.db.transaction() as c:
            c.execute("INSERT INTO synthetic_vehicle VALUES (%s,%s,4,true,%s)",
                      (second_car,self.driver2,end+timedelta(hours=1)))
        api.assign(d2,uid(),ride,6,second_car)
        api.arrive(d2,uid(),ride,7)
        self.assert_error("PAYMENT_MISMATCH",lambda:pay.record(ride,evidence))
        self.assert_error("PAYMENT_EVIDENCE_CONFLICT",lambda:pay.record(ride,replace(evidence,reservation_id=held["reservation_id"])))
        pin=api.issue_pickup_pin(rider,uid(),ride,8)["pin"]
        self.wait_pickup(start)
        self.assert_error("PAYMENT_REQUIRED",lambda:api.start_ride(d2,uid(),ride,8,pin))
        with self.db.transaction() as c:
            self.assertEqual(c.execute("SELECT status FROM test_payment_authorization").fetchone()[0],"VOID_REQUIRED")

    def test_start_rechecks_payment_expiry(self):
        api, secret, rider, other, driver, d2, ride, vehicle, start, end, evidence = self.start_fixture()
        TestPaymentEvidenceStore(self.connect,self.schema).record(ride,evidence)
        pin=api.issue_pickup_pin(rider,uid(),ride,4)["pin"]
        self.wait_pickup(start)
        # Trusted fixture simulates shortened/expired provider authorization.
        with self.db.transaction() as c:
            c.execute("UPDATE test_payment_authorization SET valid_until=recorded_at+interval '1 microsecond'")
        self.assert_error("PAYMENT_REQUIRED",lambda:api.start_ride(driver,uid(),ride,4,pin))
        with self.db.transaction() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM trip_start").fetchone()[0],0)
            self.assertFalse(c.execute("SELECT consumed_at IS NOT NULL FROM pickup_pin").fetchone()[0])

    def test_driver_cannot_start_second_ride_while_first_is_underway(self):
        api, secret, rider, other, driver, d2, ride, vehicle, start, end, evidence = self.start_fixture(future_seconds=4,duration_seconds=5)
        pay=TestPaymentEvidenceStore(self.connect,self.schema)
        pay.record(ride,evidence)
        pin=api.issue_pickup_pin(rider,uid(),ride,4)["pin"]
        next_start=end+timedelta(seconds=1)
        next_end=next_start+timedelta(minutes=15)
        next_ride,offer=self.ride_offer(rider=self.other,start=next_start,end=next_end)
        next_hold=api.reserve(other,uid(),next_ride,1,offer)
        api.assign(driver,uid(),next_ride,2,vehicle)
        api.arrive(driver,uid(),next_ride,3)
        next_pin=api.issue_pickup_pin(other,uid(),next_ride,4)["pin"]
        pay.record(next_ride,TestAuthorizationEvidence(next_hold["reservation_id"],uid(),next_hold["fare_cents"],"USD",next_end+timedelta(minutes=5)))
        self.wait_pickup(start)
        self.assertEqual(api.start_ride(driver,uid(),ride,4,pin)["status"],"IN_PROGRESS_TEST")
        self.wait_pickup(next_start)
        self.assert_error("DRIVER_ALREADY_STARTED",lambda:api.start_ride(driver,uid(),next_ride,4,next_pin))
        with self.db.transaction() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM trip_start").fetchone()[0],1)

    def test_upgrade_003_preserves_arrived_hold(self):
        schema="rg_test_"+uuid4().hex
        old=PostgresReservations(self.connect,schema)
        def cleanup():
            with old.transaction(setup=True) as c:
                c.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        self.addCleanup(cleanup)
        with tempfile.TemporaryDirectory() as folder:
            for migration in sorted(MIGRATIONS.glob("*.sql"))[:3]:
                shutil.copy(migration,Path(folder)/migration.name)
            old.migrate(Path(folder))
        with old.transaction() as c:
            c.execute("INSERT INTO rider VALUES (%s)",(self.rider,))
            c.execute("INSERT INTO driver VALUES (%s,true,%s,%s,%s,4)",
                      (self.driver,self.end+timedelta(hours=1),self.start-timedelta(hours=1),self.end+timedelta(hours=1)))
            vehicle=uid()
            c.execute("INSERT INTO synthetic_vehicle VALUES (%s,%s,4,true,%s)",(vehicle,self.driver,self.end+timedelta(hours=1)))
        api=PostgresPilotLifecycle(self.connect,schema)
        api.provision_test_account("test_rider","synthetic-testing-passphrase","passenger",self.rider)
        api.provision_test_account("test_driver","synthetic-testing-passphrase","driver",self.driver)
        rider=api.login("test_rider","synthetic-testing-passphrase")["token"]
        driver=api.login("test_driver","synthetic-testing-passphrase")["token"]
        ride=api.request(rider,uid(),self.start,self.end,2)["ride_id"]
        with old.transaction() as c:
            c.execute("INSERT INTO invitation VALUES (%s,1,%s,clock_timestamp()+interval '10 minutes')",(ride,self.driver))
        offer=api.offer(driver,uid(),ride,1,7500)["offer_id"]
        held=api.reserve(rider,uid(),ride,1,offer)
        api.assign(driver,uid(),ride,2,vehicle)
        api.arrive(driver,uid(),ride,3)
        before=api.assignment(rider,ride)
        old.migrate()
        self.assertEqual(api.assignment(rider,ride),before)
        self.assertEqual(before["reservation_id"],held["reservation_id"])
        self.assertEqual(before["status"],"ARRIVED_TEST")
        with old.transaction() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM pickup_pin").fetchone()[0],0)
            self.assertEqual(c.execute("SELECT count(*) FROM test_payment_authorization").fetchone()[0],0)
        self.assertEqual(api.cancel_assignment(rider,uid(),ride,4)["status"],"CANCELED")


    def completion_fixture(self):
        api, secret, rider, other, driver, d2, ride, vehicle, start, end, evidence = self.start_fixture()
        finish=PostgresTripCompletion(self.connect,self.schema,pickup_key=secret)
        self.assert_error("STALE_RIDE",lambda:finish.complete_ride(driver,uid(),ride,4))
        pin=api.issue_pickup_pin(rider,uid(),ride,4)["pin"]
        TestPaymentEvidenceStore(self.connect,self.schema).record(ride,evidence)
        self.wait_pickup(start)
        api.start_ride(driver,uid(),ride,4,pin)
        return finish,secret,rider,other,driver,d2,ride,vehicle,end,evidence

    def capture_evidence(self,evidence):
        with self.db.transaction() as c:
            now=c.execute("SELECT clock_timestamp()").fetchone()[0]
        return TestCaptureEvidence(evidence.reservation_id,evidence.provider_reference,uid(),evidence.fare_cents,"USD",now)

    def test_completion_and_capture_journal_authority(self):
        api,secret,rider,other,driver,d2,ride,vehicle,end,evidence=self.completion_fixture()
        pay=TestCaptureEvidenceStore(self.connect,self.schema)
        self.assert_error("COMPLETION_REQUIRED",lambda:pay.record(ride,self.capture_evidence(evidence)))
        self.assert_error("FORBIDDEN",lambda:api.complete_ride(rider,uid(),ride,5))
        self.assert_error("NOT_FOUND",lambda:api.complete_ride(d2,uid(),ride,5))
        self.assert_error("STALE_RIDE",lambda:api.complete_ride(driver,uid(),ride,4))
        self.assert_error("NOT_FOUND",lambda:api.completion_status(rider,ride))
        # Even a partial direct insertion cannot commit a completion while
        # its ride and active reservation remain open.
        import psycopg
        with self.assertRaises(psycopg.errors.CheckViolation):
            with self.db.transaction() as c:
                c.execute("INSERT INTO trip_completion(reservation_id) VALUES (%s)",(evidence.reservation_id,))
        key=uid()
        done=api.complete_ride(driver,key,ride,5)
        self.assertEqual(done["status"],"COMPLETED_TEST")
        self.assertEqual(done["payment_status"],"CAPTURE_REQUIRED")
        self.assertEqual(done["fare_cents"],evidence.fare_cents)
        worker=PostgresTripCompletion(self.connect,self.schema,pickup_key=secret)
        self.assertEqual(worker.complete_ride(driver,key,ride,5),done)
        self.assert_error("NOT_FOUND",lambda:worker.complete_ride(driver,uid(),ride,6))
        self.assert_error("NOT_FOUND",lambda:worker.completion_status(other,ride))
        self.assert_error("NOT_FOUND",lambda:worker.completion_status(d2,ride))
        self.assertEqual(worker.completion_status(rider,ride),worker.completion_status(driver,ride))
        self.assertEqual(worker.completion_status(rider,ride)["payment_status"],"CAPTURE_REQUIRED")
        with self.db.transaction() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM active_driver_trip").fetchone()[0],0)
            self.assertEqual(c.execute("SELECT count(*) FROM trip_start").fetchone()[0],1)
            self.assertEqual(c.execute("SELECT count(*) FROM trip_completion").fetchone()[0],1)
            self.assertEqual(c.execute("SELECT count(*) FROM capture_journal_entry").fetchone()[0],0)
            self.assertEqual(c.execute("SELECT status FROM reservation").fetchone()[0],"COMPLETED_TEST")
        capture=self.capture_evidence(evidence)
        # Journal alone cannot commit without captured state, even if FK and
        # amount match. It also cannot be claimed by flipping status alone.
        with self.assertRaises(psycopg.errors.CheckViolation):
            with self.db.transaction() as c:
                c.execute("""INSERT INTO capture_journal(reservation_id,authorization_reference,capture_reference,
                            amount_cents,currency,captured_at) VALUES (%s,%s,%s,%s,'USD',%s)""",
                          (capture.reservation_id,capture.authorization_reference,capture.capture_reference,
                           capture.amount_cents,capture.captured_at))
        with self.assertRaises(psycopg.errors.CheckViolation):
            with self.db.transaction() as c:
                c.execute("UPDATE test_payment_authorization SET status='CAPTURED_TEST'")
        for wrong in (replace(capture,amount_cents=capture.amount_cents+1),
                      replace(capture,authorization_reference=uid()),replace(capture,reservation_id=uid()),
                      replace(capture,currency="EUR")):
            self.assert_error("CAPTURE_MISMATCH",lambda:pay.record(ride,wrong))
        for when in (capture.captured_at-timedelta(hours=1),evidence.valid_until,
                     capture.captured_at+timedelta(hours=1)):
            self.assert_error("CAPTURE_TIME_INVALID",lambda:pay.record(ride,replace(capture,captured_at=when)))
        self.assert_error("INVALID_CAPTURE_EVIDENCE",lambda:pay.record(ride,{"captured":True}))
        first,second=self.parallel(lambda:pay.record(ride,capture),
                                   lambda:TestCaptureEvidenceStore(self.connect,self.schema).record(ride,capture))
        self.assertEqual(first,second)
        self.assertEqual(first["payment_status"],"CAPTURED_TEST")
        self.assert_error("CAPTURE_EVIDENCE_CONFLICT",lambda:pay.record(ride,replace(capture,capture_reference=uid())))
        self.assertEqual(worker.completion_status(rider,ride)["payment_status"],"CAPTURED_TEST")
        self.assertNotIn("capture_reference",worker.completion_status(rider,ride))
        # Historical completion receipt remains the original obligation, current
        # read is the authoritative later payment state.
        self.assertEqual(worker.complete_ride(driver,key,ride,5),done)
        with self.db.transaction() as c:
            entries=c.execute("SELECT account,side,cents FROM capture_journal_entry ORDER BY side").fetchall()
            self.assertEqual(entries,[("UNALLOCATED_RIDE_FUNDS","CREDIT",evidence.fare_cents),
                                      ("PROCESSOR_RECEIVABLE","DEBIT",evidence.fare_cents)])
            self.assertEqual(c.execute("SELECT count(*) FROM capture_journal").fetchone()[0],1)
            self.assertEqual(c.execute("SELECT count(*) FROM audit_event WHERE kind='CAPTURE_RECORDED_TEST'").fetchone()[0],1)
            self.assertEqual(c.execute("SELECT count(*) FROM audit_event WHERE kind='COMPLETED_TEST'").fetchone()[0],1)
        import psycopg
        for sql in ("DELETE FROM capture_journal","DELETE FROM trip_completion","UPDATE trip_start SET fare_cents=1",
                    "UPDATE test_payment_authorization SET status='CAPTURE_REQUIRED'"):
            with self.assertRaises(psycopg.errors.CheckViolation):
                with self.db.transaction() as c:
                    c.execute(sql)
        api.logout(driver)
        self.assert_error("UNAUTHENTICATED",lambda:worker.complete_ride(driver,key,ride,5))

    def test_expired_authorization_does_not_block_completion(self):
        api,secret,rider,other,driver,d2,ride,vehicle,end,evidence=self.completion_fixture()
        with self.db.transaction() as c:
            c.execute("UPDATE test_payment_authorization SET valid_until=recorded_at+interval '1 microsecond'")
            c.execute("UPDATE driver SET eligible=false WHERE id=%s",(self.driver,))
            c.execute("UPDATE synthetic_vehicle SET ready=false WHERE id=%s",(vehicle,))
        done=api.complete_ride(driver,uid(),ride,5)
        self.assertEqual(done["payment_status"],"CAPTURE_EXCEPTION")
        self.assertEqual(done["status"],"COMPLETED_TEST")
        self.assert_error("CAPTURE_NOT_ALLOWED",lambda:TestCaptureEvidenceStore(self.connect,self.schema).record(ride,self.capture_evidence(evidence)))
        with self.db.transaction() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM capture_journal").fetchone()[0],0)
            self.assertEqual(c.execute("SELECT count(*) FROM active_driver_trip").fetchone()[0],0)

    def test_completion_capture_rollback_and_concurrent_commands(self):
        api,secret,rider,other,driver,d2,ride,vehicle,end,evidence=self.completion_fixture()
        worker=PostgresTripCompletion(self.connect,self.schema,pickup_key=secret)
        key=uid()
        before=self.counts()
        with self.db.transaction() as c:
            c.execute("""CREATE FUNCTION deny_completion_outbox() RETURNS trigger LANGUAGE plpgsql AS $$
                       BEGIN RAISE EXCEPTION 'test rollback'; END; $$""")
            c.execute("CREATE TRIGGER deny_outbox BEFORE INSERT ON outbox FOR EACH ROW EXECUTE FUNCTION deny_completion_outbox()")
        import psycopg
        with self.assertRaises(psycopg.errors.RaiseException):
            api.complete_ride(driver,key,ride,5)
        self.assertEqual(before,self.counts())
        with self.db.transaction() as c:
            self.assertEqual(c.execute("SELECT status FROM test_payment_authorization").fetchone()[0],"AUTHORIZED_TEST")
            self.assertEqual(c.execute("SELECT count(*) FROM active_driver_trip").fetchone()[0],1)
            self.assertEqual(c.execute("SELECT count(*) FROM trip_completion").fetchone()[0],0)
            c.execute("DROP TRIGGER deny_outbox ON outbox")
        a,b=self.parallel(lambda:api.complete_ride(driver,key,ride,5),lambda:worker.complete_ride(driver,uid(),ride,5))
        self.assertEqual(sum(isinstance(x,dict) for x in (a,b)),1)
        self.assertIn("NOT_FOUND",(a,b))
        self.assert_error("NOT_FOUND",lambda:api.cancel_assignment(rider,uid(),ride,6))
        capture=self.capture_evidence(evidence)
        pay=TestCaptureEvidenceStore(self.connect,self.schema)
        before=self.counts()
        with self.db.transaction() as c:
            c.execute("CREATE TRIGGER deny_outbox BEFORE INSERT ON outbox FOR EACH ROW EXECUTE FUNCTION deny_completion_outbox()")
        with self.assertRaises(psycopg.errors.RaiseException):
            pay.record(ride,capture)
        self.assertEqual(before,self.counts())
        with self.db.transaction() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM capture_journal").fetchone()[0],0)
            self.assertEqual(c.execute("SELECT status FROM test_payment_authorization").fetchone()[0],"CAPTURE_REQUIRED")
            c.execute("DROP TRIGGER deny_outbox ON outbox")
        self.assertEqual(pay.record(ride,capture)["payment_status"],"CAPTURED_TEST")

    def test_completed_driver_can_start_next_trip_and_capture_ref_cannot_be_reused(self):
        api,secret,rider,other,driver,d2,ride,vehicle,end,evidence=self.completion_fixture()
        api.complete_ride(driver,uid(),ride,5)
        pay=TestCaptureEvidenceStore(self.connect,self.schema)
        captured=self.capture_evidence(evidence)
        pay.record(ride,captured)
        start=datetime.now(timezone.utc)+timedelta(seconds=3)
        next_end=start+timedelta(minutes=10)
        next_ride,offer=self.ride_offer(rider=self.other,start=start,end=next_end)
        held=api.reserve(other,uid(),next_ride,1,offer)
        api.assign(driver,uid(),next_ride,2,vehicle)
        api.arrive(driver,uid(),next_ride,3)
        pin=api.issue_pickup_pin(other,uid(),next_ride,4)["pin"]
        next_evidence=TestAuthorizationEvidence(held["reservation_id"],uid(),held["fare_cents"],"USD",next_end+timedelta(minutes=5))
        TestPaymentEvidenceStore(self.connect,self.schema).record(next_ride,next_evidence)
        self.wait_pickup(start)
        self.assertEqual(api.start_ride(driver,uid(),next_ride,4,pin)["status"],"IN_PROGRESS_TEST")
        api.complete_ride(driver,uid(),next_ride,5)
        new_capture=self.capture_evidence(next_evidence)
        self.assert_error("CAPTURE_EVIDENCE_CONFLICT",lambda:pay.record(next_ride,replace(new_capture,capture_reference=captured.capture_reference)))
        pay.record(next_ride,new_capture)
        with self.db.transaction() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM trip_start").fetchone()[0],2)
            self.assertEqual(c.execute("SELECT count(*) FROM trip_completion").fetchone()[0],2)
            self.assertEqual(c.execute("SELECT count(*) FROM active_driver_trip").fetchone()[0],0)
            self.assertEqual(c.execute("SELECT count(*) FROM capture_journal").fetchone()[0],2)

    def test_upgrade_004_started_trip_backfill_and_complete(self):
        api,secret,rider,other,driver,d2,ride,vehicle,end,evidence=self.completion_fixture()
        schema="rg_test_"+uuid4().hex
        old=PostgresReservations(self.connect,schema)
        def cleanup():
            with old.transaction(setup=True) as c:
                c.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        self.addCleanup(cleanup)
        with tempfile.TemporaryDirectory() as folder:
            for migration in sorted(MIGRATIONS.glob("*.sql"))[:4]:
                shutil.copy(migration,Path(folder)/migration.name)
            old.migrate(Path(folder))
        # Snapshot actual started records from the current isolated test schema
        # into the old 004 inventory; no post-004 tables copied. Both schemas
        # are generated by this test. No real data or clock bypass.
        tables=("rider","driver","ride","invitation","offer","reservation","pilot_principal","pilot_session",
                "synthetic_vehicle","synthetic_assignment_snapshot","test_payment_authorization","pickup_pin",
                "trip_start","audit_event","outbox","command_receipt")
        with old.transaction(setup=True) as c:
            for table in tables:
                c.execute(f'INSERT INTO "{schema}"."{table}" SELECT * FROM "{self.schema}"."{table}"')
        old.migrate()
        with old.transaction() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM schema_migration").fetchone()[0],
                             len(list(MIGRATIONS.glob("*.sql"))))
            self.assertEqual(c.execute("SELECT count(*) FROM active_driver_trip").fetchone()[0],1)
            self.assertEqual(c.execute("SELECT count(*) FROM trip_start").fetchone()[0],1)
            self.assertEqual(c.execute("SELECT count(*) FROM trip_completion").fetchone()[0],0)
        upgraded=PostgresTripCompletion(self.connect,schema,pickup_key=secret)
        self.assertEqual(upgraded.complete_ride(driver,uid(),ride,5)["payment_status"],"CAPTURE_REQUIRED")
        with old.transaction() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM active_driver_trip").fetchone()[0],0)
            self.assertEqual(c.execute("SELECT count(*) FROM trip_start").fetchone()[0],1)


if __name__=="__main__":
    unittest.main()
