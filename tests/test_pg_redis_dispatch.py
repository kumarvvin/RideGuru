# SPDX-License-Identifier: AGPL-3.0-only
"""Combined disposable PostgreSQL + Redis/Valkey synthetic dispatch tests."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import os
import secrets
import threading
import time
import unittest
from uuid import uuid4

from backend.postgres_dispatch_presence import PostgresDispatchPresence
from backend.postgres_reservations import PostgresReservations, ReservationError
from backend.postgres_trip_completion import (PostgresTripCompletion, TestCaptureEvidence,
                                               TestCaptureEvidenceStore)
from backend.postgres_trip_start import TestAuthorizationEvidence, TestPaymentEvidenceStore
from backend.redis_geo_presence import RedisGeoPresence
from backend.local_routing import POINTS
import test_redis_geo_presence as geo_tests


DSN = os.environ.get("RIDEGURU_TEST_PG_DSN")
REQUIRED = any(os.environ.get(x) == "1" for x in
               ("RIDEGURU_REQUIRE_PG_TESTS", "RIDEGURU_REQUIRE_REDIS_TESTS"))


def uid():
    return str(uuid4())


class CountingClient:
    def __init__(self, client, connections):
        self.client, self.connections = client, connections
        self.calls = 0
        self.fail = False
        self.hook = None
        self.overlap = False

    def eval(self, *args):
        self.calls += 1
        if any(not c.closed and t == threading.get_ident() for t,c in self.connections):
            self.overlap = True
            raise RuntimeError("Redis inside database transaction")
        if self.fail:
            raise ConnectionError("Synthetic cache outage")
        result = self.client.eval(*args)
        if self.hook:
            hook, self.hook = self.hook, None
            hook()
        return result


@unittest.skipUnless(REQUIRED or (DSN and geo_tests.BIN), "Both isolated services required")
class CombinedDispatchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not DSN:
            raise RuntimeError("Combined test requires isolated PostgreSQL DSN")
        import psycopg
        from psycopg.conninfo import conninfo_to_dict
        d = conninfo_to_dict(DSN)
        if (d.get("dbname") != "rideguru_test" or d.get("host") not in ("127.0.0.1","localhost")
                or any(x in d for x in ("hostaddr","service","options"))):
            raise RuntimeError("Only isolated local rideguru_test allowed")
        geo_tests.GeoServiceTests.setUpClass.__func__(cls)

    def connect(self):
        import psycopg
        conn = psycopg.connect(DSN,connect_timeout=5)
        self.connections.append((threading.get_ident(),conn))
        return conn

    def setUp(self):
        self.connections = []
        self.schema = "rg_test_"+uuid4().hex
        self.db = PostgresReservations(self.connect,self.schema)
        self.addCleanup(self.drop_schema)
        self.db.migrate()
        self.geo = RedisGeoPresence(CountingClient(self.client,self.connections),scope=self.schema)
        self.cache = self.geo.client
        self.dispatch = PostgresDispatchPresence(self.connect,self.schema,self.geo)
        self.api = PostgresTripCompletion(self.connect,self.schema,pickup_key=secrets.token_bytes(32))
        self.rider,self.other,self.driver,self.driver2,self.vehicle,self.vehicle2 = (uid() for _ in range(6))
        now=datetime.now(timezone.utc)
        self.start=now+timedelta(hours=2)
        self.end=self.start+timedelta(hours=1)
        with self.db.transaction() as c:
            c.executemany("INSERT INTO rider(id) VALUES (%s)",[(self.rider,),(self.other,)])
            c.executemany("""INSERT INTO driver(id,eligible,verified_until,available_from,available_until,seat_capacity)
                         VALUES (%s,true,%s,%s,%s,4)""",
                         [(d,now+timedelta(days=1),now-timedelta(hours=1),now+timedelta(days=1))
                          for d in (self.driver,self.driver2)])
            c.executemany("INSERT INTO synthetic_vehicle VALUES (%s,%s,4,true,%s)",
                          [(v,d,now+timedelta(days=1)) for v,d in
                           ((self.vehicle,self.driver),(self.vehicle2,self.driver2))])
        self.tokens={}
        self.principals={}
        for name,role,actor in (("rider_one","passenger",self.rider),("rider_two","passenger",self.other),
                                ("driver_one","driver",self.driver),("driver_two","driver",self.driver2)):
            pw="synthetic-testing-passphrase"
            self.principals[actor]=self.api.provision_test_account(name,pw,role,actor)
            self.tokens[actor]=self.api.login(name,pw)["token"]

    def drop_schema(self):
        with self.db.transaction(setup=True) as c:
            c.execute(f'DROP SCHEMA IF EXISTS "{self.schema}" CASCADE')
        if hasattr(self,"geo"):
            self.client.delete(*self.geo.keys)

    def tearDown(self):
        self.assertFalse(self.cache.overlap,"Cache call while PostgreSQL connection open")

    def err(self, code, fn):
        with self.assertRaises(ReservationError) as exc:
            fn()
        self.assertEqual(exc.exception.code,code)

    def request(self, mode="NEARBY", start=None, actor=None):
        actor=actor or self.rider
        start=start or self.start
        token=self.tokens[actor]
        ride=self.api.request(token,uid(),start,start+timedelta(hours=1),2)["ride_id"]
        self.dispatch.set_pickup(token,ride,1,"IAH",mode)
        return ride

    def publish(self, driver=None, point="IAH"):
        driver=driver or self.driver
        token=self.tokens[driver]
        lease=self.dispatch.enable(token,consent_seconds=120,online_seconds=60)
        lat,lon=POINTS[point]
        obs=geo_tests.observation(driver,self.schema,lat=lat,lon=lon,offset=-.1)
        self.assertEqual(self.dispatch.publish(token,obs,epoch=lease["epoch"]),"UPDATED")
        return lease,obs

    def discover(self, ride, actor=None, version=1, **kw):
        return self.dispatch.discover(self.tokens[actor or self.rider],ride,version,**kw)

    def offer(self, ride, driver=None):
        return self.api.offer(self.tokens[driver or self.driver],uid(),ride,1,7500)["offer_id"]

    def invite_count(self, ride):
        with self.db.transaction() as c:
            return c.execute("SELECT count(*) FROM invitation WHERE ride_id=%s",(ride,)).fetchone()[0]

    def test_decline_keeps_provenance_and_does_not_consume_discovery_limit(self):
        ride=self.request()
        self.publish()
        self.assertEqual(self.discover(ride)["created"],1)
        token=self.tokens[self.driver]
        calls=self.cache.calls
        self.api.decline_invitation(token,uid(),ride,1)
        self.assertEqual(self.cache.calls,calls)
        self.publish(self.driver2,"IAH")
        self.assertEqual(self.discover(ride,limit=1)["created"],1)
        self.assertEqual(self.invite_count(ride),2)
        self.err("DISPATCH_STALE",lambda:self.offer(ride))
        self.assertIsInstance(self.offer(ride,self.driver2),str)
        with self.db.transaction() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM dispatch_invitation_provenance WHERE ride_id=%s",(ride,)).fetchone()[0],2)

    def test_driver_online_status_reads_only_own_current_epoch(self):
        token=self.tokens[self.driver]
        calls=self.cache.calls
        self.err("FORBIDDEN",lambda:self.dispatch.online_status(self.tokens[self.rider]))
        self.assertEqual(self.dispatch.online_status(token)["state"],"OFFLINE")
        self.assertEqual(self.cache.calls,calls)
        lease=self.dispatch.enable(token,consent_seconds=60,online_seconds=30)
        absent=self.dispatch.online_status(token)
        self.assertEqual((absent["state"],absent["publication"]),("ACTIVE_LEASE","UNKNOWN"))
        self.assertEqual(absent["online_until"],lease["online_until"])
        published,obs=self.publish()
        state=self.dispatch.online_status(token)
        self.assertEqual((state["state"],state["publication"]),("ACTIVE_LEASE","CONFIRMED"))
        self.assertLessEqual(state["published_until"],state["online_until"])
        self.assertNotIn("lat",state)
        self.assertNotIn("lon",state)
        other=self.dispatch.online_status(self.tokens[self.driver2])
        self.assertEqual(other["state"],"OFFLINE")
        self.cache.fail=True
        self.assertEqual(self.dispatch.online_status(token)["publication"],"UNKNOWN")
        self.cache.fail=False
        renewed=self.dispatch.enable(token,consent_seconds=60,online_seconds=30)
        self.assertGreater(renewed["epoch"],published["epoch"])
        self.assertEqual(self.dispatch.online_status(token)["publication"],"UNKNOWN")
        self.publish()
        self.cache.hook=lambda:self.dispatch.revoke(token)
        self.assertEqual(self.dispatch.online_status(token)["state"],"OFFLINE")
        self.publish()
        ride=self.request()
        self.discover(ride)
        held=self.api.reserve(self.tokens[self.rider],uid(),ride,1,self.offer(ride))
        calls=self.cache.calls
        self.assertEqual(self.dispatch.online_status(token)["state"],"BUSY")
        self.assertEqual(self.cache.calls,calls)
        self.api.release(token,uid(),ride,held["version"])
        with self.db.transaction() as c:
            c.execute("UPDATE synthetic_vehicle SET ready=false WHERE id=%s",(self.vehicle,))
        self.assertEqual(self.dispatch.online_status(token)["state"],"UNAVAILABLE")
        self.assertEqual(self.cache.calls,calls)

    def test_context_roles_and_geo_provenance(self):
        ride=self.request()
        self.err("NOT_FOUND",lambda:self.discover(ride,self.other))
        self.err("FORBIDDEN",lambda:self.discover(ride,self.driver))
        self.err("DISPATCH_CONTEXT_IMMUTABLE",lambda:self.dispatch.set_pickup(self.tokens[self.rider],ride,1,"Katy"))
        self.assertEqual(self.cache.calls,0)
        with self.assertRaises(ValueError):
            PostgresDispatchPresence(self.connect,self.schema,RedisGeoPresence(self.client,scope="rg_test_other"))
        lease,obs=self.publish()
        self.err("FORBIDDEN",lambda:self.dispatch.publish(self.tokens[self.driver2],obs,epoch=lease["epoch"]))
        self.publish(self.driver2,"Galveston")
        self.assertEqual(self.discover(ride),{"source":"REDIS_GEO","created":1,"truncated":False,"synthetic":True})
        self.assertEqual(self.discover(ride)["created"],0)
        with self.db.transaction() as c:
            source,epoch,driver=c.execute("SELECT source,discovery_epoch,driver_id FROM dispatch_invitation_provenance").fetchone()
            self.assertEqual((source,epoch,str(driver)),("REDIS_GEO",lease["epoch"],self.driver))

    def test_revocation_before_offer_and_hold(self):
        first=self.request()
        lease,obs=self.publish()
        self.assertEqual(self.discover(first)["created"],1)
        self.dispatch.revoke(self.tokens[self.driver])
        self.err("DISPATCH_STALE",lambda:self.offer(first))
        self.assertEqual(self.dispatch.publish(self.tokens[self.driver],obs,epoch=lease["epoch"]),"NOT_AUTHORIZED")
        second=self.request()
        self.publish()
        self.assertEqual(self.discover(second)["created"],1)
        offer=self.offer(second)
        self.cache.fail=True
        self.assertEqual(self.dispatch.revoke(self.tokens[self.driver])["cache_status"],"UNAVAILABLE")
        self.err("DISPATCH_STALE",lambda:self.api.reserve(self.tokens[self.rider],uid(),second,1,offer))
        self.cache.fail=False
        third=self.request()
        self.assertEqual(self.discover(third)["created"],0)  # stale cache can't resurrect consent

    def test_revoke_between_redis_and_database(self):
        ride=self.request()
        self.publish()
        self.cache.hook=lambda:self.dispatch.revoke(self.tokens[self.driver])
        self.assertEqual(self.discover(ride)["created"],0)
        self.assertEqual(self.invite_count(ride),0)

    def test_cache_loss_and_distinct_scheduled_fallback(self):
        self.publish()
        self.client.delete(*self.geo.keys)
        near=self.request()
        self.assertEqual(self.discover(near)["created"],0)
        self.cache.fail=True
        self.assertEqual(self.discover(near)["source"],"REDIS_UNAVAILABLE")
        scheduled=self.request("SCHEDULED")
        self.assertEqual(self.discover(scheduled,limit=1),
                         {"source":"SCHEDULED_DB","created":1,"truncated":True,"synthetic":True})
        short=self.request("SCHEDULED",datetime.now(timezone.utc)+timedelta(minutes=30))
        self.assertEqual(self.discover(short)["created"],0)
        with self.db.transaction() as c:
            self.assertEqual(c.execute("SELECT source,discovery_epoch FROM dispatch_invitation_provenance").fetchall(),
                             [("SCHEDULED_DB",None)])

    def test_driver_eligibility_and_invitation_bypass(self):
        import psycopg
        ride=self.request()
        self.publish()
        self.publish(self.driver2)
        with self.db.transaction() as c:
            c.execute("UPDATE synthetic_vehicle SET ready=false WHERE id=%s",(self.vehicle,))
            c.execute("UPDATE driver SET eligible=false WHERE id=%s",(self.driver2,))
        self.assertEqual(self.discover(ride)["created"],0)
        with self.assertRaises(psycopg.Error) as exc:
            with self.db.transaction() as c:
                c.execute("""INSERT INTO invitation VALUES (%s,%s,%s,clock_timestamp()+interval '1 minute')""",
                          (ride,1,self.driver))
        self.assertEqual(exc.exception.sqlstate,"RG001")

    def _install_test_compliance(self):
        # Disposable-schema stand-in for #191's future predicate. The legacy
        # trigger deliberately raises P0001, as in the cross-module review.
        with self.db.transaction() as c:
            c.execute("CREATE TABLE test_dispatch_block(driver_id uuid NOT NULL, vehicle_id uuid)")
            c.execute("""CREATE OR REPLACE FUNCTION driver_dispatch_blocked(did uuid,vid uuid)
                RETURNS boolean LANGUAGE sql VOLATILE AS $$
                    SELECT EXISTS (SELECT 1 FROM test_dispatch_block b WHERE b.driver_id=did
                        AND (b.vehicle_id IS NULL OR b.vehicle_id=vid))
                $$""")
            c.execute("""CREATE FUNCTION test_compliance_invitation() RETURNS trigger
                LANGUAGE plpgsql AS $$
                BEGIN
                    IF driver_dispatch_blocked(NEW.driver_id,NULL::uuid) THEN
                        RAISE EXCEPTION 'COMPLIANCE_HOLD';
                    END IF;
                    RETURN NEW;
                END;
                $$""")
            c.execute("""CREATE TRIGGER test_compliance_hold_invitation BEFORE INSERT ON invitation
                FOR EACH ROW EXECUTE FUNCTION test_compliance_invitation()""")

    def _block(self, driver, vehicle=None):
        with self.db.transaction() as c:
            c.execute("SELECT id FROM driver WHERE id=%s FOR UPDATE",(driver,))
            c.execute("INSERT INTO test_dispatch_block VALUES (%s,%s)",(driver,vehicle))

    def _invited_drivers(self, ride):
        with self.db.transaction() as c:
            return {str(x[0]) for x in c.execute(
                "SELECT driver_id FROM invitation WHERE ride_id=%s",(ride,)).fetchall()}

    def test_driver_compliance_hold_does_not_poison_discovery(self):
        self._install_test_compliance()
        lease,obs=self.publish()
        self.publish(self.driver2)
        prior=self.request()
        self.assertEqual(self.discover(prior)["created"],2)
        prior_offer=self.offer(prior)
        ride=self.request()
        # Hold placement after Redis responds must still be seen in the final
        # locked database check, even though the old cache epoch survives.
        self.cache.hook=lambda:self._block(self.driver)
        self.assertEqual(self.discover(ride)["created"],1)
        self.assertEqual(self._invited_drivers(ride),{self.driver2})
        token=self.tokens[self.driver]
        self.err("DRIVER_INELIGIBLE",lambda:self.dispatch.enable(token,consent_seconds=60,online_seconds=30))
        self.assertEqual(self.dispatch.publish(token,obs,epoch=lease["epoch"]),"NOT_AUTHORIZED")
        self.err("DISPATCH_STALE",lambda:self.api.reserve(self.tokens[self.rider],uid(),prior,1,prior_offer))
        # A later snapshot excludes the held driver even with the cached epoch.
        later=self.request()
        self.assertEqual(self.discover(later)["created"],1)
        self.assertEqual(self._invited_drivers(later),{self.driver2})
        self.cache.fail=True
        scheduled=self.request("SCHEDULED")
        self.assertEqual(self.discover(scheduled)["created"],1)
        self.assertEqual(self._invited_drivers(scheduled),{self.driver2})

    def test_vehicle_hold_allows_only_unblocked_capable_vehicle(self):
        self._install_test_compliance()
        self.publish()
        self.publish(self.driver2)
        prior=self.request()
        self.assertEqual(self.discover(prior)["created"],2)
        self._block(self.driver,self.vehicle)
        self.err("DISPATCH_STALE",lambda:self.offer(prior))
        self.err("DRIVER_INELIGIBLE",lambda:self.dispatch.enable(
            self.tokens[self.driver],consent_seconds=60,online_seconds=30))
        ride=self.request()
        self.assertEqual(self.discover(ride)["created"],1)
        self.assertEqual(self._invited_drivers(ride),{self.driver2})
        with self.db.transaction() as c:
            c.execute("INSERT INTO synthetic_vehicle VALUES (%s,%s,4,true,%s)",
                      (uid(),self.driver,self.end+timedelta(days=1)))
        self.publish()
        later=self.request()
        self.assertEqual(self.discover(later)["created"],2)
        self.assertEqual(self._invited_drivers(later),{self.driver,self.driver2})

    def test_candidate_rejection_savepoint_and_unexpected_error_rollback(self):
        import psycopg
        self.publish()
        self.publish(self.driver2)
        first,last=sorted((self.driver,self.driver2))
        with self.db.transaction() as c:
            c.execute("CREATE TABLE test_dispatch_rejection(driver_id uuid, error_code text)")
            c.execute("INSERT INTO test_dispatch_rejection VALUES (%s,'RG001')",(first,))
            c.execute("""CREATE FUNCTION test_invitation_rejection() RETURNS trigger
                LANGUAGE plpgsql AS $$
                DECLARE rejection text;
                BEGIN
                    SELECT error_code INTO rejection FROM test_dispatch_rejection
                        WHERE driver_id=NEW.driver_id;
                    IF FOUND THEN
                        RAISE EXCEPTION 'Test invitation rejection' USING ERRCODE=rejection;
                    END IF;
                    RETURN NEW;
                END;
                $$""")
            c.execute("""CREATE TRIGGER test_invitation_rejection BEFORE INSERT ON invitation
                FOR EACH ROW EXECUTE FUNCTION test_invitation_rejection()""")
        ride=self.request()
        self.assertEqual(self.discover(ride)["created"],1)
        self.assertEqual(self._invited_drivers(ride),{last})
        with self.db.transaction() as c:
            self.assertEqual([str(x[0]) for x in c.execute(
                "SELECT driver_id FROM dispatch_invitation_provenance WHERE ride_id=%s",(ride,)).fetchall()],[last])
            c.execute("UPDATE test_dispatch_rejection SET driver_id=%s,error_code='P0001'",(last,))
        other=self.request()
        # First candidate succeeds, second hits an unexpected DB exception.
        # Neither invitation nor provenance may commit under those conditions.
        with self.assertRaises(psycopg.Error) as exc:
            self.discover(other)
        self.assertEqual(exc.exception.sqlstate,"P0001")
        self.assertEqual(self.invite_count(other),0)
        with self.db.transaction() as c:
            self.assertEqual(c.execute(
                "SELECT count(*) FROM dispatch_invitation_provenance WHERE ride_id=%s",(other,)).fetchone()[0],0)

    def _install_test_business_contract(self):
        # This is a real PostgreSQL contract fixture, not #189's actual
        # customer/settings migration. Still run full #189/#191 integration.
        with self.db.transaction() as c:
            c.execute("CREATE TABLE IF NOT EXISTS driver_business(driver_id uuid)")
            c.execute("CREATE TABLE IF NOT EXISTS ride_driver_preference(ride_id uuid)")
            c.execute("CREATE TABLE test_business_block(ride_id uuid, driver_id uuid)")
            c.execute("""CREATE OR REPLACE FUNCTION ride_driver_dispatch_blocked(rid uuid,did uuid)
                RETURNS boolean LANGUAGE sql VOLATILE AS $$
                    SELECT EXISTS (SELECT 1 FROM test_business_block b WHERE b.ride_id=rid AND b.driver_id=did)
                $$""")
            # Fixture for the locked contract only: real 011 lock semantics
            # are tested separately by test_pg_redis_business_locks.
            c.execute("""CREATE OR REPLACE FUNCTION ride_driver_dispatch_reason_locked(rid uuid,did uuid)
                RETURNS text LANGUAGE sql VOLATILE AS $$
                    SELECT CASE WHEN ride_driver_dispatch_blocked(rid,did) IS FALSE
                                THEN NULL::text ELSE 'PREFERRED_DRIVER' END
                $$""")

    def _business_block(self, ride, driver):
        with self.db.transaction() as c:
            c.execute("SELECT id FROM ride WHERE id=%s FOR UPDATE",(ride,))
            c.execute("SELECT id FROM driver WHERE id=%s FOR UPDATE",(driver,))
            c.execute("INSERT INTO test_business_block VALUES (%s,%s)",(ride,driver))

    def test_business_selection_before_output_limit_and_after_cache_lookup(self):
        self._install_test_business_contract()
        self.publish(self.driver)
        self.publish(self.driver2,"Downtown")
        # Four closer observations hide the further eligible driver from a
        # naive limit=1 (4-row raw GEO fetch). No client-supplied identity.
        extras=[]
        for index in range(3):
            driver,vehicle=uid(),uid()
            extras.append(driver)
            now=datetime.now(timezone.utc)
            with self.db.transaction() as c:
                c.execute("""INSERT INTO driver(id,eligible,verified_until,available_from,available_until,seat_capacity)
                    VALUES (%s,true,%s,%s,%s,4)""",(driver,self.end+timedelta(days=1),now-timedelta(hours=1),self.end+timedelta(days=1)))
                c.execute("INSERT INTO synthetic_vehicle VALUES (%s,%s,4,true,%s)",
                          (vehicle,driver,self.end+timedelta(days=1)))
            name=f"extra_driver_{index}"
            self.api.provision_test_account(name,"synthetic-testing-passphrase","driver",driver)
            self.tokens[driver]=self.api.login(name,"synthetic-testing-passphrase")["token"]
            self.publish(driver)
        ride=self.request()
        for driver in [self.driver,*extras]:
            self._business_block(ride,driver)
        self.assertEqual(self.discover(ride,limit=1)["created"],1)
        self.assertEqual(self._invited_drivers(ride),{self.driver2})
        # A ride-scoped rule must not globally clear any driver's consent.
        next_ride=self.request()
        self.cache.hook=lambda:self._business_block(next_ride,self.driver2)
        self.assertEqual(self.discover(next_ride)["created"],4)
        self.assertEqual(self._invited_drivers(next_ride),{self.driver,*extras})
        # Scheduled fallback must filter before the SQL LIMIT.
        self.cache.fail=True
        scheduled=self.request("SCHEDULED")
        for driver in [self.driver,*extras]:
            self._business_block(scheduled,driver)
        self.assertEqual(self.discover(scheduled,limit=1)["created"],1)
        self.assertEqual(self._invited_drivers(scheduled),{self.driver2})

    def test_missing_or_null_business_authority_fails_closed(self):
        self._install_test_business_contract()
        self.publish()
        ride=self.request()
        with self.db.transaction() as c:
            c.execute("""ALTER FUNCTION ride_driver_dispatch_blocked(uuid,uuid)
                          RENAME TO test_hidden_business_predicate""")
        calls=self.cache.calls
        self.err("DISPATCH_UNAVAILABLE",lambda:self.discover(ride))
        self.assertEqual(self.cache.calls,calls)
        self.assertEqual(self.invite_count(ride),0)
        with self.db.transaction() as c:
            c.execute("""ALTER FUNCTION test_hidden_business_predicate(uuid,uuid)
                          RENAME TO ride_driver_dispatch_blocked""")
            c.execute("""ALTER FUNCTION ride_driver_dispatch_reason_locked(uuid,uuid)
                          RENAME TO test_hidden_locked_predicate""")
        self.err("DISPATCH_UNAVAILABLE",lambda:self.discover(ride))
        self.assertEqual(self.cache.calls,calls)
        self.assertEqual(self.invite_count(ride),0)
        with self.db.transaction() as c:
            c.execute("""ALTER FUNCTION test_hidden_locked_predicate(uuid,uuid)
                          RENAME TO ride_driver_dispatch_reason_locked""")
            c.execute("""CREATE OR REPLACE FUNCTION ride_driver_dispatch_blocked(rid uuid,did uuid)
                RETURNS boolean LANGUAGE sql VOLATILE AS $$ SELECT NULL::boolean $$""")
        self.assertEqual(self.discover(ride)["created"],0)
        self.assertEqual(self.invite_count(ride),0)

    def test_business_rejection_savepoint_and_receipt_errors(self):
        import psycopg
        self.publish()
        self.publish(self.driver2)
        first,last=sorted((self.driver,self.driver2))
        with self.db.transaction() as c:
            c.execute("CREATE TABLE test_business_rejection(driver_id uuid, reason text)")
            c.execute("INSERT INTO test_business_rejection VALUES (%s,'PREFERRED_DRIVER')",(first,))
            c.execute("""CREATE FUNCTION test_ride_business_rejection() RETURNS trigger
                LANGUAGE plpgsql AS $$
                DECLARE rejection text;
                BEGIN
                    SELECT reason INTO rejection FROM test_business_rejection WHERE driver_id=NEW.driver_id;
                    IF FOUND THEN
                        RAISE EXCEPTION '%' , rejection USING ERRCODE='RGB01';
                    END IF;
                    RETURN NEW;
                END;
                $$""")
            for table in ("invitation","offer","reservation"):
                c.execute(f"""CREATE TRIGGER test_ride_business_rejection BEFORE INSERT ON {table}
                    FOR EACH ROW EXECUTE FUNCTION test_ride_business_rejection()""")
        ride=self.request()
        self.assertEqual(self.discover(ride)["created"],1)
        self.assertEqual(self._invited_drivers(ride),{last})
        with self.db.transaction() as c:
            self.assertEqual([str(x[0]) for x in c.execute(
                "SELECT driver_id FROM dispatch_invitation_provenance WHERE ride_id=%s",(ride,)).fetchall()],[last])
            c.execute("UPDATE test_business_rejection SET driver_id=%s,reason='unrecognized'",(last,))
        other=self.request()
        with self.assertRaises(psycopg.Error) as exc:
            self.discover(other)
        self.assertEqual(exc.exception.sqlstate,"RGB01")
        self.assertEqual(self.invite_count(other),0)
        with self.db.transaction() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM dispatch_invitation_provenance WHERE ride_id=%s",
                                       (other,)).fetchone()[0],0)
            c.execute("UPDATE test_business_rejection SET reason='OWN_CUSTOMERS_ONLY'")
        key=uid()
        self.err("OWN_CUSTOMERS_ONLY",lambda:self.api.offer(self.tokens[last],key,ride,1,7500))
        with self.db.transaction() as c:
            c.execute("DELETE FROM test_business_rejection")
        offer=self.api.offer(self.tokens[last],key,ride,1,7500)["offer_id"]
        with self.db.transaction() as c:
            c.execute("INSERT INTO test_business_rejection VALUES (%s,'BUFFER')",(last,))
        hold_key=uid()
        self.err("BUFFER",lambda:self.api.reserve(self.tokens[self.rider],hold_key,ride,1,offer))
        with self.db.transaction() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM reservation").fetchone()[0],0)
            c.execute("DELETE FROM test_business_rejection")
        self.assertEqual(self.api.reserve(self.tokens[self.rider],hold_key,ride,1,offer)["status"],"RESERVED_TEST")

    def test_concurrent_discover_and_hold_authority(self):
        a,b=self.request(),self.request(actor=self.other)
        self.publish()
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(lambda _:self.discover(a),range(2)))
        self.assertEqual(sum(x["created"] for x in results),1)
        self.assertEqual(self.discover(b,self.other)["created"],1)
        oa,ob=self.offer(a),self.offer(b)
        def reserve(args):
            actor,ride,offer=args
            try:
                return self.api.reserve(self.tokens[actor],uid(),ride,1,offer)["status"]
            except ReservationError as exc:
                return exc.code
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes=list(pool.map(reserve,((self.rider,a,oa),(self.other,b,ob))))
        self.assertEqual(outcomes.count("RESERVED_TEST"),1)
        with self.db.transaction() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM reservation WHERE status='HELD_TEST'").fetchone()[0],1)
            self.assertIsNone(c.execute("SELECT consent_until FROM driver_discovery").fetchone()[0])

    def test_leases_stale_observations_and_safe_reentry(self):
        token=self.tokens[self.driver]
        lease,obs=self.publish()
        self.assertEqual(self.dispatch.publish(token,obs,epoch=lease["epoch"]),"STALE")
        self.err("STALE_RIDE",lambda:self.discover(self.request(),version=2))
        # Expire authority without waiting a minute; an already cached member
        # is now insufficient even though its Redis lease is still fresh.
        with self.db.transaction() as c:
            c.execute("UPDATE driver_discovery SET online_until=clock_timestamp()-interval '1 second'")
        self.assertEqual(self.discover(self.request())["created"],0)
        self.assertEqual(self.dispatch.publish(token,obs,epoch=lease["epoch"]),"NOT_AUTHORIZED")
        renewed,fresh=self.publish()
        self.assertGreater(renewed["epoch"],lease["epoch"])
        self.assertEqual(self.dispatch.publish(token,obs,epoch=lease["epoch"]),"NOT_AUTHORIZED")
        ride=self.request()
        self.assertEqual(self.discover(ride)["created"],1)
        held=self.api.reserve(self.tokens[self.rider],uid(),ride,1,self.offer(ride))
        self.assertEqual(self.dispatch.publish(token,fresh,epoch=renewed["epoch"]),"NOT_AUTHORIZED")
        self.err("DRIVER_INELIGIBLE",lambda:self.dispatch.enable(token,consent_seconds=60,online_seconds=30))
        self.api.release(token,uid(),ride,held["version"])
        self.assertEqual(self.discover(ride,version=3)["created"],0)
        self.publish()
        self.assertEqual(self.discover(ride,version=3)["created"],1)

    def test_cache_replacement_and_disabled_principal(self):
        ride=self.request()
        lease,obs=self.publish()
        # A second disposable server represents loss/replacement of the first
        # nonpersistent cache. Use exactly the same authoritative PG schema.
        class FreshServer:
            addClassCleanup=staticmethod(self.addCleanup)
        geo_tests.GeoServiceTests.setUpClass.__func__(FreshServer)
        new_cache=CountingClient(FreshServer.client,self.connections)
        new_geo=RedisGeoPresence(new_cache,scope=self.schema)
        fresh=PostgresDispatchPresence(self.connect,self.schema,new_geo)
        self.assertEqual(fresh.discover(self.tokens[self.rider],ride,1)["created"],0)
        self.assertEqual(fresh.publish(self.tokens[self.driver],obs,epoch=lease["epoch"]),"UPDATED")
        with self.db.transaction() as c:
            c.execute("UPDATE pilot_principal SET disabled=true WHERE id=%s",(self.principals[self.driver],))
            c.execute("UPDATE synthetic_vehicle SET seat_capacity=1 WHERE id=%s",(self.vehicle2,))
        self.assertEqual(fresh.discover(self.tokens[self.rider],ride,1)["created"],0)
        self.assertFalse(new_cache.overlap)

    def test_cancellation_and_pg_outage_never_authorize_dispatch(self):
        import psycopg
        ride=self.request()
        self.publish()
        self.cache.hook=lambda:self.api.cancel(self.tokens[self.rider],uid(),ride,1)
        self.err("STALE_RIDE",lambda:self.discover(ride))
        self.assertEqual(self.invite_count(ride),0)
        calls=self.cache.calls
        self.assertEqual(self.discover(ride,version=2)["source"],"PHASE_SKIPPED")
        self.assertEqual(self.cache.calls,calls)
        def down():
            raise psycopg.OperationalError("Synthetic database outage")
        offline=PostgresDispatchPresence(down,self.schema,self.geo)
        self.err("DISPATCH_UNAVAILABLE",lambda:offline.discover(self.tokens[self.rider],ride,2))
        self.assertEqual(self.cache.calls,calls)

    def test_full_trip_and_capture_without_cache_after_hold(self):
        start=datetime.now(timezone.utc)+timedelta(seconds=5)
        end=start+timedelta(hours=1)
        ride=self.request(start=start)
        self.publish()
        self.assertEqual(self.discover(ride)["created"],1)
        offer=self.offer(ride)
        held=self.api.reserve(self.tokens[self.rider],uid(),ride,1,offer)
        calls=self.cache.calls
        self.cache.fail=True
        self.assertEqual(self.discover(ride,version=2)["source"],"PHASE_SKIPPED")
        self.api.assign(self.tokens[self.driver],uid(),ride,2,self.vehicle)
        self.api.arrive(self.tokens[self.driver],uid(),ride,3)
        self.assertEqual(self.discover(ride,version=4)["source"],"PHASE_SKIPPED")
        pin=self.api.issue_pickup_pin(self.tokens[self.rider],uid(),ride,4)["pin"]
        evidence=TestAuthorizationEvidence(held["reservation_id"],uid(),held["fare_cents"],"USD",end+timedelta(hours=1))
        TestPaymentEvidenceStore(self.connect,self.schema).record(ride,evidence)
        time.sleep(max(0,(start-datetime.now(timezone.utc)).total_seconds())+.08)
        self.api.start_ride(self.tokens[self.driver],uid(),ride,4,pin)
        self.assertEqual(self.discover(ride,version=5)["source"],"PHASE_SKIPPED")
        self.api.complete_ride(self.tokens[self.driver],uid(),ride,5)
        with self.db.transaction() as c:
            now=c.execute("SELECT clock_timestamp()").fetchone()[0]
        capture=TestCaptureEvidence(evidence.reservation_id,evidence.provider_reference,uid(),evidence.fare_cents,"USD",now)
        TestCaptureEvidenceStore(self.connect,self.schema).record(ride,capture)
        self.assertEqual(self.discover(ride,version=6)["source"],"PHASE_SKIPPED")
        self.assertEqual(self.cache.calls,calls)
        with self.db.transaction() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM capture_journal").fetchone()[0],1)
            self.assertEqual(c.execute("SELECT side,cents FROM capture_journal_entry ORDER BY side").fetchall(),
                             [("CREDIT",7500),("DEBIT",7500)])
