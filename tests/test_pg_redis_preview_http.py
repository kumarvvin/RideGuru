# SPDX-License-Identifier: AGPL-3.0-only
"""Disposable PostgreSQL/Redis composition and actual protected staging HTTP tests."""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
from http.client import HTTPConnection
from threading import Thread, Barrier
from concurrent.futures import ThreadPoolExecutor
import secrets
import unittest
import time
from unittest.mock import patch

import test_pg_redis_dispatch as dispatch
from backend.postgres_protected_preview import (STAFF_FIXTURE_ROLES, PostgresProtectedPreview, PreviewStartupError,
                                                open_preview_runtime, _pg_parameters)
from staging import Config, StagingServer
from backend.redis_geo_presence import RedisGeoPresence
from test_postgres_preview_contract import preview_env
from backend.postgres_reservations import ReservationError

uid = dispatch.uid


class PreviewCompositionTests(dispatch.CombinedDispatchTests):
    def test_session_bound_request_to_hold_and_no_cache_after_hold(self):
        preview = PostgresProtectedPreview(self.connect, self.schema, self.geo,
                                           pickup_key=secrets.token_bytes(32))
        run = preview.execute
        rider = self.tokens[self.rider]
        driver = self.tokens[self.driver]
        other = self.tokens[self.other]
        request = {"key":uid(),"start":self.start.isoformat(),"end":self.end.isoformat(),"seats":2}
        made = run("request", request, token=rider)
        ride = made["ride_id"]
        self.assertEqual(run("request",request,token=rider),made)
        ctx = {"ride_id":ride,"version":1}
        run("set_pickup",{**ctx,"pickup":"IAH","mode":"NEARBY"},token=rider)
        self.err("NOT_FOUND",lambda:run("passenger_ride",{"ride_id":ride},token=other))
        self.err("FORBIDDEN",lambda:run("driver_invitations",{},token=rider))
        self.err("FORBIDDEN",lambda:run("request",{**request,"key":uid()},token=driver))
        lease = run("enable",{"consent_seconds":120,"online_seconds":60},token=driver)
        self.assertEqual(run("publish_catalog",{"location":"IAH","epoch":lease["epoch"]},token=driver)["cache_status"],"UPDATED")
        self.assertEqual(run("discover",{**ctx,"limit":1},token=rider)["created"],1)
        invites = run("driver_invitations",{},token=driver)["invitations"]
        self.assertEqual([x["ride_id"] for x in invites],[ride])
        self.assertEqual(run("driver_invitations",{},token=self.tokens[self.driver2])["invitations"],[])
        self.err("NOT_FOUND",lambda:run("driver_ride",{"ride_id":ride},token=self.tokens[self.driver2]))
        self.assertEqual(run("driver_ride",{"ride_id":ride},token=driver)["status"],"REQUESTED")
        o = run("offer",{**ctx,"key":uid(),"fare_cents":7500},token=driver)
        view = run("passenger_ride",{"ride_id":ride},token=rider)
        self.assertEqual([x["offer_id"] for x in view["offers"]],[o["offer_id"]])
        json.dumps(view)  # transport-ready timestamps, no raw database values.
        held = run("reserve",{**ctx,"key":uid(),"offer_id":o["offer_id"]},token=rider)
        self.assertEqual(held["status"],"RESERVED_TEST")
        self.assertEqual(run("driver_invitations",{},token=driver)["invitations"],[])
        self.assertEqual(run("driver_ride",{"ride_id":ride},token=driver)["status"],"RESERVED_TEST")
        calls = self.cache.calls
        self.cache.fail = True
        self.assertEqual(run("discover",{"ride_id":ride,"version":2,"limit":1},token=rider)["source"],
                         "PHASE_SKIPPED")
        vehicles = run("driver_vehicles",{},token=driver)["vehicles"]
        self.assertEqual([v["vehicle_id"] for v in vehicles],[self.vehicle])
        run("assign",{"ride_id":ride,"version":2,"vehicle_id":self.vehicle,"key":uid()},token=driver)
        self.assertEqual(self.cache.calls,calls)
        self.assertEqual(run("passenger_ride",{"ride_id":ride},token=rider)["status"],"ASSIGNED_TEST")
        with self.db.transaction() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM reservation WHERE ride_id=%s AND status='HELD_TEST'",(ride,)).fetchone()[0],1)
            self.assertEqual(c.execute("SELECT count(*) FROM dispatch_invitation_provenance WHERE ride_id=%s",(ride,)).fetchone()[0],1)

    def test_driver_current_rides_recovers_own_offer_and_hold_only(self):
        preview=PostgresProtectedPreview(self.connect,self.schema,self.geo,pickup_key=secrets.token_bytes(32))
        driver,other_driver=self.tokens[self.driver],self.tokens[self.driver2]
        rider=self.tokens[self.rider]
        run=preview.execute
        def current(token=driver,limit=32):
            return run("driver_current_rides",{"limit":limit},token=token)
        def detail(ride,token=driver):
            return run("driver_ride",{"ride_id":ride},token=token)
        self.err("FORBIDDEN",lambda:current(rider))
        self.assertEqual(current()["rides"],[])
        self.publish(self.driver)
        self.publish(self.driver2)
        one,two=self.request(),self.request()
        for ride in (one,two):
            self.assertEqual(self.discover(ride,limit=2)["created"],2)
        self.assertIsNone(detail(one)["fare_cents"])
        self.assertIsNone(detail(one)["currency"])
        first=run("offer",{"ride_id":one,"version":1,"key":uid(),"fare_cents":7610},token=driver)
        run("offer",{"ride_id":one,"version":1,"key":uid(),"fare_cents":8120},token=other_driver)
        run("offer",{"ride_id":two,"version":1,"key":uid(),"fare_cents":9230},token=driver)
        self.assertEqual(detail(one)["fare_cents"],7610)
        self.assertEqual(detail(one,other_driver)["fare_cents"],8120)
        self.assertIsNone(detail(two,other_driver)["fare_cents"])
        self.assertEqual({x["ride_id"]:x["fare_cents"] for x in current()["rides"]},
                         {one:7610,two:9230})
        self.assertEqual(len(current(limit=1)["rides"]),1)
        self.assertTrue(current(limit=1)["truncated"])
        held=run("reserve",{"ride_id":one,"version":1,"key":uid(),"offer_id":first["offer_id"]},token=rider)
        self.assertEqual(held["status"],"RESERVED_TEST")
        self.assertEqual(current(other_driver)["rides"],[])
        self.err("NOT_FOUND",lambda:detail(one,other_driver))
        # Re-login rotates the session; a fresh adapter sees the same active
        # authoritative rows, never a page-local remembered ride list.
        driver_new=preview.execute("login",{"username":"driver_one","password":"synthetic-testing-passphrase"})["token"]
        self.err("UNAUTHENTICATED",lambda:current(driver))
        preview=PostgresProtectedPreview(self.connect,self.schema,self.geo,pickup_key=secrets.token_bytes(32))
        run=preview.execute
        calls=self.cache.calls
        self.cache.fail=True
        rows=current(driver_new,limit=1)
        self.assertTrue(rows["truncated"])
        self.assertEqual([(x["ride_id"],x["status"],x["fare_cents"],x["currency"]) for x in rows["rides"]],
                         [(one,"RESERVED_TEST",7610,"USD")])
        self.assertEqual(set(rows["rides"][0]),{"ride_id","status","version","start","end","seats",
                                                "pickup","fare_cents","currency","synthetic","dropoff","readiness",
                                                "readiness_updated_at","navigation_target","contact_alias"})
        self.assertEqual(detail(one,driver_new)["fare_cents"],7610)
        run("release",{"ride_id":one,"version":2,"key":uid()},token=driver_new)
        self.err("NOT_FOUND",lambda:detail(one,driver_new))
        self.assertEqual([x["ride_id"] for x in current(driver_new)["rides"]],[two])
        # Offer expiry removes the ride without exposing a competitor's fare.
        with self.db.transaction() as c:
            c.execute("UPDATE offer SET expires_at=clock_timestamp()-interval '1 second' WHERE ride_id=%s",(two,))
        self.assertEqual(current(driver_new)["rides"],[])
        self.assertIsNone(detail(two,driver_new)["fare_cents"])
        self.assertEqual(self.cache.calls,calls)

    def test_fixture_itinerary_readiness_reassignment_and_race(self):
        import psycopg
        preview=PostgresProtectedPreview(self.connect,self.schema,self.geo,pickup_key=secrets.token_bytes(32))
        run=preview.execute
        rider,other,driver,driver2=[self.tokens[x] for x in (self.rider,self.other,self.driver,self.driver2)]
        ride=self.request()
        view=lambda token:run("driver_ride",{"ride_id":ride},token=token)
        owned=lambda:run("passenger_ride",{"ride_id":ride},token=rider)
        def cmd(action,token,version,**fields):
            return run(action,{"ride_id":ride,"version":version,"key":uid(),**fields},token=token)
        self.assertIsNone(owned()["dropoff"])
        self.assertTrue(owned()["dropoff_editable"])
        fields={"ride_id":ride,"version":1,"key":uid(),"dropoff":"Katy"}
        self.err("FORBIDDEN",lambda:run("set_dropoff",fields,token=driver))
        self.err("NOT_FOUND",lambda:run("set_dropoff",fields,token=other))
        self.err("STALE_RIDE",lambda:cmd("set_dropoff",rider,2,dropoff="Katy"))
        saved=run("set_dropoff",fields,token=rider)
        self.assertEqual(run("set_dropoff",fields,token=rider),saved)
        self.err("IDEMPOTENCY_MISMATCH",lambda:run("set_dropoff",{**fields,"dropoff":"HOU"},token=rider))
        self.err("DISPATCH_STALE",lambda:cmd("set_dropoff",rider,1,dropoff="HOU"))
        self.err("STALE_RIDE",lambda:cmd("set_readiness",rider,1,state="COMING_OUT"))
        self.publish(self.driver); self.publish(self.driver2)
        self.assertEqual(self.discover(ride,limit=2)["created"],2)
        self.assertFalse(owned()["dropoff_editable"])
        for token in (driver,driver2):
            self.assertEqual(run("driver_invitations",{},token=token)["invitations"][0]["dropoff"],"Katy")
            self.assertEqual(view(token)["dropoff"],"Katy")
            self.assertIsNone(view(token)["contact_alias"])
            self.assertIsNone(view(token)["navigation_target"])
        with self.assertRaises(psycopg.Error),self.db.transaction() as c:
            c.execute("UPDATE fixture_ride_itinerary SET dropoff_catalog='HOU' WHERE ride_id=%s",(ride,))
        legacy=self.request()
        self.assertEqual(self.discover(legacy,limit=2)["created"],2)
        self.err("DISPATCH_STALE",lambda:run("set_dropoff",{"ride_id":legacy,"version":1,"key":uid(),"dropoff":"HOU"},token=rider))
        self.assertIsNone(run("driver_ride",{"ride_id":legacy},token=driver)["dropoff"])
        offer=cmd("offer",driver,1,fare_cents=7500)
        held=cmd("reserve",rider,1,offer_id=offer["offer_id"])
        self.assertIsNone(view(driver)["contact_alias"])
        self.err("STALE_RIDE",lambda:cmd("set_readiness",rider,2,state="AT_CAR"))
        cmd("assign",driver,2,vehicle_id=self.vehicle)
        self.assertEqual(view(driver)["navigation_target"],{"kind":"PICKUP","catalog":"IAH"})
        self.assertEqual(view(driver)["readiness"],"UNKNOWN")
        self.assertTrue(view(driver)["contact_alias"])
        self.err("NOT_FOUND",lambda:view(driver2))
        self.err("FORBIDDEN",lambda:cmd("set_readiness",driver,3,state="AT_CAR"))
        self.err("NOT_FOUND",lambda:cmd("set_readiness",other,3,state="AT_CAR"))
        before=self.cache.calls
        ready={"ride_id":ride,"version":3,"key":uid(),"state":"COMING_OUT"}
        first=run("set_readiness",ready,token=rider)
        self.assertEqual(run("set_readiness",ready,token=rider),first)
        self.assertEqual(view(driver)["readiness"],"COMING_OUT")
        self.assertEqual(run("assignment",{"ride_id":ride},token=driver)["readiness"],"COMING_OUT")
        self.assertEqual(run("driver_current_rides",{"limit":32},token=driver)["rides"][0]["readiness"],"COMING_OUT")
        self.assertNotIn("contact_alias",owned())
        cmd("arrive",driver,3)
        self.assertEqual(owned()["readiness"],"UNKNOWN")
        self.assertIsNone(view(driver)["navigation_target"])
        self.err("STALE_RIDE",lambda:cmd("set_readiness",rider,3,state="AT_CAR"))
        # Release races a valid readiness command. Either it is witnessed
        # before release or rejected as stale; the former driver loses context.
        barrier=Barrier(2)
        def race(action,token,**fields):
            barrier.wait()
            try: return cmd(action,token,4,**fields)
            except ReservationError as e: return e.code
        with ThreadPoolExecutor(max_workers=2) as pool:
            a=pool.submit(race,"set_readiness",rider,state="AT_CAR")
            b=pool.submit(race,"release_assignment",driver)
            released=b.result(timeout=20); outcome=a.result(timeout=20)
        self.assertEqual(released["status"],"REQUESTED")
        self.assertTrue(isinstance(outcome,dict) or outcome=="STALE_RIDE")
        self.err("NOT_FOUND",lambda:view(driver))
        self.assertIsNone(owned()["readiness"])
        self.assertEqual(self.cache.calls,before)
        with self.assertRaises(psycopg.Error),self.db.transaction() as c:
            c.execute("UPDATE fixture_passenger_readiness SET state='COMING_OUT' WHERE reservation_id=%s",(held["reservation_id"],))
        self.publish(self.driver2)
        self.assertEqual(self.discover(ride,version=5,limit=2)["created"],1)
        new=cmd("offer",driver2,5,fare_cents=7600)
        cmd("reserve",rider,5,offer_id=new["offer_id"])
        cmd("assign",driver2,6,vehicle_id=self.vehicle2)
        self.assertEqual(view(driver2)["readiness"],"UNKNOWN")
        self.assertEqual(view(driver2)["dropoff"],"Katy")
        self.err("NOT_FOUND",lambda:view(driver))
        cmd("cancel_assignment",rider,7)
        self.assertIsNone(owned()["readiness"])
        self.err("NOT_FOUND",lambda:view(driver2))
        with self.db.transaction() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM audit_event WHERE ride_id=%s AND kind='DROPOFF_SET'",(ride,)).fetchone()[0],1)
            self.assertEqual(c.execute("SELECT count(*) FROM audit_event WHERE ride_id=%s AND kind='READINESS_SET'",(ride,)).fetchone()[0],2 if isinstance(outcome,dict) else 1)

    def test_full_journey_retry_and_balanced_synthetic_journal(self):
        pickup_key = secrets.token_bytes(32)
        preview = PostgresProtectedPreview(self.connect, self.schema, self.geo, pickup_key=pickup_key)
        run = preview.execute
        rider, driver = self.tokens[self.rider], self.tokens[self.driver]
        start = datetime.now(timezone.utc) + timedelta(seconds=8)
        made = run("request", {"key":uid(), "start":start.isoformat(),
                   "end":(start+timedelta(hours=1)).isoformat(), "seats":2}, token=rider)
        ride = made["ride_id"]
        ctx = {"ride_id":ride, "version":1}
        run("set_pickup", {**ctx,"pickup":"IAH","mode":"NEARBY"}, token=rider)
        lease = run("enable", {"consent_seconds":120,"online_seconds":60}, token=driver)
        run("publish_catalog", {"location":"IAH","epoch":lease["epoch"]}, token=driver)
        self.assertEqual(run("discover", {**ctx,"limit":1}, token=rider)["created"], 1)
        offer = run("offer", {**ctx,"key":uid(),"fare_cents":7500}, token=driver)
        reserve = {**ctx,"key":uid(),"offer_id":offer["offer_id"]}
        with patch.object(preview._authorization, "record", side_effect=ReservationError("PAYMENT_EXPIRED")):
            partial = run("reserve", reserve, token=rider)
        self.assertEqual((partial["status"], partial["payment_status"]),
                         ("RESERVED_TEST", "UNCONFIRMED_TEST"))
        with self.db.transaction() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM test_payment_authorization").fetchone()[0], 0)
        calls = self.cache.calls
        self.cache.fail = True
        # Restart composition with the same trusted configuration and session.
        preview = PostgresProtectedPreview(self.connect, self.schema, self.geo, pickup_key=pickup_key)
        run = preview.execute
        self.err("NOT_FOUND", lambda:run("reserve",reserve,token=self.tokens[self.other]))
        held = run("reserve", reserve, token=rider)
        self.assertEqual(held["reservation_id"], partial["reservation_id"])
        self.assertEqual(held["payment_status"], "AUTHORIZED_TEST")
        self.assertEqual(run("reserve", reserve, token=rider), held)
        run("assign", {"ride_id":ride,"version":2,"vehicle_id":self.vehicle,"key":uid()}, token=driver)
        run("arrive", {"ride_id":ride,"version":3,"key":uid()}, token=driver)
        pin = run("issue_pickup_pin", {"ride_id":ride,"version":4,"key":uid()}, token=rider)["pin"]
        time.sleep(max(0,(start-datetime.now(timezone.utc)).total_seconds())+.08)
        run("start_ride", {"ride_id":ride,"version":4,"key":uid(),"pin":pin}, token=driver)
        complete = {"ride_id":ride,"version":5,"key":uid()}
        self.err("FORBIDDEN", lambda:run("complete_ride",complete,token=rider))
        with patch.object(preview._capture, "record", side_effect=ReservationError("CAPTURE_NOT_ALLOWED")):
            partial = run("complete_ride", complete, token=driver)
        self.assertEqual((partial["status"],partial["payment_status"]),
                         ("COMPLETED_TEST","UNCONFIRMED_TEST"))
        self.assertEqual(run("completion_status",{"ride_id":ride},token=rider)["payment_status"],"CAPTURE_REQUIRED")
        board_fields = {"closed_limit":1,"closed_before":None}
        closed = run("driver_dashboard",board_fields,token=driver)["closed"][0]
        self.assertEqual((closed["reservation_id"],closed["status"],closed["payment_status"],
                          closed["captured_gross_cents"],closed["currency"]),
                         (held["reservation_id"],"COMPLETED_TEST","CAPTURE_REQUIRED",None,"USD"))
        with self.db.transaction() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM capture_journal").fetchone()[0], 0)
        preview = PostgresProtectedPreview(self.connect, self.schema, self.geo, pickup_key=pickup_key)
        run = preview.execute
        completed = run("complete_ride",complete,token=driver)
        self.assertEqual(completed["payment_status"],"CAPTURED_TEST")
        self.assertEqual(run("complete_ride",complete,token=driver), completed)
        # The receipt is the completion plus #246's (still empty) tip and rating.
        self.assertEqual(run("completion_status",{"ride_id":ride},token=rider),
                         {**completed,"rating":None,"tip":None,"total_cents":completed["fare_cents"]})
        closed = run("driver_dashboard",board_fields,token=driver)["closed"][0]
        self.assertEqual((closed["payment_status"],closed["captured_gross_cents"],closed["currency"]),
                         ("CAPTURED_TEST",7500,"USD"))
        self.assertEqual(run("reserve",reserve,token=rider)["payment_status"],"CAPTURED_TEST")
        self.err("NOT_FOUND", lambda:run("completion_status",{"ride_id":ride},token=self.tokens[self.other]))
        self.assertEqual(run("discover", {"ride_id":ride,"version":6,"limit":1}, token=rider)["source"], "PHASE_SKIPPED")
        self.assertEqual(self.cache.calls,calls)
        with self.db.transaction() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM test_payment_authorization").fetchone()[0], 1)
            self.assertEqual(c.execute("SELECT count(*) FROM capture_journal").fetchone()[0], 1)
            self.assertEqual(c.execute("SELECT side,cents FROM capture_journal_entry ORDER BY side").fetchall(),
                             [("CREDIT",7500),("DEBIT",7500)])

    def test_driver_dashboard_closed_pages_are_reservation_scoped_and_read_only(self):
        preview = PostgresProtectedPreview(self.connect,self.schema,self.geo,pickup_key=secrets.token_bytes(32))
        run = preview.execute
        rider, driver = self.tokens[self.rider], self.tokens[self.driver]
        other_driver = self.tokens[self.driver2]
        fields = {"closed_limit":1,"closed_before":None}
        def dashboard(token=driver, before=None):
            return run("driver_dashboard",{**fields,"closed_before":before},token=token)
        self.err("FORBIDDEN",lambda:dashboard(rider))
        self.err("UNAUTHENTICATED",lambda:dashboard(None))
        self.err("INVALID_CURSOR",lambda:dashboard(before=uid()))

        def publish():
            lease = run("enable",{"consent_seconds":120,"online_seconds":60},token=driver)
            run("publish_catalog",{"location":"IAH","epoch":lease["epoch"]},token=driver)
        def hold(ride,version,fare):
            publish()
            ctx = {"ride_id":ride,"version":version}
            self.assertEqual(run("discover",{**ctx,"limit":1},token=rider)["created"],1)
            offer = run("offer",{**ctx,"key":uid(),"fare_cents":fare},token=driver)
            return run("reserve",{**ctx,"key":uid(),"offer_id":offer["offer_id"]},token=rider)
        # A canceled hold and two distinct holds of ONE ride, where only the
        # latest reservation has a capture. Joining by ride_id would miscount.
        canceled = self.request()
        canceled_hold = hold(canceled,1,9100)
        run("cancel",{"ride_id":canceled,"version":2,"key":uid()},token=rider)
        start = datetime.now(timezone.utc)+timedelta(seconds=12)
        ride = self.request(start=start)
        released = hold(ride,1,7200)
        run("release",{"ride_id":ride,"version":2,"key":uid()},token=driver)
        held = hold(ride,3,8150)
        run("assign",{"ride_id":ride,"version":4,"key":uid(),"vehicle_id":self.vehicle},token=driver)
        run("arrive",{"ride_id":ride,"version":5,"key":uid()},token=driver)
        pin = run("issue_pickup_pin",{"ride_id":ride,"version":6,"key":uid()},token=rider)["pin"]
        time.sleep(max(0,(start-datetime.now(timezone.utc)).total_seconds())+.08)
        run("start_ride",{"ride_id":ride,"version":6,"key":uid(),"pin":pin},token=driver)
        run("complete_ride",{"ride_id":ride,"version":7,"key":uid()},token=driver)
        calls = self.cache.calls
        self.cache.fail = True
        def snapshot_counts():
            with self.db.transaction() as c:
                return c.execute("""SELECT (SELECT count(*) FROM audit_event),
                    (SELECT count(*) FROM capture_journal), (SELECT count(*) FROM reservation),
                    (SELECT count(*) FROM test_payment_authorization)""").fetchone()
        before = snapshot_counts()
        first = dashboard()
        self.assertEqual(first["counts"]["closed"],3)
        self.assertEqual([v["vehicle_id"] for v in first["vehicles"]],[self.vehicle])
        self.assertTrue(first["vehicles"][0]["ready"])
        second = dashboard(before=first["closed_next"])
        third = dashboard(before=second["closed_next"])
        self.assertIsNone(third["closed_next"])
        rows = {row["reservation_id"]:row for page in (first,second,third) for row in page["closed"]}
        self.assertEqual(set(rows),{held["reservation_id"],released["reservation_id"],canceled_hold["reservation_id"]})
        self.assertEqual([(rows[r["reservation_id"]]["status"],rows[r["reservation_id"]]["payment_status"],
                           rows[r["reservation_id"]]["captured_gross_cents"]) for r in (held,released,canceled_hold)],
                         [("COMPLETED_TEST","CAPTURED_TEST",8150),("RELEASED","VOID_REQUIRED",None),
                          ("CANCELED","VOID_REQUIRED",None)])
        self.assertEqual(rows[held["reservation_id"]]["ride_id"],rows[released["reservation_id"]]["ride_id"])
        self.assertEqual(dashboard(other_driver)["closed"],[])
        self.assertEqual([v["vehicle_id"] for v in dashboard(other_driver)["vehicles"]],[self.vehicle2])
        self.assertEqual(snapshot_counts(),before)
        self.assertEqual(self.cache.calls,calls)
        self.assertNotIn("provider_reference",json.dumps(rows))
        self.assertNotIn("capture_reference",json.dumps(rows))

    def _startup_env(self):
        schema = "rg_test_preview_" + uid().replace("-","")[:24]
        env = preview_env(schema)
        cfg = self.client.connection_pool.connection_kwargs
        env.update(STAGING_PG_DSN=dispatch.DSN,STAGING_PG_REDIS_PORT=str(cfg["port"]),
                   STAGING_PG_REDIS_PASSWORD=cfg["password"])
        def drop():
            with self.db.transaction(setup=True) as c:
                c.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
            self.client.delete(*RedisGeoPresence(self.client,scope=schema).keys)
        self.addCleanup(drop)
        return env

    def test_real_startup_restart_and_isolated_fixtures(self):
        env = self._startup_env()
        # Tests run ONLY on the existing disposable real integration DB.
        runtime = open_preview_runtime(env)
        self.addCleanup(runtime.close)
        self.assertTrue(runtime.ready())
        passwords = json.loads(env["STAGING_PG_TEST_PASSWORDS"])
        first = runtime.preview.execute("login",{"username":"rider_one","password":passwords["rider_one"]})
        first_token = first["token"]
        request = {"key":uid(),"start":self.start.isoformat(),"end":self.end.isoformat(),"seats":2}
        made = runtime.preview.execute("request",request,token=first_token)
        ride = made["ride_id"]
        runtime.close()
        restarted = open_preview_runtime(env)
        self.addCleanup(restarted.close)
        self.assertTrue(restarted.ready())
        self.assertEqual(restarted.preview.execute("request",request,token=first_token),made)
        self.err("UNAUTHENTICATED",lambda:restarted.preview.execute("history",{"limit":1},token=self.tokens[self.rider]))
        second = restarted.preview.execute("login",{"username":"rider_two","password":passwords["rider_two"]})["token"]
        self.err("NOT_FOUND",lambda:restarted.preview.execute("passenger_ride",{"ride_id":ride},token=second))
        driver = restarted.preview.execute("login",{"username":"driver_one","password":passwords["driver_one"]})["token"]
        self.assertEqual(len(restarted.preview.execute("driver_vehicles",{},token=driver)["vehicles"]),1)
        with restarted.preview._db.transaction() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM pilot_principal").fetchone()[0],4)
            self.assertEqual(c.execute("SELECT count(*) FROM ride").fetchone()[0],1)
        with patch.object(restarted.preview._db,"connect",side_effect=ConnectionError("test database unavailable")):
            self.assertFalse(restarted.ready())
        self.assertTrue(restarted.ready())
        for altered in ({"STAGING_PG_PICKUP_KEY":secrets.token_hex(32)},
                        {"STAGING_PG_TEST_PASSWORDS":json.dumps({**passwords,"rider_one":secrets.token_hex(24)})}):
            with self.assertRaises(PreviewStartupError):
                open_preview_runtime({**env,**altered})
        self.assertEqual(restarted.preview.execute("passenger_ride",{"ride_id":ride},token=first_token)["status"],"REQUESTED")

    def test_startup_rejects_foreign_schema_namespace_and_dsn(self):
        env = self._startup_env()
        schema = env["STAGING_PG_SCHEMA"]
        # No real/shared endpoints: only parse invalid connection strings.
        for dsn in ("host=example.invalid dbname=rideguru_test user=rideguru_test password=redacted",
                    "host=127.0.0.1 dbname=postgres user=rideguru_test password=redacted",
                    "host=127.0.0.1 dbname=rideguru_test user=postgres password=redacted",
                    "host=127.0.0.1 dbname=rideguru_test user=rideguru_test password=redacted hostaddr=127.0.0.2",
                    "host=127.0.0.1 dbname=rideguru_test user=rideguru_test password=redacted options=-csearch_path=public"):
            with self.assertRaises(PreviewStartupError):
                _pg_parameters(dsn)
        key = RedisGeoPresence(self.client,scope=schema).keys[0]
        self.client.set(key,"foreign")
        with self.assertRaisesRegex(PreviewStartupError,"PREVIEW_CACHE_NAMESPACE_OCCUPIED"):
            open_preview_runtime(env)
        self.assertEqual(self.client.get(key),b"foreign")
        self.client.delete(key)
        with self.db.transaction(setup=True) as c:
            self.assertIsNone(c.execute("SELECT 1 FROM pg_namespace WHERE nspname=%s",(schema,)).fetchone())
            c.execute(f'CREATE SCHEMA "{schema}"')
            c.execute(f'CREATE TABLE "{schema}".unrelated(id int)')
        with self.assertRaisesRegex(PreviewStartupError,"PREVIEW_SCHEMA_UNRECOGNIZED"):
            open_preview_runtime(env)
        with self.db.transaction(setup=True) as c:
            self.assertIsNotNone(c.execute("SELECT to_regclass(%s)",(schema+".unrelated",)).fetchone()[0])
            self.assertIsNone(c.execute("SELECT to_regclass(%s)",(schema+".schema_migration",)).fetchone()[0])

    def test_staff_opt_in_requires_fresh_schema_and_preserves_revocation(self):
        env = self._startup_env()
        default = open_preview_runtime(env)
        default.close()
        passwords = {name: secrets.token_hex(24) for name in STAFF_FIXTURE_ROLES}
        staff_env = {**env, "STAGING_PG_STAFF_TEST_PASSWORDS": json.dumps(passwords)}
        with self.assertRaisesRegex(PreviewStartupError, "PREVIEW_SCHEMA_UNRECOGNIZED"):
            open_preview_runtime(staff_env)
        other_schema = "rg_test_preview_" + secrets.token_hex(12)
        staff_env["STAGING_PG_SCHEMA"] = other_schema

        def cleanup():
            with self.db.transaction(setup=True) as cur:
                cur.execute(f'DROP SCHEMA IF EXISTS "{other_schema}" CASCADE')

        self.addCleanup(cleanup)
        runtime = open_preview_runtime(staff_env)
        self.addCleanup(runtime.close)
        self.assertTrue(runtime.ready())
        preview = runtime.preview
        lead = preview.execute("login", {"username": "staff_lead", "password": passwords["staff_lead"]})["token"]
        support = preview.execute("login", {"username": "staff_support", "password": passwords["staff_support"]})
        preview._staff.set_status(lead, uid(), support["principal_id"], 1, "SUSPENDED", "test role suspension")
        runtime.close()
        wrong_credentials = {**passwords, "staff_support": secrets.token_hex(24)}
        with self.assertRaisesRegex(PreviewStartupError, "PREVIEW_FIXTURE_MISMATCH"):
            open_preview_runtime({**staff_env, "STAGING_PG_STAFF_TEST_PASSWORDS": json.dumps(wrong_credentials)})
        with self.assertRaisesRegex(PreviewStartupError, "PREVIEW_SCHEMA_UNRECOGNIZED"):
            open_preview_runtime({**env, "STAGING_PG_SCHEMA": other_schema})
        restarted = open_preview_runtime(staff_env)
        self.addCleanup(restarted.close)
        self.assertTrue(restarted.ready())
        self.assertEqual(restarted.preview.execute("staff_session", {}, token=lead)["role"], "LEAD")
        self.err("UNAUTHENTICATED", lambda: restarted.preview.execute("staff_session", {}, token=support["token"]))
        self.err("UNAUTHENTICATED", lambda: restarted.preview.execute("login", {
            "username": "staff_support", "password": passwords["staff_support"],
        }))

    def test_actual_protected_staff_http_catalog_with_persisted_evidence(self):
        env = self._startup_env()
        staff_passwords = {name: secrets.token_hex(24) for name in STAFF_FIXTURE_ROLES}
        env["STAGING_PG_STAFF_TEST_PASSWORDS"] = json.dumps(staff_passwords)
        passwords = {**json.loads(env["STAGING_PG_TEST_PASSWORDS"]), **staff_passwords}
        runtime = open_preview_runtime(env)
        self.addCleanup(runtime.close)
        server = StagingServer(Config(0, "local", "127.0.0.1"), None, ".", pg_runtime=runtime)
        host = "127.0.0.1:" + str(server.server_port)
        server.config = Config(server.server_port, "local", host)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def stop():
            server.shutdown()
            server.server_close()
            thread.join(timeout=3)

        self.addCleanup(stop)

        def http(action, body, session=None, overrides=None):
            headers = {"Host": host, "Origin": "http://" + host, "Content-Type": "application/json"}
            if session:
                headers.update({"Cookie": session[0], "Authorization": "Bearer " + session[1]})
            headers.update(overrides or {})
            conn = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
            try:
                conn.request("POST", "/pg-preview/" + action, json.dumps(body), headers)
                response = conn.getresponse()
                return response.status, json.loads(response.read()), response.getheader("Set-Cookie")
            finally:
                conn.close()

        def login(name):
            status, data, cookie = http("login", {"username": name, "password": passwords[name]})
            self.assertEqual(status, 200, data)
            self.assertNotIn("token", data)
            self.assertIn("HttpOnly", cookie)
            return cookie.split(";")[0], data["csrf"]

        def run(action, body, session):
            status, data, _ = http(action, body, session)
            self.assertEqual(status, 200, (action, data))
            return data

        rider, driver = login("rider_one"), login("driver_one")
        lead, support = login("staff_lead"), login("staff_support")
        ops, finance, auditor = login("staff_operations"), login("staff_treasurer"), login("staff_auditor")
        self.assertEqual(run("staff_session", {}, ops)["role"], "OPERATIONS")
        self.assertEqual(http("staff_session", {}, rider)[0], 403)
        self.assertEqual(http("staff_session", {}, driver)[0], 403)
        self.assertEqual(http("ops_overview", {}, ops, {"Authorization": ""})[0], 401)
        self.assertEqual(http("ops_overview", {}, ops, {"Origin": "https://wrong.invalid"})[0], 403)
        self.assertEqual(http("ops_rides", {"filters": {"role": "LEAD"}, "limit": 5, "before": None}, ops)[0], 400)
        self.assertEqual(http("finance_summary", {"query": {}}, support)[0], 403)
        self.assertEqual(http("support_queue", {"filters": {}, "limit": 5, "offset": 0}, ops)[0], 403)
        self.assertEqual(http("finance_export", {}, finance)[0], 404)

        start = datetime.now(timezone.utc) + timedelta(seconds=6)
        request = {"key": uid(), "start": start.isoformat(), "end": (start + timedelta(hours=1)).isoformat(), "seats": 2}
        ride = run("request", request, rider)["ride_id"]
        ctx = {"ride_id": ride, "version": 1}
        run("set_pickup", {**ctx, "pickup": "IAH", "mode": "NEARBY"}, rider)
        lease = run("enable", {"consent_seconds": 120, "online_seconds": 60}, driver)
        run("publish_catalog", {"location": "IAH", "epoch": lease["epoch"]}, driver)
        self.assertGreater(run("discover", {**ctx, "limit": 1}, rider)["created"], 0)
        offer = run("offer", {**ctx, "key": uid(), "fare_cents": 7500}, driver)["offer_id"]
        run("reserve", {**ctx, "key": uid(), "offer_id": offer}, rider)
        vehicle = run("driver_vehicles", {}, driver)["vehicles"][0]["vehicle_id"]
        run("assign", {**ctx, "version": 2, "key": uid(), "vehicle_id": vehicle}, driver)
        run("arrive", {**ctx, "version": 3, "key": uid()}, driver)
        pin = run("issue_pickup_pin", {**ctx, "version": 4, "key": uid()}, rider)["pin"]
        time.sleep(max(0, (start - datetime.now(timezone.utc)).total_seconds()) + .05)
        run("start_ride", {**ctx, "version": 4, "key": uid(), "pin": pin}, driver)
        run("complete_ride", {**ctx, "version": 5, "key": uid()}, driver)

        rider_token = rider[0].split("=", 1)[1]
        case = runtime.preview._support.open_case(rider_token, uid(), "SERVICE", ride, "Synthetic help")
        self.assertEqual(run("support_detail", {"case_id": case["case_id"]}, support)["case_id"], case["case_id"])
        queue = run("support_queue", {"filters": {}, "limit": 10, "offset": 0}, support)
        self.assertEqual(queue["items"][0]["case_id"], case["case_id"])
        self.assertEqual(http("support_detail", {"case_id": case["case_id"]}, finance)[0], 404)
        detail = run("ops_ride", {"ride_id": ride}, ops)
        self.assertEqual(detail["status"], "COMPLETED_TEST")
        self.assertEqual(len(run("staff_roster", {"limit": 10, "after": None}, lead)["members"]), 5)
        self.assertTrue(run("staff_audit", {"limit": 10, "before": None, "target": None}, auditor)["items"])
        lead_token = lead[0].split("=", 1)[1]
        holder = detail["assignments"][0]["driver_id"]
        hold = runtime.preview._support.place_hold(lead_token, uid(), holder, "SAFETY_REVIEW", vehicle=vehicle)
        holds = run("compliance_holds", {"driver": holder, "active_only": True, "limit": 10}, lead)
        self.assertEqual([(h["hold_id"], h["status"]) for h in holds], [(hold["hold_id"], "ACTIVE")])
        self.assertEqual(run("finance_summary", {"query": {}}, finance)["totals"]["collected_cents"], 7500)
        self.assertEqual(run("finance_drivers", {"query": {}}, finance)["items"][0]["collected_cents"], 7500)
        self.assertEqual(run("finance_exceptions", {"query": {}}, finance)["items"], [])
        report = run("finance_rides", {"query": {"limit": 10}}, finance)
        self.assertEqual(report["items"][0]["payout_state"], "NOT_MODELLED")
        self.assertNotIn("provider_reference", json.dumps(report))
        run("logout", {}, finance)
        self.assertEqual(http("finance_summary", {"query": {}}, finance)[0], 401)

    def test_actual_protected_http_journey_with_two_cookie_sessions(self):
        env = self._startup_env()
        runtime = open_preview_runtime(env)
        self.addCleanup(runtime.close)
        # Actual staging server and handler select the PG-only adapter.
        # The direct runtime reference allows controlled database/cache faults.
        server = StagingServer(Config(0,"local","127.0.0.1"),None,".",pg_runtime=runtime)
        host = "127.0.0.1:" + str(server.server_port)
        server.config = Config(server.server_port,"local",host)
        thread = Thread(target=server.serve_forever,daemon=True)
        thread.start()
        def stop():
            server.shutdown()
            server.server_close()
            thread.join(timeout=3)
        self.addCleanup(stop)
        def http(path,body=None,session=None,overrides=None,raw=None):
            headers={"Host":host}
            if body is not None or raw is not None:
                headers.update({"Origin":"http://"+host,"Content-Type":"application/json"})
            if session:
                headers.update({"Cookie":session[0],"Authorization":"Bearer "+session[1]})
            headers.update(overrides or {})
            conn=HTTPConnection("127.0.0.1",server.server_port,timeout=5)
            try:
                conn.request("POST" if body is not None or raw is not None else "GET",path,
                             body=raw if raw is not None else json.dumps(body) if body is not None else None,
                             headers=headers)
                response=conn.getresponse()
                data=response.read()
                return response.status, response.getheader("Set-Cookie"), (
                    json.loads(data) if response.getheader("Content-Type")=="application/json" else data)
            finally:
                conn.close()
        def run(action,fields,session=None):
            status,_,data=http("/pg-preview/"+action,fields,session)
            self.assertEqual(status,200,data)
            return data
        self.assertEqual(http("/health")[0],200)
        self.assertIn(b"<title>RideGuru \xc2\xb7 Ride</title>",http("/")[2])           # #243 map-first app
        self.assertIn(b"Protected PostgreSQL core test",http("/workbench")[2])
        self.assertEqual(http("/admin")[0],403)
        self.assertEqual(http("/health",overrides={"Host":"wrong.invalid"})[0],403)
        pw=json.loads(env["STAGING_PG_TEST_PASSWORDS"])
        def login(name):
            status,cookie,data=http("/pg-preview/login",{"username":name,"password":pw[name]})
            self.assertEqual(status,200,data)
            self.assertNotIn("token",data)
            self.assertIn("HttpOnly",cookie)
            self.assertIn("SameSite=Strict",cookie)
            return (cookie.split(";")[0],data["csrf"])
        rider,driver=login("rider_one"),login("driver_one")
        self.assertEqual(http("/pg-preview/history",{"limit":1},rider,{"Origin":"https://wrong.invalid"})[0],403)
        self.assertEqual(http("/pg-preview/history",{"limit":1},rider,{"Authorization":""})[0],401)
        self.assertEqual(http("/pg-preview/history",{"limit":1},driver)[0],403)
        self.assertEqual(http("/pg-preview/driver_current_rides",{"limit":32},rider)[0],403)
        self.assertEqual(http("/pg-preview/driver_current_rides",{"limit":32},driver,
                              {"Authorization":""})[0],401)
        self.assertEqual(http("/pg-preview/history",session=rider,raw='{"limit":1,"limit":2}')[0],400)
        board_fields = {"closed_limit":1,"closed_before":None}
        self.assertEqual(http("/pg-preview/driver_dashboard",board_fields,rider)[0],403)
        self.assertEqual(http("/pg-preview/driver_dashboard",board_fields,driver,{"Authorization":""})[0],401)
        self.assertEqual(http("/pg-preview/driver_dashboard",board_fields,driver,{"Origin":"https://wrong.invalid"})[0],403)
        self.assertEqual(http("/pg-preview/driver_dashboard",{**board_fields,"driver_id":uid()},driver)[0],400)
        self.assertEqual(http("/pg-preview/driver_dashboard",{**board_fields,"closed_before":"invalid"},driver)[0],400)
        self.assertEqual(run("driver_dashboard",board_fields,driver)["closed"],[])
        self.assertEqual(http("/pg-preview/driver_online_status",{},rider)[0],403)
        self.assertEqual(http("/pg-preview/driver_online_status",{"driver_id":uid()},driver)[0],400)
        self.assertEqual(http("/pg-preview/driver_online_status",{},driver,{"Authorization":""})[0],401)
        self.assertEqual(run("driver_online_status",{},driver)["state"],"OFFLINE")
        later=datetime.now(timezone.utc)+timedelta(hours=2)
        ignored=run("request",{"key":uid(),"start":later.isoformat(),
                     "end":(later+timedelta(hours=1)).isoformat(),"seats":2},rider)
        ignored_ctx={"ride_id":ignored["ride_id"],"version":1}
        run("set_pickup",{**ignored_ctx,"pickup":"IAH","mode":"NEARBY"},rider)
        lease=run("enable",{"consent_seconds":120,"online_seconds":60},driver)
        self.assertEqual(run("driver_online_status",{},driver)["publication"],"UNKNOWN")
        run("publish_catalog",{"location":"IAH","epoch":lease["epoch"]},driver)
        self.assertEqual(run("driver_online_status",{},driver)["publication"],"CONFIRMED")
        self.assertEqual(run("discover",{**ignored_ctx,"limit":1},rider)["created"],1)
        self.assertTrue(run("driver_dashboard",board_fields,driver)["invitations"])
        decline={**ignored_ctx,"key":uid()}
        self.assertEqual(http("/pg-preview/decline_invitation",decline,rider)[0],403)
        result=run("decline_invitation",decline,driver)
        self.assertEqual(result["status"],"DECLINED")
        self.assertEqual(run("decline_invitation",decline,driver),result)
        self.assertEqual(run("driver_dashboard",board_fields,driver)["invitations"],[])
        self.assertEqual(run("driver_invitations",{},driver)["invitations"],[])
        self.assertEqual(run("driver_current_rides",{"limit":32},driver)["rides"],[])
        self.assertEqual(http("/pg-preview/driver_ride",{"ride_id":ignored["ride_id"]},driver)[0],404)
        self.assertEqual(http("/pg-preview/offer",{**ignored_ctx,"key":uid(),"fare_cents":7500},driver)[0],409)
        self.assertEqual(run("passenger_ride",{"ride_id":ignored["ride_id"]},rider)["status"],"REQUESTED")
        run("cancel",{**ignored_ctx,"key":uid()},rider)
        start=datetime.now(timezone.utc)+timedelta(seconds=8)
        made=run("request",{"key":uid(),"start":start.isoformat(),"end":(start+timedelta(hours=1)).isoformat(),"seats":2},rider)
        ride=made["ride_id"]
        ctx={"ride_id":ride,"version":1}
        run("set_pickup",{**ctx,"pickup":"IAH","mode":"NEARBY"},rider)
        destination={**ctx,"key":uid(),"dropoff":"Katy"}
        self.assertEqual(http("/pg-preview/set_dropoff",destination,driver)[0],403)
        self.assertEqual(run("set_dropoff",destination,rider)["dropoff"],"Katy")
        self.assertEqual(run("set_dropoff",destination,rider)["dropoff"],"Katy")
        lease=run("enable",{"consent_seconds":120,"online_seconds":60},driver)
        self.assertEqual(run("publish_catalog",{"location":"IAH","epoch":lease["epoch"]},driver)["cache_status"],"UPDATED")
        self.assertEqual(run("discover",{**ctx,"limit":1},rider)["created"],1)
        self.assertEqual(run("driver_invitations",{},driver)["invitations"][0]["ride_id"],ride)
        offer=run("offer",{**ctx,"key":uid(),"fare_cents":7500},driver)
        self.assertEqual(run("passenger_ride",{"ride_id":ride},rider)["offers"][0]["offer_id"],offer["offer_id"])
        held=run("reserve",{**ctx,"key":uid(),"offer_id":offer["offer_id"]},rider)
        self.assertEqual(held["payment_status"],"AUTHORIZED_TEST")
        driver=login("driver_one")  # fresh signed-in browser/session
        with patch.object(runtime._client,"eval",side_effect=AssertionError("Redis after hold")) as cache:
            self.assertEqual(run("driver_online_status",{},driver)["state"],"BUSY")
            recovered=run("driver_current_rides",{"limit":32},driver)
            self.assertEqual([(x["ride_id"],x["fare_cents"]) for x in recovered["rides"]],[(ride,7500)])
            self.assertEqual(run("driver_ride",{"ride_id":ride},driver)["status"],"RESERVED_TEST")
            vehicle=run("driver_vehicles",{},driver)["vehicles"][0]["vehicle_id"]
            run("assign",{"ride_id":ride,"version":2,"key":uid(),"vehicle_id":vehicle},driver)
            detail=run("driver_ride",{"ride_id":ride},driver)
            self.assertEqual(detail["navigation_target"],{"kind":"PICKUP","catalog":"IAH"})
            self.assertEqual(detail["readiness"],"UNKNOWN")
            self.assertTrue(detail["contact_alias"])
            readiness={"ride_id":ride,"version":3,"key":uid(),"state":"COMING_OUT"}
            self.assertEqual(http("/pg-preview/set_readiness",readiness,driver)[0],403)
            self.assertEqual(run("set_readiness",readiness,rider)["state"],"COMING_OUT")
            self.assertEqual(run("assignment",{"ride_id":ride},driver)["readiness"],"COMING_OUT")
            run("arrive",{"ride_id":ride,"version":3,"key":uid()},driver)
            self.assertEqual(run("driver_ride",{"ride_id":ride},driver)["readiness"],"UNKNOWN")
            self.assertEqual(run("set_readiness",{"ride_id":ride,"version":4,"key":uid(),"state":"AT_CAR"},rider)["state"],"AT_CAR")
            pin=run("issue_pickup_pin",{"ride_id":ride,"version":4,"key":uid()},rider)["pin"]
            time.sleep(max(0,(start-datetime.now(timezone.utc)).total_seconds())+.08)
            run("start_ride",{"ride_id":ride,"version":4,"key":uid(),"pin":pin},driver)
            detail=run("driver_ride",{"ride_id":ride},driver)
            self.assertEqual(detail["navigation_target"],{"kind":"DROPOFF","catalog":"Katy"})
            self.assertIsNone(detail["contact_alias"])
            self.assertIsNone(detail["readiness"])
            self.assertEqual(http("/pg-preview/set_readiness",{"ride_id":ride,"version":5,"key":uid(),"state":"AT_CAR"},rider)[0],409)
            result=run("complete_ride",{"ride_id":ride,"version":5,"key":uid()},driver)
            self.assertEqual(result["payment_status"],"CAPTURED_TEST")
            detail=run("driver_ride",{"ride_id":ride},driver)
            for field in ("dropoff","navigation_target","readiness","contact_alias"):
                self.assertIsNone(detail[field])
            self.assertEqual(run("passenger_ride",{"ride_id":ride},rider)["dropoff"],"Katy")
            self.assertEqual(run("completion_status",{"ride_id":ride},rider),
                             {**result,"rating":None,"tip":None,"total_cents":result["fare_cents"]})
            row = run("driver_dashboard",board_fields,driver)["closed"][0]
            self.assertEqual((row["reservation_id"],row["payment_status"],row["captured_gross_cents"]),
                             (held["reservation_id"],"CAPTURED_TEST",7500))
            cache.assert_not_called()
        with runtime.preview._db.transaction() as c:
            self.assertEqual(c.execute("SELECT side,cents FROM capture_journal_entry ORDER BY side").fetchall(),
                             [("CREDIT",7500),("DEBIT",7500)])
        import psycopg
        with patch.object(runtime.preview._db,"connect",side_effect=psycopg.OperationalError("unavailable")):
            self.assertEqual(http("/health")[0],503)
            self.assertEqual(http("/pg-preview/passenger_ride",{"ride_id":ride},rider)[0],503)
        self.assertEqual(http("/health")[0],200)
        other_driver=login("driver_two")
        self.assertEqual(run("driver_dashboard",board_fields,other_driver)["closed"],[])
        with patch.object(runtime.preview._console._db,"connect",side_effect=psycopg.OperationalError("unavailable")):
            self.assertEqual(http("/pg-preview/driver_dashboard",board_fields,driver)[0],503)
        self.assertEqual(run("logout",{},driver)["logged_out"],True)
        self.assertEqual(http("/pg-preview/driver_dashboard",board_fields,driver)[0],401)
        self.assertEqual(run("logout",{},rider)["logged_out"],True)
        self.assertEqual(http("/pg-preview/history",{"limit":1},rider)[0],401)

    def test_actual_http_business_commands_scoped_consented_and_idempotent(self):
        """All business writes use canonical PostgreSQL commands, no mock outcomes."""
        from zoneinfo import ZoneInfo
        env = self._startup_env()
        runtime = open_preview_runtime(env)
        self.addCleanup(runtime.close)
        server = StagingServer(Config(0,"local","127.0.0.1"),None,".",pg_runtime=runtime)
        host = "127.0.0.1:" + str(server.server_port)
        server.config = Config(server.server_port,"local",host)
        thread = Thread(target=server.serve_forever,daemon=True)
        thread.start()
        def stop():
            server.shutdown()
            server.server_close()
            thread.join(timeout=3)
        self.addCleanup(stop)

        def http(action, body, session=None, overrides=None):
            headers = {"Host":host,"Origin":"http://"+host,"Content-Type":"application/json"}
            if session:
                headers.update({"Cookie":session[0],"Authorization":"Bearer "+session[1]})
            headers.update(overrides or {})
            conn = HTTPConnection("127.0.0.1",server.server_port,timeout=5)
            try:
                conn.request("POST","/pg-preview/"+action,body=json.dumps(body),headers=headers)
                response=conn.getresponse()
                self.assertEqual(response.getheader("Cache-Control"),"no-store")
                return response.status,response.getheader("Set-Cookie"),json.loads(response.read())
            finally:
                conn.close()

        def run(action,body,session):
            status,_,result = http(action,body,session)
            self.assertEqual(status,200,(action,status,result))
            return result

        def rejects(action,body,session,status,code=None,headers=None):
            actual,_,result=http(action,body,session,headers)
            self.assertEqual(actual,status,(action,actual,result))
            if code:
                self.assertEqual(result,{"error":code})

        passwords=json.loads(env["STAGING_PG_TEST_PASSWORDS"])
        def login(name):
            status,cookie,data=http("login",{"username":name,"password":passwords[name]})
            self.assertEqual(status,200)
            self.assertNotIn("token",data)
            return (cookie.split(";")[0],data["csrf"])
        rider,other,driver,driver2=(login(n) for n in ("rider_one","rider_two","driver_one","driver_two"))
        settings={"name":"Synthetic Airport Service","booking_days":7,"notice_minutes":30,
                  "buffer_minutes":15,"max_rides_per_day":10,"marketplace":"FILL_GAPS",
                  "workdays":[0,1,2,3,4,5,6],"day_start":"00:00","day_end":"23:59"}
        cfg={"key":uid(),"expected_version":0,"body":settings}
        with patch.object(runtime._client,"eval",side_effect=AssertionError("Business must not call Redis")) as cache:
            rejects("business",{},None,401)
            rejects("business",{},rider,403,"FORBIDDEN")
            rejects("business",{},driver,401,headers={"Authorization":""})
            rejects("business",{},driver,403,headers={"Origin":"https://wrong.invalid"})
            rejects("configure",{**cfg,"role":"driver"},driver,400,"INVALID_FIELDS")
            rejects("configure",{**cfg,"body":{**settings,"workdays":[[]]}},driver,400,"INVALID_SETTINGS")
            rejects("configure",cfg,rider,403,"FORBIDDEN")
            self.assertFalse(run("business",{},driver)["enabled"])
            configured=run("configure",cfg,driver)
            driver_id=configured["driver_id"]
            self.assertEqual(configured["version"],1)
            self.assertTrue(run("configure",cfg,driver)["replayed"])
            rejects("configure",{**cfg,"key":uid()},driver,409,"STALE_VERSION")
            rejects("configure",{**cfg,"body":{**settings,"name":"Other"}},driver,409,"IDEMPOTENCY_MISMATCH")
            self.assertEqual(run("configure",{**cfg,"key":uid(),"expected_version":1},driver)["version"],2)
            self.assertFalse(run("business",{},driver2)["enabled"])
            issue={"key":uid(),"hours":24}
            code=run("issue_code",issue,driver)["code"]
            replay=run("issue_code",issue,driver)
            self.assertTrue(replay["replayed"])
            self.assertFalse("code" in replay,"Issue replay returned a code")
            join={"key":uid(),"code":code,"consent":True}
            rejects("join",{**join,"consent":False},rider,409,"CONSENT_REQUIRED")
            rejects("join",{**join,"consent":"true"},rider,400,"INVALID_CHOICE")
            self.assertEqual(run("join",join,rider)["driver_id"],driver_id)
            self.assertTrue(run("join",join,rider)["replayed"])
            rejects("join",{**join,"key":uid()},other,409,"CODE_USED")
            self.assertEqual(run("my_drivers",{},other),[])
            self.assertEqual([x["driver_id"] for x in run("my_drivers",{},rider)],[driver_id])
            rejects("my_drivers",{},driver,403,"FORBIDDEN")
            board=run("customers",{"limit":1,"after":None},driver)
            customer=board["customers"][0]
            rider_id=customer["rider_id"]
            self.assertIsNone(board["next_after"])
            self.assertEqual(run("customers",{"limit":1,"after":rider_id},driver)["customers"],[])
            self.assertEqual(run("customers",{"limit":1,"after":None},driver2)["customers"],[])
            note={"key":uid(),"rider":rider_id,"expected_version":customer["version"],"note":"Synthetic pickup note"}
            rejects("set_note",note,driver2,404,"NOT_FOUND")
            updated=run("set_note",note,driver)
            self.assertEqual(updated["note"],note["note"])
            self.assertTrue(run("set_note",note,driver)["replayed"])
            rejects("set_note",{**note,"key":uid()},driver,409,"STALE_VERSION")
            # Choose a future Houston local business day, independent of CI clock.
            tomorrow=datetime.now(ZoneInfo("America/Chicago"))+timedelta(days=1)
            start=tomorrow.replace(hour=10,minute=0,second=0,microsecond=0)
            propose={"key":uid(),"rider":rider_id,"start":start.isoformat(),
                     "end":(start+timedelta(hours=1)).isoformat(),"seats":2,"fare_cents":7800}
            rejects("propose",propose,driver2,409,"BUSINESS_REQUIRED")
            made=run("propose",propose,driver)
            self.assertEqual(made["status"],"PROPOSED")
            self.assertFalse(any(k.startswith("_") for k in made))
            self.assertEqual(run("propose",propose,driver)["proposal_id"],made["proposal_id"])
            self.assertTrue(run("propose",propose,driver)["replayed"])
            self.assertEqual(run("proposals",{},driver2),[])
            self.assertEqual([x["proposal_id"] for x in run("proposals",{},driver)],[made["proposal_id"]])
            rejects("proposals",{"role":"passenger"},rider,400,"INVALID_FIELDS")
            rejects("proposals",{},rider,403,"FORBIDDEN")
            rejects("passenger_proposals",{},driver,403,"FORBIDDEN")
            self.assertEqual(run("passenger_proposals",{},other),[])
            shown=run("passenger_proposals",{},rider)
            self.assertEqual([x["proposal_id"] for x in shown],[made["proposal_id"]])
            self.assertNotIn("rider_id",shown[0])
            answer={"key":uid(),"proposal":made["proposal_id"],"version":made["version"],"accept":True}
            rejects("answer",answer,other,404,"NOT_FOUND")
            rejects("answer",answer,driver,403,"FORBIDDEN")
            confirmed=run("answer",answer,rider)
            self.assertEqual(confirmed["status"],"CONFIRMED")
            self.assertIsNotNone(confirmed["ride_id"])
            self.assertEqual(run("answer",answer,rider)["ride_id"],confirmed["ride_id"])
            self.assertTrue(run("answer",answer,rider)["replayed"])
            rejects("answer",{**answer,"key":uid()},rider,409,"STALE_VERSION")
            self.assertIn(confirmed["ride_id"],[x["ride_id"] for x in run("upcoming",{"limit":50},driver)])
            self.assertIn(confirmed["ride_id"],[x["ride_id"] for x in run("history",{"limit":10},rider)])
            later=start+timedelta(hours=2)
            second=run("propose",{**propose,"key":uid(),"start":later.isoformat(),
                                "end":(later+timedelta(hours=1)).isoformat()},driver)
            withdraw={"key":uid(),"proposal":second["proposal_id"],"version":second["version"]}
            rejects("withdraw",withdraw,driver2,404,"NOT_FOUND")
            self.assertEqual(run("withdraw",withdraw,driver)["status"],"WITHDRAWN")
            self.assertTrue(run("withdraw",withdraw,driver)["replayed"])
            request=run("request",{"key":uid(),"start":later.isoformat(),
                                   "end":(later+timedelta(hours=1)).isoformat(),"seats":2},rider)
            preference={"key":uid(),"ride":request["ride_id"],"version":1,"driver":driver_id,"policy":"ONLY"}
            rejects("prefer",preference,other,404,"NOT_FOUND")
            self.assertEqual(run("prefer",preference,rider)["policy"],"ONLY")
            self.assertTrue(run("prefer",preference,rider)["replayed"])
            code2=run("issue_code",{"key":uid(),"hours":24},driver)["code"]
            run("join",{"key":uid(),"code":code2,"consent":True},other)
            page=run("customers",{"limit":1,"after":None},driver)
            self.assertIsNotNone(page["next_after"])
            next_page=run("customers",{"limit":1,"after":page["next_after"]},driver)
            self.assertNotEqual(page["customers"][0]["rider_id"],next_page["customers"][0]["rider_id"])
            other_customer=next(c for c in page["customers"]+next_page["customers"] if c["rider_id"]!=rider_id)
            remove={"key":uid(),"rider":other_customer["rider_id"],"expected_version":other_customer["version"]}
            self.assertEqual(run("remove_customer",remove,driver)["status"],"REMOVED")
            self.assertEqual(run("my_drivers",{},other),[])
            self.assertEqual(run("leave",{"key":uid(),"driver":driver_id},rider)["status"],"LEFT")
            self.assertEqual(run("my_drivers",{},rider),[])
            self.assertEqual(run("customers",{"limit":50,"after":None},driver)["customers"],[])
            cache.assert_not_called()
        with runtime.preview._db.transaction() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM ride").fetchone()[0],2)
            self.assertEqual(c.execute("SELECT count(*) FROM ride_driver_preference").fetchone()[0],2)
            self.assertEqual(c.execute("SELECT count(*) FROM business_invite_code").fetchone()[0],2)
            stored=json.dumps([r[0] for r in c.execute("SELECT response FROM business_command_receipt").fetchall()])
            self.assertFalse(code in stored,"Plain invitation code persisted")
            self.assertFalse(code2 in stored,"Plain invitation code persisted")
        run("logout",{},driver)
        rejects("business",{},driver,401)

    def test_actual_staging_entrypoint_profile_restart(self):
        env = self._startup_env()
        root = Path(__file__).resolve().parents[1]
        # Child runs the real entrypoint using only synthetic fixture inputs,
        # without inheriting other staging/profile/libpq configuration.
        proc_env = {k:v for k,v in os.environ.items()
                    if not k.startswith(("STAGING_","PG")) and k not in ("RIDEGURU_MODE","PORT")}
        proc_env.update(env)
        with socket.socket() as listener:
            listener.bind(("127.0.0.1",0))
            port = listener.getsockname()[1]
        host = "127.0.0.1:" + str(port)
        proc_env.update(PORT=str(port),STAGING_HOST=host)
        cmd = [sys.executable,str(root/"staging.py")]
        def stop(proc):
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)
        def http(path,body=None,session=None):
            headers={"Host":host}
            if body is not None:
                headers.update({"Origin":"http://"+host,"Content-Type":"application/json"})
            if session:
                headers.update({"Cookie":session[0],"Authorization":"Bearer "+session[1]})
            conn=HTTPConnection("127.0.0.1",port,timeout=3)
            try:
                conn.request("GET" if body is None else "POST",path,
                             body=None if body is None else json.dumps(body),headers=headers)
                response=conn.getresponse()
                raw=response.read()
                return response.status,response.getheader("Set-Cookie"),(
                    json.loads(raw) if response.getheader("Content-Type")=="application/json" else raw)
            finally:
                conn.close()
        def start():
            proc=subprocess.Popen(cmd,cwd=root,env=proc_env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            self.addCleanup(stop,proc)
            for _ in range(200):
                if proc.poll() is not None:
                    self.fail("Protected PG staging process exited before readiness")
                try:
                    if http("/health")[0]==200:
                        return proc
                except OSError:
                    pass
                time.sleep(.1)
            self.fail("Protected PG staging process did not become ready")
        # Missing or mixed profile fails BEFORE it can start SQLite.
        wrong = dict(proc_env)
        wrong.pop("STAGING_DATA_PROFILE")
        for invalid in (wrong,{**proc_env,"RIDEGURU_MODE":"PRODUCTION"},
                        {**proc_env,"STAGING_PG_SCHEMA":"public"}):
            result=subprocess.run(cmd,cwd=root,env=invalid,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=10)
            self.assertNotEqual(result.returncode,0)
            self.assertIn(b"Staging startup rejected",result.stderr)
            self.assertNotIn(env["STAGING_PG_PICKUP_KEY"].encode(),result.stderr)
        first=start()
        self.assertIn(b"<title>RideGuru \xc2\xb7 Ride</title>",http("/app")[2])
        self.assertIn(b"Protected PostgreSQL core test",http("/workbench")[2])
        self.assertEqual(http("/admin")[0],403)
        self.assertEqual(http("/mobile")[0],403)
        passwords=json.loads(env["STAGING_PG_TEST_PASSWORDS"])
        def login():
            status,cookie,body=http("/pg-preview/login",{"username":"rider_one","password":passwords["rider_one"]})
            self.assertEqual(status,200)
            self.assertNotIn("token",body)
            return cookie.split(";")[0],body["csrf"]
        session=login()
        body={"key":uid(),"start":self.start.isoformat(),"end":self.end.isoformat(),"seats":2}
        status,_,made=http("/pg-preview/request",body,session)
        self.assertEqual(status,200,made)
        ride=made["ride_id"]
        with self.db.transaction(setup=True) as c:
            schema=env["STAGING_PG_SCHEMA"]
            self.assertEqual(c.execute(f'SELECT count(*) FROM "{schema}".ride WHERE id=%s',(ride,)).fetchone()[0],1)
        stop(first)
        restarted=start()
        # Process-bound CSRF marker is not valid after restart. Fresh login
        # rotates the durable session; the committed ride remains intact.
        self.assertEqual(http("/pg-preview/history",{"limit":1},session)[0],401)
        fresh=login()
        self.assertEqual(http("/pg-preview/request",body,fresh)[2],made)
        status,_,history=http("/pg-preview/history",{"limit":1},fresh)
        self.assertEqual(status,200)
        self.assertEqual(history[0]["ride_id"],ride)
        self.assertEqual(http("/health")[0],200)
        stop(restarted)

    def test_login_logout_and_credentials_in_wrong_body_rejected(self):
        preview = PostgresProtectedPreview(self.connect, self.schema, self.geo,
                                           pickup_key=secrets.token_bytes(32))
        run = preview.execute
        login = run("login",{"username":"rider_one","password":"synthetic-testing-passphrase"})
        self.assertEqual(login["role"],"passenger")
        self.err("INVALID_FIELDS",lambda:run("history",{"limit":1,"token":login["token"]}))
        self.err("UNAUTHENTICATED",lambda:run("history",{"limit":1},token=self.tokens[self.rider]))
        self.assertEqual(run("history",{"limit":1},token=login["token"]),[])
        self.assertTrue(run("logout",{},token=login["token"])["logged_out"])
        self.err("UNAUTHENTICATED",lambda:run("history",{"limit":1},token=login["token"]))


class PassengerBrowserAcceptance(PreviewCompositionTests):
    # Override the parent optional-services skip. The explicit browser
    # selector must fail without the required dependencies and services.
    __unittest_skip__ = False
    __unittest_skip_why__ = ""

    @classmethod
    def setUpClass(cls):
        if not all(os.environ.get(name) == "1" for name in
                   ("RIDEGURU_REQUIRE_PG_TESTS","RIDEGURU_REQUIRE_REDIS_TESTS")):
            raise RuntimeError("Explicit browser acceptance requires both service flags")
        super().setUpClass()

    def browser_passenger_recovery(self):
        """Explicit real-service browser acceptance; never in HTTP-only discovery.

        Invoke this exact method with both required-service flags and a real
        Chromium executable. No mocked API, intercepted response or test clock.
        """
        from playwright.sync_api import sync_playwright, expect
        from urllib.parse import urlsplit

        browser_bin = os.environ.get("RIDEGURU_TEST_CHROMIUM_BIN")
        launch = {"headless": True}
        if browser_bin:
            launch["executable_path"] = browser_bin

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(**launch)
            try:
                for width, height in ((1280, 900), (390, 844)):
                    with self.subTest(width=width, height=height):
                        env = self._startup_env()
                        runtime = open_preview_runtime(env)
                        self.addCleanup(runtime.close)
                        server = StagingServer(Config(0,"local","127.0.0.1"),None,".",pg_runtime=runtime)
                        host = "127.0.0.1:" + str(server.server_port)
                        server.config = Config(server.server_port,"local",host)
                        thread = Thread(target=server.serve_forever,daemon=True)
                        thread.start()
                        def stop(s=server,t=thread):
                            s.shutdown()
                            s.server_close()
                            t.join(timeout=3)
                        self.addCleanup(stop)
                        origin = "http://" + host
                        passwords = json.loads(env["STAGING_PG_TEST_PASSWORDS"])
                        contexts, off_origin, page_errors = [], [], []
                        try:
                            def isolated_page():
                                context = browser.new_context(viewport={"width":width,"height":height},
                                                              service_workers="block")
                                contexts.append(context)
                                def local_only(route):
                                    parsed = urlsplit(route.request.url)
                                    if parsed.scheme == "http" and parsed.netloc == host:
                                        route.continue_()
                                    else:
                                        off_origin.append(True)
                                        route.abort()
                                context.route("**/*",local_only)
                                page = context.new_page()
                                page.on("pageerror",lambda _:page_errors.append(True))
                                page.goto(origin + "/workbench")
                                expect(page.locator("#heading")).to_have_text("Test the ride journey")
                                return page

                            def login(page, name, role):
                                page.locator("#username").select_option(name)
                                page.locator("#password").fill(passwords[name])
                                page.locator("#login button").click()
                                expect(page.locator("#identity")).to_have_text(name+" · "+role)
                                expect(page.locator("#session")).to_be_visible()
                                expect(page.locator("#session")).to_have_attribute("aria-busy","false")
                                self.assertEqual(page.locator("#password").input_value(),"")
                                self.assertTrue(page.evaluate(
                                    "localStorage.length === 0 && sessionStorage.length === 0"))

                            rider, driver, other = (isolated_page() for _ in range(3))
                            login(rider,"rider_one","passenger")
                            login(driver,"driver_one","driver")
                            expect(driver.locator("#vehicles option")).to_have_count(2)
                            login(other,"rider_two","passenger")
                            expect(rider.locator("#driver")).to_be_hidden()
                            expect(driver.locator("#passenger")).to_be_hidden()
                            rider.locator("#pickup").select_option("IAH")
                            rider.locator("#dropoff").select_option("Katy")
                            rider.locator("#delay").fill("5")
                            rider.locator("#request").click()
                            expect(rider.locator("#message")).to_contain_text("Request created")
                            expect(rider.locator("#ride-status")).to_have_text("REQUESTED")
                            expect(rider.locator("#ride-dropoff")).to_have_text("Katy")
                            expect(rider.locator("#readiness-panel")).to_be_hidden()
                            expect(rider.locator("#history-state")).to_contain_text("1 recent ride loaded")
                            ride = rider.locator("#ride-id").input_value()
                            self.assertTrue(ride)

                            # A separate driver's real UI publishes and accepts
                            # only the authorized invitation; no API stubs.
                            driver.locator("#location").select_option("IAH")
                            driver.locator("#publish").click()
                            expect(driver.locator("#message")).to_have_text("Location publication: UPDATED")
                            rider.locator("#discover").click()
                            expect(rider.locator("#message")).to_contain_text("1 invitations")
                            driver.locator("#invitations").click()
                            expect(driver.locator("#message")).to_have_text("1 active invitations.")
                            driver.locator("#invites").select_option(ride)
                            expect(driver.locator("#message")).to_have_text("Ride loaded.")
                            driver.locator("#fare").fill("7600")
                            driver.locator("#offer").click()
                            expect(driver.locator("#message")).to_contain_text("Offer recorded: $76.00")
                            rider.locator("#refresh").click()
                            expect(rider.locator("#message")).to_have_text("Ride refreshed.")
                            expect(rider.locator("#offers option")).to_have_count(2)
                            expect(rider.locator("#reserve")).to_be_disabled()
                            rider.locator("#offers").select_option(index=1)
                            expect(rider.locator("#offer-summary")).to_contain_text("Selected fare: $76.00 USD")
                            rider.locator("#reserve").click()
                            expect(rider.locator("#message")).to_have_text("RESERVED_TEST · AUTHORIZED_TEST")
                            expect(rider.locator("#payment-status")).to_have_text("AUTHORIZED_TEST")
                            expect(rider.locator("#discover")).to_be_disabled()
                            # Replacing a populated ride ID clears the previous
                            # actions, PIN and fare before any new lookup succeeds.
                            rider.locator("#ride-id").fill(uid())
                            expect(rider.locator("#detail")).to_be_hidden()
                            rider.locator("#refresh").click()
                            expect(rider.locator("#message")).to_have_text("NOT_FOUND")
                            expect(rider.locator("#detail")).to_be_hidden()
                            self.assertEqual(rider.locator("#payment-status").text_content(),"—")

                            # Other authenticated rider cannot access or list
                            # the ride. Check the actual server denial and UI.
                            other.locator("#history").click()
                            expect(other.locator("#message")).to_have_text("0 rides loaded.")
                            other.locator("#ride-id").fill(ride)
                            with other.expect_response(lambda r:r.url==origin+"/pg-preview/passenger_ride") as denied:
                                other.locator("#refresh").click()
                            self.assertEqual(denied.value.status,404)
                            expect(other.locator("#message")).to_have_text("NOT_FOUND")
                            expect(other.locator("#detail")).to_be_hidden()

                            # Post-hold history/re-login/cancel must not use
                            # the Redis discovery index, even when cache fails.
                            with patch.object(runtime._client,"eval",side_effect=AssertionError("Redis after hold")) as cache:
                                rider.locator("#logout").click()
                                expect(rider.locator("#message")).to_have_text("Signed out.")
                                expect(rider.locator("#detail")).to_be_hidden()
                                login(rider,"rider_one","passenger")
                                expect(rider.locator("#history-state")).to_contain_text("1 recent ride loaded")
                                rider.locator("#history").click()
                                expect(rider.locator("#message")).to_have_text("1 rides loaded.")
                                rider.locator("#rides").select_option(ride)
                                expect(rider.locator("#message")).to_have_text("Ride loaded.")
                                expect(rider.locator("#ride-status")).to_have_text("RESERVED_TEST")
                                expect(rider.locator("#discover")).to_be_disabled()
                                rider.locator("#passenger-cancel").click()
                                expect(rider.locator("#message")).to_have_text("CANCELED")
                                expect(rider.locator("#ride-status")).to_have_text("CANCELED")
                                expect(rider.locator("#payment-status")).to_have_text("—")
                                cache.assert_not_called()
                            with runtime.preview._db.transaction() as c:
                                self.assertEqual(c.execute("SELECT status,version FROM ride WHERE id=%s",(ride,)).fetchone(),
                                                 ("CANCELED",3))
                                self.assertEqual(c.execute("SELECT status FROM reservation WHERE ride_id=%s",(ride,)).fetchall(),
                                                 [("CANCELED",)])
                                self.assertEqual(c.execute("SELECT count(*) FROM capture_journal").fetchone()[0],0)
                                self.assertEqual(c.execute("SELECT count(*) FROM test_payment_authorization").fetchone()[0],1)
                            # Create a second, completed ride through real canonical
                            # protected commands, not fake HTTP responses or direct SQL
                            # writes. This fixture isolates the passenger receipt read.
                            run = runtime.preview.execute
                            passenger_token = run("login",{"username":"rider_one","password":passwords["rider_one"]})["token"]
                            driver_token = run("login",{"username":"driver_one","password":passwords["driver_one"]})["token"]
                            start = datetime.now(timezone.utc)+timedelta(seconds=25)
                            completed = run("request",{"key":uid(),"start":start.isoformat(),
                                "end":(start+timedelta(hours=1)).isoformat(),"seats":2},token=passenger_token)["ride_id"]
                            ctx = {"ride_id":completed,"version":1}
                            run("set_pickup",{**ctx,"pickup":"IAH","mode":"NEARBY"},token=passenger_token)
                            run("set_dropoff",{**ctx,"key":uid(),"dropoff":"HOU"},token=passenger_token)
                            lease = run("enable",{"consent_seconds":120,"online_seconds":60},token=driver_token)
                            run("publish_catalog",{"location":"IAH","epoch":lease["epoch"]},token=driver_token)
                            self.assertEqual(run("discover",{**ctx,"limit":1},token=passenger_token)["created"],1)
                            offer = run("offer",{**ctx,"key":uid(),"fare_cents":8150},token=driver_token)
                            held = run("reserve",{**ctx,"key":uid(),"offer_id":offer["offer_id"]},token=passenger_token)
                            self.assertEqual(held["payment_status"],"AUTHORIZED_TEST")
                            vehicle = run("driver_vehicles",{},token=driver_token)["vehicles"][0]["vehicle_id"]
                            run("assign",{"ride_id":completed,"version":2,"key":uid(),"vehicle_id":vehicle},token=driver_token)
                            run("arrive",{"ride_id":completed,"version":3,"key":uid()},token=driver_token)
                            pin = run("issue_pickup_pin",{"ride_id":completed,"version":4,"key":uid()},token=passenger_token)["pin"]
                            time.sleep(max(0,(start-datetime.now(timezone.utc)).total_seconds())+.08)
                            run("start_ride",{"ride_id":completed,"version":4,"key":uid(),"pin":pin},token=driver_token)
                            result = run("complete_ride",{"ride_id":completed,"version":5,"key":uid()},token=driver_token)
                            self.assertEqual(result["payment_status"],"CAPTURED_TEST")

                            # Re-login and read the stored, scoped completion from
                            # the real browser. A different ride clears the receipt.
                            rider.reload()
                            login(rider,"rider_one","passenger")
                            expect(rider.locator("#history-state")).to_contain_text("2 recent rides loaded")
                            rider.locator("#rides").select_option(completed)
                            expect(rider.locator("#ride-status")).to_have_text("COMPLETED_TEST")
                            rider.locator("#receipt").click()
                            expect(rider.locator("#receipt-panel")).to_be_visible()
                            expect(rider.locator("#receipt-amount")).to_have_text("$81.50 USD")
                            expect(rider.locator("#receipt-payment")).to_have_text("CAPTURED_TEST")
                            expect(rider.locator("#receipt-note")).to_contain_text("Simulated payment recorded")
                            self.assertTrue(rider.locator("#receipt-completed").text_content())
                            with runtime.preview._db.transaction() as c:
                                self.assertEqual(c.execute("SELECT side,cents FROM capture_journal_entry ORDER BY side").fetchall(),
                                                 [("CREDIT",8150),("DEBIT",8150)])
                            rider.locator("#rides").select_option(ride)
                            expect(rider.locator("#ride-status")).to_have_text("CANCELED")
                            expect(rider.locator("#receipt-panel")).to_be_hidden()
                            self.assertEqual(rider.locator("#receipt-amount").text_content(),"")

                            # Business B: configure and issue a code through
                            # the actual canonical adapter; passenger actions
                            # below use the real browser and HTTP transport.
                            from zoneinfo import ZoneInfo
                            settings={"name":"Synthetic Airport Service","booking_days":7,
                                      "notice_minutes":30,"buffer_minutes":15,"max_rides_per_day":10,
                                      "marketplace":"FILL_GAPS","workdays":[0,1,2,3,4,5,6],
                                      "day_start":"00:00","day_end":"23:59"}
                            cfg=run("configure",{"key":uid(),"expected_version":0,"body":settings},token=driver_token)
                            driver_id=cfg["driver_id"]
                            code=run("issue_code",{"key":uid(),"hours":24},token=driver_token)["code"]
                            expect(rider.locator("#business-state")).to_have_text("No connected driver businesses.")
                            rider.locator("#business-code").fill(code)
                            rider.locator("#business-join").click()
                            expect(rider.locator("#message")).to_have_text("Enter a code and confirm your consent.")
                            rider.locator("#business-consent").check()
                            rider.locator("#business-join").click()
                            expect(rider.locator("#message")).to_have_text("Business membership: ACTIVE")
                            expect(rider.locator("#business-list")).to_contain_text(settings["name"])
                            self.assertEqual(rider.locator("#business-code").input_value(),"")
                            expect(rider.locator("#business-consent")).not_to_be_checked()
                            self.assertTrue(rider.evaluate("localStorage.length === 0 && sessionStorage.length === 0"))
                            other.locator("#business-code").fill(code)
                            other.locator("#business-consent").check()
                            with other.expect_response(lambda r:r.url==origin+"/pg-preview/join") as denied:
                                other.locator("#business-join").click()
                            self.assertEqual(denied.value.status,409)
                            expect(other.locator("#message")).to_have_text("CODE_USED")
                            expect(other.locator("#business-state")).to_have_text("No connected driver businesses.")
                            customer=run("customers",{"limit":10,"after":None},token=driver_token)["customers"][0]
                            t=(datetime.now(ZoneInfo("America/Chicago"))+timedelta(days=1)).replace(hour=10,minute=0,second=0,microsecond=0)
                            def make_proposal(start):
                                return run("propose",{"key":uid(),"rider":customer["rider_id"],
                                    "start":start.isoformat(),"end":(start+timedelta(hours=1)).isoformat(),
                                    "seats":2,"fare_cents":7800},token=driver_token)
                            accepted=make_proposal(t)
                            declined=make_proposal(t+timedelta(hours=2))
                            rider.locator("#business-refresh").click()
                            expect(rider.locator("#message")).to_have_text("Driver businesses and proposals refreshed.")
                            other.locator("#business-refresh").click()
                            expect(other.locator("#business-proposals")).to_have_text("No ride proposals.")
                            expect(other.locator("#business-proposals [data-proposal]")).to_have_count(0)
                            row=rider.locator('[data-proposal="'+accepted["proposal_id"]+'"]')
                            expect(row).to_contain_text("Proposed fare $78.00 USD")
                            rider.once("dialog",lambda d:d.accept())
                            row.get_by_role("button",name="Confirm request").click()
                            expect(rider.locator("#message")).to_contain_text("Proposal: CONFIRMED")
                            expect(rider.locator("#ride-status")).to_have_text("REQUESTED")
                            expect(rider.locator("#missing-pickup")).to_be_visible()
                            expect(rider.locator("#discover")).to_be_disabled()
                            confirmed_id=rider.locator("#ride-id").input_value()
                            rider.locator("#proposal-pickup").select_option("IAH")
                            rider.locator("#proposal-save-pickup").click()
                            expect(rider.locator("#message")).to_have_text("Pickup saved. Continue with driver discovery.")
                            expect(rider.locator("#ride-pickup")).to_have_text("IAH")
                            expect(rider.locator("#discover")).to_be_enabled()
                            expect(rider.locator("#missing-pickup")).to_be_hidden()
                            expect(rider.locator("#save-preference")).to_be_disabled()
                            row=rider.locator('[data-proposal="'+declined["proposal_id"]+'"]')
                            rider.once("dialog",lambda d:d.accept())
                            row.get_by_role("button",name="Decline proposal").click()
                            expect(rider.locator("#message")).to_have_text("Proposal: DECLINED")
                            expect(row).to_contain_text("Proposal: DECLINED")
                            rider.locator("#delay").fill("120")
                            rider.locator("#request").click()
                            expect(rider.locator("#message")).to_contain_text("Request created")
                            preferred_id=rider.locator("#ride-id").input_value()
                            rider.locator("#preferred-driver").select_option(driver_id)
                            rider.locator("#preferred-policy").select_option("FIRST")
                            rider.once("dialog",lambda d:d.accept())
                            rider.locator("#save-preference").click()
                            expect(rider.locator("#message")).to_have_text("Driver preference recorded: FIRST")
                            expect(rider.locator("#save-preference")).to_be_disabled()
                            rider.locator("#logout").click()
                            expect(rider.locator("#message")).to_have_text("Signed out.")
                            expect(rider.locator("#business-list [data-driver]")).to_have_count(0)
                            login(rider,"rider_one","passenger")
                            expect(rider.locator("#business-list")).to_contain_text(settings["name"])
                            expect(rider.locator('[data-proposal="'+accepted["proposal_id"]+'"]')).to_contain_text("CONFIRMED")
                            rider.once("dialog",lambda d:d.accept())
                            rider.get_by_role("button",name="Leave "+settings["name"]).click()
                            expect(rider.locator("#message")).to_have_text("Business membership: LEFT")
                            expect(rider.locator("#business-state")).to_have_text("No connected driver businesses.")
                            with runtime.preview._db.transaction() as c:
                                self.assertEqual(c.execute("SELECT status FROM business_customer WHERE driver_id=%s AND rider_id=%s",
                                                           (driver_id,customer["rider_id"])).fetchone()[0],"LEFT")
                                confirmed_row=c.execute("SELECT status,ride_id FROM business_proposal WHERE id=%s",
                                                        (accepted["proposal_id"],)).fetchone()
                                self.assertEqual((confirmed_row[0],str(confirmed_row[1])),("CONFIRMED",confirmed_id))
                                self.assertEqual(c.execute("SELECT status,ride_id FROM business_proposal WHERE id=%s",
                                                           (declined["proposal_id"],)).fetchone(),("DECLINED",None))
                                self.assertEqual(c.execute("SELECT policy FROM ride_driver_preference WHERE ride_id=%s",
                                                           (confirmed_id,)).fetchone()[0],"ONLY")
                                self.assertEqual(c.execute("SELECT policy FROM ride_driver_preference WHERE ride_id=%s",
                                                           (preferred_id,)).fetchone()[0],"FIRST")
                                self.assertEqual(c.execute("SELECT count(*) FROM reservation WHERE ride_id IN (%s,%s)",
                                                           (confirmed_id,preferred_id)).fetchone()[0],0)
                                self.assertEqual(c.execute("SELECT count(*) FROM capture_journal").fetchone()[0],1)

                            # No overflow or JS errors at either viewport.
                            for page in (rider,driver,other):
                                self.assertTrue(page.evaluate(
                                    "document.documentElement.scrollWidth <= innerWidth"))
                            self.assertFalse(off_origin,"Unexpected external browser request")
                            self.assertFalse(page_errors,"Browser JavaScript error")
                        finally:
                            for context in reversed(contexts):
                                context.close()
            finally:
                browser.close()


def load_tests(loader, tests, pattern):
    return unittest.TestSuite(PreviewCompositionTests(n) for n in sorted(vars(PreviewCompositionTests))
                              if n.startswith("test_"))
