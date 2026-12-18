# SPDX-License-Identifier: AGPL-3.0-only
"""Real PostgreSQL tests, mandatory when RIDEGURU_REQUIRE_PG_TESTS=1."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import shutil
import tempfile
import threading
import unittest
from uuid import uuid4

from backend.postgres_reservations import (PostgresReservations, ReservationError,
                                           fingerprint, schema_name, instant, MIGRATIONS)

DSN = os.environ.get("RIDEGURU_TEST_PG_DSN")
REQUIRED = os.environ.get("RIDEGURU_REQUIRE_PG_TESTS") == "1"


def uid():
    return str(uuid4())


class PostgresBoundaryTests(unittest.TestCase):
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
        self.db.migrate()
        with self.db.transaction() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM schema_migration").fetchone()[0],1)
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"001_reservations.sql"
            shutil.copy(MIGRATIONS/p.name,p)
            p.write_text(p.read_text()+"\n-- changed\n")
            with self.assertRaisesRegex(RuntimeError,"checksum"):
                self.db.migrate(Path(d))
        self.db.migrate()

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


if __name__=="__main__":
    unittest.main()
