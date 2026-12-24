# SPDX-License-Identifier: AGPL-3.0-only
"""Internal composition slice only; actual transport/browser tests will follow."""
from datetime import datetime, timedelta, timezone
import json
import secrets
import unittest
import time
from unittest.mock import patch

import test_pg_redis_dispatch as dispatch
from backend.postgres_protected_preview import PostgresProtectedPreview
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
        o = run("offer",{**ctx,"key":uid(),"fare_cents":7500},token=driver)
        view = run("passenger_ride",{"ride_id":ride},token=rider)
        self.assertEqual([x["offer_id"] for x in view["offers"]],[o["offer_id"]])
        json.dumps(view)  # transport-ready timestamps, no raw database values.
        held = run("reserve",{**ctx,"key":uid(),"offer_id":o["offer_id"]},token=rider)
        self.assertEqual(held["status"],"RESERVED_TEST")
        self.assertEqual(run("driver_invitations",{},token=driver)["invitations"],[])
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
        with self.db.transaction() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM capture_journal").fetchone()[0], 0)
        preview = PostgresProtectedPreview(self.connect, self.schema, self.geo, pickup_key=pickup_key)
        run = preview.execute
        completed = run("complete_ride",complete,token=driver)
        self.assertEqual(completed["payment_status"],"CAPTURED_TEST")
        self.assertEqual(run("complete_ride",complete,token=driver), completed)
        self.assertEqual(run("completion_status",{"ride_id":ride},token=rider),completed)
        self.assertEqual(run("reserve",reserve,token=rider)["payment_status"],"CAPTURED_TEST")
        self.err("NOT_FOUND", lambda:run("completion_status",{"ride_id":ride},token=self.tokens[self.other]))
        self.assertEqual(run("discover", {"ride_id":ride,"version":6,"limit":1}, token=rider)["source"], "PHASE_SKIPPED")
        self.assertEqual(self.cache.calls,calls)
        with self.db.transaction() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM test_payment_authorization").fetchone()[0], 1)
            self.assertEqual(c.execute("SELECT count(*) FROM capture_journal").fetchone()[0], 1)
            self.assertEqual(c.execute("SELECT side,cents FROM capture_journal_entry ORDER BY side").fetchall(),
                             [("CREDIT",7500),("DEBIT",7500)])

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


def load_tests(loader, tests, pattern):
    return unittest.TestSuite(PreviewCompositionTests(n) for n in sorted(vars(PreviewCompositionTests))
                              if n.startswith("test_"))
