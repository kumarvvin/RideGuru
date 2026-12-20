# SPDX-License-Identifier: AGPL-3.0-only
import concurrent.futures
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from backend.app import Problem
from backend.community_market import DEMO_ACTORS
from backend.community_store import SQLiteMarket

class DurableMarketTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/"market.sqlite3"
        self.now=datetime(2026,12,16,18,tzinfo=timezone.utc)
        self.market=self.reopen()

    def reopen(self):
        return SQLiteMarket(self.path,lambda:self.now)

    def call(self, actor, method, path, body=None, market=None):
        return (market or self.market).dispatch(method,path,DEMO_ACTORS.get(actor),body or {})[1]

    def payload(self,key="ride-00001"):
        return dict(request_id=key,airport="IAH",zone="Katy",direction="TO_AIRPORT",
                    pickup_at=(self.now+timedelta(hours=2)).isoformat(),vehicle="SEDAN",seats=2,bags=2)

    def create(self,actor="rider-a",key="ride-00001"):
        return self.call(actor,"POST","/requests",self.payload(key))

    def invite(self,driver="driver-a"):
        return self.call(driver,"GET","/invitations")[0]

    def offer(self,driver="driver-a",key="offer-0001"):
        i=self.invite(driver)
        return self.call(driver,"POST",f"/invitations/{i['invitation_id']}/bid",
                         dict(request_id=key,driver_fare_cents=7500))

    def accept(self,r,o,actor="rider-a",market=None):
        return self.call(actor,"POST",f"/requests/{r['id']}/accept",{"offer_id":o["offer_id"]},market)

    def set_availability(self,driver,active,key="consent-0001"):
        old=self.call(driver,"GET","/availability")
        body=dict(request_id=key,expected_version=old["version"],available=active,
                  until=(self.now+timedelta(days=1)).isoformat() if active else None)
        return self.call(driver,"POST","/availability",body),body

    def test_restart_replays_original_and_action_keys(self):
        r=self.create();o=self.offer();a=self.accept(r,o)
        self.market=self.reopen()
        self.assertEqual(self.create()["id"],r["id"])
        self.assertEqual(self.offer_replay(o,r),o["offer_id"])
        self.assertEqual(self.accept(r,o),a)
        body=dict(request_id="cancel-0001",expected_version=a["version"])
        first=self.call("rider-a","POST",f"/requests/{r['id']}/cancel",body)
        self.market=self.reopen()
        self.assertEqual(first,self.call("rider-a","POST",f"/requests/{r['id']}/cancel",body))
        self.assertEqual(first["status"],"CANCELLED")
        self.assertEqual(self.call("rider-b","GET","/requests"),[])

    def offer_replay(self,o,r):
        with sqlite3.connect(self.path) as db:
            import json
            row=db.execute("SELECT payload FROM entities WHERE bucket='_offers' AND entity_key=?",(o["offer_id"],)).fetchone()
            iid=json.loads(row[0])["invitation"]
        return self.call("driver-a","POST",f"/invitations/{iid}/bid",
                         dict(request_id="offer-0001",driver_fare_cents=7500))["offer_id"]

    def test_competing_accepts_are_atomic_across_connections(self):
        r=self.create();a=self.offer();b=self.offer("driver-b","offer-0002")
        markets=[self.reopen(),self.reopen()]
        def attempt(i):
            try:return self.accept(r,[a,b][i],market=markets[i])["driver"]
            except Problem as e:
                self.assertEqual(e.status,409)
                return None
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            result=list(pool.map(attempt,range(2)))
        self.assertEqual(sum(x is not None for x in result),1)
        self.assertEqual(sum(len(self.call(d,"GET","/assignments")) for d in ("driver-a","driver-b")),1)

    def test_concurrent_duplicate_request(self):
        def attempt(_):
            return self.call("rider-a","POST","/requests",self.payload(),self.reopen())["id"]
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            ids=list(pool.map(attempt,range(4)))
        self.assertEqual(len(set(ids)),1)
        self.assertEqual(len(self.call("rider-a","GET","/requests")),1)

    def test_rollback_after_all_writes_and_outbox_insert(self):
        # Requests save through _save_changes (only what changed); fail right after it writes.
        save=self.market._save_changes
        def crash(*args):
            save(*args)
            raise RuntimeError("injected failure")
        with patch.object(self.market,"_save_changes",side_effect=crash):
            with self.assertRaises(RuntimeError):self.create()
        self.market=self.reopen()
        self.assertEqual(self.call("rider-a","GET","/requests"),[])
        self.assertEqual(self.call("reviewer","GET","/ops-status")["audit_events"],0)
        self.assertEqual(self.create()["status"],"REQUESTED")

    def test_outbox_atomic_idempotent_delivery_and_role(self):
        self.create();self.offer()
        with self.assertRaises(Problem):
            self.call("driver-a","POST","/dispatch-cycle")
        before=self.call("reviewer","GET","/ops-status")
        self.assertGreater(before["outbox_pending"],0)
        result=self.call("reviewer","POST","/dispatch-cycle")
        self.assertEqual(result["outbox_pending"],0)
        self.assertEqual(result["audit_events"],result["outbox_delivered"])
        self.market=self.reopen()
        second=self.call("reviewer","POST","/dispatch-cycle")
        self.assertEqual(second["local_deliveries"],0)
        self.assertEqual(second["outbox_delivered"],result["outbox_delivered"])

    def test_offline_removes_offer_and_persists(self):
        r=self.create();o=self.offer();status,body=self.set_availability("driver-a",False)
        self.assertFalse(status["effective"])
        self.market=self.reopen()
        self.assertFalse(self.call("driver-a","GET","/availability")["effective"])
        self.assertEqual(self.call("driver-a","POST","/availability",body),status)
        self.assertEqual(self.call("driver-a","GET","/invitations"),[])
        self.assertEqual(self.call("rider-a","GET",f"/requests/{r['id']}/offers"),[])
        with self.assertRaises(Problem):self.accept(r,o)
        with self.assertRaises(Problem):self.set_availability("driver-unverified",True)

    def test_offline_preserves_confirmed_ride_and_no_new_invites(self):
        r=self.create();self.accept(r,self.offer())
        self.set_availability("driver-a",False)
        self.assertEqual(self.call("driver-a","GET","/assignments")[0]["id"],r["id"])
        self.create("rider-b","ride-00002")
        self.assertEqual(self.call("driver-a","GET","/invitations"),[])

    def test_bounded_retry_persists_across_restart(self):
        self.set_availability("driver-a",False);self.set_availability("driver-b",False)
        r=self.create()
        self.assertEqual(r["dispatch_rounds"],1)
        self.assertEqual(self.call("reviewer","POST","/dispatch-cycle")["retried"],0)
        self.now+=timedelta(minutes=10)
        self.assertEqual(self.call("reviewer","POST","/dispatch-cycle")["retried"],1)
        self.market=self.reopen()
        self.now+=timedelta(minutes=10)
        self.assertEqual(self.call("reviewer","POST","/dispatch-cycle")["retried"],1)
        self.now+=timedelta(minutes=20)
        self.assertEqual(self.call("reviewer","POST","/dispatch-cycle")["retried"],0)
        # Three rounds used. Pickup is 80 minutes away: too close for another automatic
        # window, but the rider may still ask again (#43). Within an hour, support takes over.
        ride=self.call("rider-a","GET","/requests")[0]
        self.assertEqual((ride["dispatch_status"],ride.get("search_again_available"),ride.get("next_search_at")),
                         ("AWAITING_RETRY",True,None))
        self.now+=timedelta(minutes=25)
        self.assertEqual(self.call("rider-a","GET","/requests")[0]["dispatch_status"],"SUPPORT_REQUIRED")

    def test_retry_newly_available_and_expired_consent(self):
        self.set_availability("driver-a",False);self.set_availability("driver-b",False)
        r=self.create()
        self.set_availability("driver-a",True,"consent-0002")
        self.now+=timedelta(minutes=10)
        self.call("reviewer","POST","/dispatch-cycle")
        self.assertEqual(len(self.call("driver-a","GET","/invitations")),1)
        self.assertEqual(self.call("rider-a","GET","/requests")[0]["dispatch_rounds"],2)
        self.assertEqual(self.call("driver-b","GET","/invitations"),[])
        self.now+=timedelta(days=1)
        self.assertFalse(self.call("driver-a","GET","/availability")["effective"])

    def test_unknown_schema_never_overwritten(self):
        with sqlite3.connect(self.path) as db:db.execute("PRAGMA user_version=99")
        with self.assertRaises(RuntimeError):self.reopen()
        with sqlite3.connect(self.path) as db:self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0],99)
