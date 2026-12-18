# SPDX-License-Identifier: AGPL-3.0-only
"""Masked contact (sandbox): only the trip's rider and driver, only during the trip, contact details hidden."""
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from backend.app import Problem
from backend.community_market import DEMO_ACTORS, CommunityMarket
from backend.community_store import SQLiteMarket
from backend.trip_contact import mask


class TripContact(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 18, 12, tzinfo=timezone.utc)
        self.market = CommunityMarket(lambda: self.now)
        self.n = 0

    def key(self):
        self.n += 1
        return f"contact-test-{self.n:04d}"

    def call(self, actor, path, body=None):
        return self.market.dispatch("POST" if body is not None else "GET", path, DEMO_ACTORS[actor], body or {})

    def ride(self):
        r = self.call("rider-a", "/requests", dict(request_id=self.key(), airport="IAH", zone="Katy", direction="TO_AIRPORT",
                                                   pickup_at=(self.now + timedelta(minutes=60)).isoformat(), vehicle="SEDAN", seats=1, bags=1))[1]
        inv = next(i for i in self.call("driver-a", "/invitations")[1] if i["zone"] == "Katy")
        offer = self.call("driver-a", f"/invitations/{inv['invitation_id']}/bid", dict(request_id=self.key(), driver_fare_cents=inv["suggested_fare_cents"]))[1]
        self.call("rider-a", f"/requests/{r['id']}/accept", dict(offer_id=offer["offer_id"]))
        return r["id"]

    def bad(self, status, fn):
        with self.assertRaises(Problem) as err:
            fn()
        self.assertEqual(err.exception.status, status)

    def test_rider_and_driver_message_each_other(self):
        rid = self.ride()
        status, sent = self.call("rider-a", f"/requests/{rid}/messages", {"request_id": self.key(), "text": "  I'm at   door 4  "})
        self.assertEqual(status, 201)
        self.assertEqual(sent["messages"][0]["text"], "I'm at door 4")
        self.call("driver-a", f"/requests/{rid}/messages", {"request_id": self.key(), "text": "Two minutes away"})
        view = self.call("driver-a", f"/requests/{rid}/messages")[1]
        self.assertEqual([(m["from"], m["mine"]) for m in view["messages"]], [("RIDER", False), ("DRIVER", True)])
        self.assertTrue(view["can_send"])

    def test_contact_details_are_hidden(self):
        self.assertEqual(mask("call me at 713-555-0142 or a.b@example.com")[0], "call me at [number hidden] or [email hidden]")
        self.assertEqual(mask("door 4, gate B12, $25")[1], False)
        rid = self.ride()
        _, res = self.call("rider-a", f"/requests/{rid}/messages", {"request_id": self.key(), "text": "text me +1 (281) 555 0199"})
        self.assertTrue(res["masked"])
        self.assertNotIn("0199", str(self.market._messages))

    def test_only_this_trips_people(self):
        rid = self.ride()
        self.bad(404, lambda: self.call("rider-b", f"/requests/{rid}/messages"))
        self.bad(404, lambda: self.call("driver-b", f"/requests/{rid}/messages", {"request_id": self.key(), "text": "hi"}))
        self.bad(404, lambda: self.call("driver-b", f"/requests/{rid}/call", {"request_id": self.key()}))

    def test_only_during_an_active_trip(self):
        r = self.call("rider-a", "/requests", dict(request_id=self.key(), airport="IAH", zone="Katy", direction="TO_AIRPORT",
                                                   pickup_at=(self.now + timedelta(minutes=60)).isoformat(), vehicle="SEDAN", seats=1, bags=1))[1]
        self.bad(409, lambda: self.call("rider-a", f"/requests/{r['id']}/messages", {"request_id": self.key(), "text": "hello?"}))

    def test_retry_is_safe(self):
        rid = self.ride()
        body = {"request_id": self.key(), "text": "On my way"}
        self.assertEqual(self.call("driver-a", f"/requests/{rid}/messages", body)[0], 201)
        self.assertEqual(self.call("driver-a", f"/requests/{rid}/messages", body)[0], 200)
        self.assertEqual(len(self.market._messages[rid]), 1)
        self.bad(409, lambda: self.call("driver-a", f"/requests/{rid}/messages", {**body, "text": "Something else"}))

    def test_message_length(self):
        rid = self.ride()
        for text in ("", "   ", "x" * 281):
            self.bad(400, lambda: self.call("rider-a", f"/requests/{rid}/messages", {"request_id": self.key(), "text": text}))

    def test_masked_call_gives_a_test_proxy_number(self):
        rid = self.ride()
        status, call = self.call("rider-a", f"/requests/{rid}/call", {"request_id": self.key()})
        self.assertEqual((status, call["delivery"]), (200, "SANDBOX"))
        self.assertRegex(call["proxy_number"], r"^\+1713555(01\d\d)$")
        again = self.call("rider-a", f"/requests/{rid}/call", {"request_id": self.key()})[1]
        self.assertEqual(again["proxy_number"], call["proxy_number"], "stable per ride and caller")
        seen = self.call("driver-a", f"/requests/{rid}/messages")[1]["messages"]
        self.assertEqual([(m["kind"], m["from"]) for m in seen], [("CALL", "RIDER"), ("CALL", "RIDER")])

    def test_messages_persist(self):
        with tempfile.TemporaryDirectory() as folder:
            store = SQLiteMarket(Path(folder) / "demo.sqlite3", lambda: self.now)
            self.market = store
            rid = self.ride()
            store.dispatch("POST", f"/requests/{rid}/messages", DEMO_ACTORS["rider-a"], {"request_id": self.key(), "text": "Blue jacket"})
            again = SQLiteMarket(Path(folder) / "demo.sqlite3", lambda: self.now)
            self.assertEqual(again.dispatch("GET", f"/requests/{rid}/messages", DEMO_ACTORS["driver-a"], {})[1]["messages"][0]["text"], "Blue jacket")


if __name__ == "__main__":
    unittest.main()


class SignedInContact(unittest.TestCase):
    def test_signed_in_server_serves_contact(self):
        from tests.test_community_pilot import PilotTests
        case = PilotTests("setUp")  # borrow its signed-in fixtures
        case.setUp()
        try:
            r = case.assigned()
            res = case.post("rider-test", f"/requests/{r['id']}/messages", {"request_id": case.token(), "text": "Gate 3"}, 201)
            self.assertEqual(res["messages"][0]["text"], "Gate 3")
            seen = case.get("driver-test", f"/requests/{r['id']}/messages")
            self.assertEqual([m["from"] for m in seen["messages"]], ["RIDER"])
            call = case.post("driver-test", f"/requests/{r['id']}/call", {"request_id": case.token()})
            self.assertEqual(call["delivery"], "SANDBOX")
            case.register("rider-other", "passenger")
            code, _ = case.result("rider-other", "GET", f"/requests/{r['id']}/messages")
        except Problem as err:
            code = err.status
        finally:
            case.doCleanups()
        self.assertEqual(code, 404)
