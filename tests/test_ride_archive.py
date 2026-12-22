# SPDX-License-Identifier: AGPL-3.0-only
"""Finished rides leave the working set without changing what anyone sees."""
import json
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import data_layer_benchmark as bench  # noqa: E402
from backend.community_market import DEMO_ACTORS  # noqa: E402
from backend.app import Problem  # noqa: E402
from backend.community_store import SQLiteMarket  # noqa: E402

CONTRACT = json.loads((ROOT / "docs/api/app-openapi.json").read_text())
READS = sorted({p for p, ops in CONTRACT["paths"].items() if "get" in ops and "{" not in p} | {
    "/public/ledger", "/admin/overview", "/admin/rides", "/admin/people", "/admin/me", "/recovery-desk",
    "/ops-status", "/support-cases", "/safety-cases"})


def everything(store):
    """Every read endpoint, for every demo identity: (status, body)."""
    seen = {}
    for who, actor in sorted(DEMO_ACTORS.items()):
        for path in READS:
            try:
                status, body = store.dispatch("GET", path, actor, None)
            except Problem as e:
                status, body = e.args[0], str(e.args[1])
            if path == "/ops-status" and status < 400:
                body = {k: v for k, v in body.items() if k not in ("outbox_pending", "outbox_delivered")}
            seen[who, path] = (status, json.loads(json.dumps(body, sort_keys=True, default=str)))
    return seen


class RideArchive(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "market.sqlite3"
        self.clock = bench.Clock()
        self.store = SQLiteMarket(self.path, clock=self.clock)
        bench.seed(self.store, self.clock, 12, 0)
        # A ride that was cancelled, and one still booked for later.
        live = []
        for n, ahead in ((90, 6), (91, 200)):
            status, out = self.store.dispatch("POST", "/itineraries", DEMO_ACTORS["rider-b"], {
                "request_id": f"archive-test-{n:04d}", "origin_id": "v1-katy-0", "destination_id": "v1-iah-0",
                "pickup_at": (self.clock.now + timedelta(hours=ahead)).isoformat(), "return_at": None,
                "vehicle": "SEDAN", "seats": 1, "bags": 1, "pickup_note": "Test gate code"})  # a note doesn't keep a ride live (#91)
            self.assertEqual(status, 201, out)
            live.append(out["ride_ids"][0])
        ride = next(r for r in self.store.dispatch("GET", "/requests", DEMO_ACTORS["rider-b"], None)[1] if r["id"] == live[0])
        status, out = self.store.dispatch("POST", f"/requests/{live[0]}/cancel", DEMO_ACTORS["rider-b"],
                                          {"request_id": "archive-cancel-01", "expected_version": ride["version"]})
        self.assertEqual(status, 200, out)
        self.upcoming = live[1]
        self.clock.now += timedelta(days=3)

    def tearDown(self):
        self.tmp.cleanup()

    def entities(self):
        return len(self.store._cache.m._requests) if self.store._cache else None

    def test_archiving_changes_nothing_anyone_sees(self):
        before = everything(self.store)
        moved = self.store.archive_now()
        self.assertGreaterEqual(moved, 12)
        self.assertIn(self.upcoming, self.store._cache.m._requests, "future rides stay live")
        self.assertEqual(len(self.store._cache.m._requests), 1)
        after = everything(self.store)
        diff = [k for k in before if before[k] != after[k]]
        self.assertEqual(diff, [], f"changed after archiving: {diff[:3]} {[(before[k], after[k]) for k in diff[:1]]}")
        reopened = everything(SQLiteMarket(self.path, clock=self.clock))
        diff = [k for k in before if before[k] != reopened[k]]
        self.assertEqual(diff, [], f"changed after restart: {diff[:3]}")

    def test_opening_an_archived_ride_brings_it_back(self):
        old = self.store.dispatch("GET", "/requests", DEMO_ACTORS["rider-a"], None)[1][0]
        self.store.archive_now()
        self.assertNotIn(old["id"], self.store._cache.m._requests)
        status, offers = self.store.dispatch("GET", f"/requests/{old['id']}/offers", DEMO_ACTORS["rider-a"], None)
        self.assertEqual(status, 200, offers)
        self.assertEqual(self.store._cache.m._requests[old["id"]]["status"], "COMPLETED")
        self.assertIn(old["id"], self.store._cache.m._requests)
        # And it goes back to the archive on the next pass, without duplicates.
        self.store.archive_now()
        rows = self.store.dispatch("GET", "/requests", DEMO_ACTORS["rider-a"], None)[1]
        self.assertEqual(len([r for r in rows if r["id"] == old["id"]]), 1)

    def test_rides_needing_attention_stay_live(self):
        m = self.store._cache.m if self.store._cache else None
        self.store.dispatch("GET", "/requests", DEMO_ACTORS["rider-a"], None)
        m = self.store._cache.m
        unpaid = next(iter(r for r in m._requests.values() if r["status"] == "COMPLETED"))
        with self.store.transaction() as db:   # mark one ride as in-app and unpaid
            c = self.store._current(db)
            r = c.m._requests[unpaid["id"]]
            r.setdefault("locked_pricing", {})["collection"] = "IN_APP"
            r["collection_status"] = "DUE"
            self.store._save_changes(db, c)
        self.store.archive_now()
        self.assertIn(unpaid["id"], self.store._cache.m._requests)


if __name__ == "__main__":
    unittest.main()
