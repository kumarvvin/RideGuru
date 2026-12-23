# SPDX-License-Identifier: AGPL-3.0-only
"""#134 operations workbench: search, filters and pages over live and archived rides; people with no
trips; the dashboard's counts; the ride detail and its allowed actions. Synthetic data only."""
import sqlite3
import tempfile
import unittest
import uuid
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from backend.app import Problem
from backend.community_market import DEMO_ACTORS, CommunityMarket
from backend.community_store import SQLiteMarket, _Archive
from backend.ops_workbench import booking_ref

NOW = datetime(2026, 12, 21, 18, 0, tzinfo=timezone.utc)      # noon in Houston
A = DEMO_ACTORS.__getitem__
ARCHIVED, LIVE_DONE = 240, 12


def call(m, who, path, method="GET", body=None):
    try:
        return m.dispatch(method, path, A(who), body)
    except Problem as e:
        return e.status, e.message if hasattr(e, "message") else str(e)


class Fixture:
    """A SQLite demo store with ARCHIVED finished rides in the archive and a live working set."""

    def __init__(self, tmp):
        self.clock = [NOW - timedelta(days=60)]
        self.m = SQLiteMarket(Path(tmp) / "ops.sqlite3", clock=lambda: self.clock[0], mode="demo")
        pickup = (self.clock[0] + timedelta(hours=3)).isoformat()
        status, _ = self.m.dispatch("POST", "/itineraries", A("rider-a"), {"request_id": "ops-fixture-0001", "origin_id": "v1-katy-0",
                                    "destination_id": "v1-iah-0", "pickup_at": pickup, "return_at": None, "vehicle": "SEDAN", "seats": 1, "bags": 1})
        assert status == 201, status
        self.ids = {}

        def make(m):
            first = next(iter(m._requests))
            template = deepcopy(m._requests[first])
            for n in range(ARCHIVED):
                rid = first if n == 0 else str(uuid.uuid4())     # the booked ride is one of them (its itinerary points at it)
                at = NOW - timedelta(days=50) + timedelta(hours=4 * n)
                r = deepcopy(template)
                status = ("COMPLETED", "CANCELLED", "EXPIRED")[n % 3]
                r.update(id=rid, pickup_at=at.isoformat(), status=status, version=3,
                         passenger=("rider-a", "rider-b")[n % 2], vehicle=("SEDAN", "XL")[n % 2])
                if status == "COMPLETED":
                    r.update(driver="driver-b", completed_at=(at + timedelta(hours=1)).isoformat(), collection_status="COLLECTED",
                             locked_pricing={**(r.get("locked_pricing") or {}), "collection": "DIRECT", "total_cents": 4000,
                                             "driver_payout_cents": 4000, "owed_to_coop_cents": 300, "app_fee_cents": 0})
                m._requests[rid] = r
                self.ids.setdefault(status, []).append(rid)
            self.template = template
            return 200, None
        self.m._execute("/fixture", make)
        self.clock[0] = NOW
        moved = self.m.archive_now()
        assert moved == ARCHIVED, moved

        def live(m):
            def add(key, status, at, **extra):
                rid = str(uuid.uuid4())
                r = deepcopy(self.template)
                r.update(id=rid, pickup_at=at.isoformat(), status=status, version=2, **extra)
                m._requests[rid] = r
                self.ids[key] = self.ids.get(key, []) + [rid]
            for n in range(LIVE_DONE):   # finished today: not archived yet
                add("today_done", "COMPLETED" if n % 2 else "CANCELLED", NOW - timedelta(hours=1 + n * 0.25),
                    **({"driver": "driver-b", "completed_at": NOW.isoformat(), "collection_status": "COLLECTED",
                        "locked_pricing": {"collection": "DIRECT", "total_cents": 4000}} if n % 2 else {}))
            add("late", "ASSIGNED", NOW - timedelta(minutes=20), driver="driver-a")
            add("recovery", "RECOVERY_PENDING", NOW + timedelta(hours=2), recovery_status="SUPPORT_REQUIRED")
            add("moving", "IN_PROGRESS", NOW - timedelta(minutes=30), driver="driver-c")
            add("waiting", "REQUESTED", NOW + timedelta(hours=5), passenger="rider-b")
            return 200, None
        self.m._execute("/fixture", live)

    def get(self, who, path):
        return self.m.dispatch("GET", path, A(who), None)[1]


class WorkbenchSearch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.f = Fixture(cls.tmp.name)
        cls.total = ARCHIVED + LIVE_DONE + 4

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_every_page_together_is_every_ride_once_newest_first(self):
        seen, offset = [], 0
        while True:
            page = self.f.get("staff-support", f"/admin/rides/search?limit=100&offset={offset}")
            self.assertEqual(page["total"], self.total)
            self.assertTrue(page["complete"])
            seen += page["items"]
            offset += 100
            if offset >= page["total"]:
                break
        ids = [r["id"] for r in seen]
        self.assertEqual(len(ids), self.total)
        self.assertEqual(len(set(ids)), self.total, "no ride twice")
        times = [datetime.fromisoformat(r["pickup_at"]) for r in seen]
        self.assertEqual(times, sorted(times, reverse=True))
        self.assertEqual(sum(r["archived"] for r in seen), ARCHIVED)

    def test_filters_count_correctly_across_live_and_archive(self):
        page = self.f.get("staff-support", "/admin/rides/search?status=COMPLETED&limit=5")
        self.assertEqual(page["total"], ARCHIVED // 3 + LIVE_DONE // 2)
        self.assertEqual(page["archived"], ARCHIVED // 3)
        self.assertTrue(all(r["status"] == "COMPLETED" for r in page["items"]))
        xl = self.f.get("staff-support", "/admin/rides/search?vehicle=XL&limit=100")
        self.assertEqual(xl["archived"], ARCHIVED // 2)
        rider = self.f.get("staff-support", "/admin/rides/search?q=rider-b&status=CANCELLED,EXPIRED&limit=1")
        expect = sum(1 for n in range(ARCHIVED) if n % 2 == 1 and n % 3 in (1, 2))
        self.assertEqual(rider["archived"], expect)
        day = (NOW - timedelta(days=50)).astimezone(timezone(timedelta(hours=-6))).date().isoformat()
        one = self.f.get("staff-support", f"/admin/rides/search?from={day}&to={day}&limit=100")
        self.assertTrue(1 <= one["total"] <= 6, one["total"])
        self.assertTrue(all(r["pickup_at"][:10] in (day, (NOW - timedelta(days=49)).date().isoformat()) for r in one["items"]))

    def test_late_and_recovery_are_flagged_and_first_in_their_filter(self):
        late = self.f.get("staff-ops", "/admin/rides/search?flag=late")
        self.assertEqual([r["id"] for r in late["items"]], self.f.ids["late"])
        self.assertEqual(late["archived"], 0)
        rec = self.f.get("staff-ops", "/admin/rides/search?flag=recovery")
        self.assertEqual([r["id"] for r in rec["items"]], self.f.ids["recovery"])
        self.assertIn("no_driver", rec["items"][0]["flags"])
        first = self.f.get("staff-ops", "/admin/rides/search?limit=3")["items"]
        self.assertIn(self.f.ids["recovery"][0], [r["id"] for r in first], "newest pickups first: recovery visible on page one")

    def test_reference_finds_an_archived_ride_and_survives_a_restart(self):
        rid = self.f.ids["COMPLETED"][7]
        ref = booking_ref(rid)
        self.assertRegex(ref, r"^RB-[0-9A-F]{8}$")
        hit = self.f.get("staff-support", "/admin/rides/search?q=" + ref.lower())
        self.assertEqual([r["id"] for r in hit["items"]], [rid])
        again = SQLiteMarket(Path(self.tmp.name) / "ops.sqlite3", clock=lambda: NOW, mode="demo")
        hit2 = again.dispatch("GET", "/admin/rides/search?q=" + ref, A("staff-support"), None)[1]
        self.assertEqual([(r["id"], r["booking_ref"]) for r in hit2["items"]], [(rid, ref)])
        detail = again.dispatch("GET", "/admin/rides/" + rid, A("staff-support"), None)[1]
        self.assertEqual((detail["booking_ref"], detail["ride"]["status"]), (ref, "COMPLETED"))
        self.assertTrue(any(e["at"] for e in detail["timeline"]) or detail["timeline"] == [])
        self.assertEqual(detail["allowed_actions"], [])
        self.assertEqual(detail["ride"]["booking_ref"], ref, "the same reference as the rider's own screens")

    def test_bad_filters_and_pages_are_refused(self):
        for path in ("/admin/rides/search?colour=red", "/admin/rides/search?status=LOST", "/admin/rides/search?limit=101",
                     "/admin/rides/search?offset=-1", "/admin/rides/search?offset=5001", "/admin/rides/search?from=2026-13-01",
                     "/admin/rides/search?from=2026-12-02&to=2026-12-01", "/admin/rides/search?tz=Mars/Base",
                     "/admin/rides/search?vehicle=SEDAN,XL", "/admin/rides/search?q=" + "x" * 81,
                     "/admin/dashboard?window=forever", "/admin/people/search?kind=staff", "/admin/people/search?state=SLEEPING"):
            with self.subTest(path=path), self.assertRaises(Problem) as e:
                self.f.get("staff-admin", path)
            self.assertEqual(e.exception.status, 400, path)

    def test_an_unreadable_archive_is_unknown_not_zero(self):
        with mock.patch.object(_Archive, "search", side_effect=sqlite3.OperationalError("disk I/O error")), \
             mock.patch.object(_Archive, "window_counts", side_effect=sqlite3.OperationalError("disk I/O error")):
            page = self.f.get("staff-support", "/admin/rides/search")
            dash = self.f.get("staff-ops", "/admin/dashboard?window=last_7d")
        self.assertEqual((page["complete"], page["total"], page["archived"]), (False, None, None))
        self.assertEqual(page["live"], LIVE_DONE + 4)
        self.assertFalse(dash["complete"])
        self.assertIsNone(dash["rides"]["completed"])

    def test_dashboard_today_reconciles_to_the_fixture(self):
        d = self.f.get("staff-ops", "/admin/dashboard?window=today&tz=America/Chicago")
        self.assertEqual(d["window"]["tz"], "America/Chicago")
        self.assertEqual(d["window"]["start"], "2026-12-21T00:00:00-06:00")
        r = d["rides"]
        self.assertEqual((r["awaiting_driver"], r["recovery"], r["assigned"], r["in_progress"], r["late"]), (1, 1, 1, 1, 1))
        self.assertEqual((r["completed"], r["cancelled"]), (LIVE_DONE // 2, LIVE_DONE // 2))
        self.assertEqual(r["completion_percent"], 50)
        self.assertEqual(r["total"], LIVE_DONE + 4)
        drivers = d["drivers"]
        self.assertEqual(drivers["total"], sum(drivers[k] for k in ("busy", "held", "available", "expired", "offline")))
        self.assertEqual(drivers["busy"], 2)              # driver-a late pickup, driver-c on a trip
        self.assertGreaterEqual(drivers["held"], 1)       # driver-unverified
        week = self.f.get("staff-ops", "/admin/dashboard?window=last_7d")["rides"]
        older = [n for n in range(ARCHIVED) if NOW - timedelta(days=6, hours=18) <= NOW - timedelta(days=50) + timedelta(hours=4 * n)]
        self.assertEqual(week["total"], LIVE_DONE + 4 + len(older))

    def test_people_without_a_team_role_are_refused(self):
        for who, code in (("staff-new", 403), ("rider-a", None), ("driver-a", None)):
            for path in ("/admin/rides/search", "/admin/people/search", "/admin/dashboard"):
                with self.subTest(who=who, path=path), self.assertRaises(Problem) as e:
                    self.f.get(who, path)
                self.assertIn(e.exception.status, (code,) if code else (403, 404))


class WorkbenchPeopleAndActions(unittest.TestCase):
    def setUp(self):
        self.clock = [NOW]
        self.m = CommunityMarket(clock=lambda: self.clock[0])

    def get(self, who, path):
        return self.m.dispatch("GET", path, A(who), None)[1]

    def test_riders_with_no_trips_and_drivers_waiting_for_review_are_listed(self):
        riders = self.get("staff-support", "/admin/people/search?kind=rider")
        self.assertEqual({r["id"]: r["state"] for r in riders["items"]}, {"rider-a": "NO_TRIPS", "rider-b": "NO_TRIPS"})
        drivers = self.get("staff-support", "/admin/people/search?kind=driver&limit=100")
        byid = {d["id"]: d for d in drivers["items"]}
        self.assertEqual(byid["driver-unverified"]["state"], "HELD")
        self.assertTrue(byid["driver-unverified"]["issues"])
        self.assertEqual(self.get("staff-support", "/admin/people/search?kind=driver&q=driver-unv")["total"], 1)

    def test_signed_in_registrations_appear_before_any_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            pilot = SQLiteMarket(Path(tmp) / "pilot.sqlite3", mode="pilot")
            pilot.bootstrap_reviewer("ops-lead-1", "correct horse battery 9")
            token = pilot.pilot_dispatch("POST", "/auth/login", None, {"username": "ops-lead-1", "password": "correct horse battery 9"})[1]["token"]
            for name, role in (("new-rider-7", "passenger"), ("new-driver-7", "driver")):
                pilot.pilot_dispatch("POST", "/auth/register", None, {"username": name, "password": "correct horse battery 9", "role": role})
            riders = pilot.pilot_dispatch("GET", "/admin/people/search?kind=rider&q=new-rider", token, None)[1]
            self.assertEqual([(r["username"], r["state"], r["rides"]) for r in riders["items"]], [("new-rider-7", "NO_TRIPS", 0)])
            drivers = pilot.pilot_dispatch("GET", "/admin/people/search?kind=driver&q=new-driver-7", token, None)[1]
            self.assertEqual(len(drivers["items"]), 1)
            self.assertEqual(drivers["items"][0]["state"], "HELD")           # no approved profile yet
            self.assertIn("NO_PROFILE", drivers["items"][0]["issues"])
            dash = pilot.pilot_dispatch("GET", "/admin/dashboard", token, None)[1]
            self.assertEqual(dash["drivers"]["total"], 1)
            self.assertEqual(dash["drivers"]["unavailable_reasons"], {"NO_PROFILE": 1})

    def book(self):
        pickup = (NOW + timedelta(hours=3)).isoformat()
        self.m.dispatch("POST", "/itineraries", A("rider-a"), {"request_id": "itin-ops-0001", "origin_id": "v1-katy-0",
                        "destination_id": "v1-iah-0", "pickup_at": pickup, "return_at": None, "vehicle": "SEDAN", "seats": 1, "bags": 1})
        return next(iter(self.m._requests.values()))

    def test_recovery_offers_only_the_existing_retry_and_it_fails_safely(self):
        r = self.book()
        # As after a driver's release: the price was locked when they were assigned.
        r.update(status="RECOVERY_PENDING", recovery_status="SUPPORT_REQUIRED", version=r["version"] + 1,
                 locked_pricing={"driver_fare_cents": 6000, "total_cents": 6000, "collection": "DIRECT"})
        self.m._dispatch_state[r["id"]] = {"rounds": 1, "next_retry_at": NOW.isoformat()}
        for i in self.m._invites.values():
            i["active"] = False
        detail = self.get("staff-ops", "/admin/rides/" + r["id"])
        self.assertEqual(detail["booking_ref"], booking_ref(r["id"]))
        [act] = detail["allowed_actions"]
        self.assertEqual((act["action"], act["allowed"], act["path"]), ("retry", True, f"/requests/{r['id']}/retry"))
        self.assertEqual(self.get("staff-support", "/admin/rides/" + r["id"])["allowed_actions"], [], "support can look, not act")
        stale = {"request_id": "ops-retry-0001", "expected_version": act["expected_version"] - 1}
        with self.assertRaises(Problem) as e:
            self.m.dispatch("POST", act["path"], A("staff-ops"), stale)
        self.assertEqual(e.exception.status, 409)
        body = {"request_id": "ops-retry-0002", "expected_version": act["expected_version"]}
        first = self.m.dispatch("POST", act["path"], A("staff-ops"), body)[1]
        again = self.m.dispatch("POST", act["path"], A("staff-ops"), body)[1]
        self.assertEqual(first, again, "a double click returns the same result, not a second retry")
        with self.assertRaises(Problem) as e:
            self.m.dispatch("POST", act["path"], A("staff-support"), {"request_id": "ops-retry-0003", "expected_version": r["version"]})
        self.assertEqual(e.exception.status, 403)
        audit = self.get("staff-auditor", "/admin/audit")
        self.assertEqual([(a["actor"], a["action"], a["target"]) for a in audit], [("staff-ops", "requests.retry", r["id"])])

    def test_an_assigned_trip_is_never_offered_for_transfer(self):
        r = self.book()
        r.update(status="ASSIGNED", driver="driver-a")
        detail = self.get("staff-ops", "/admin/rides/" + r["id"])
        self.assertEqual([(a["action"], a["allowed"]) for a in detail["allowed_actions"]], [("transfer", False)])
        with self.assertRaises(Problem) as e:
            self.m.dispatch("POST", f"/requests/{r['id']}/retry", A("staff-ops"), {"request_id": "ops-retry-0009", "expected_version": r["version"]})
        self.assertEqual(e.exception.status, 409)
        self.assertEqual(r["driver"], "driver-a")

    def test_the_rider_sees_the_same_reference(self):
        r = self.book()
        mine = self.m.dispatch("GET", "/requests", A("rider-a"), None)[1]
        self.assertEqual(mine[0]["booking_ref"], booking_ref(r["id"]))
        row = self.get("staff-support", "/admin/rides/search?q=" + booking_ref(r["id"]))["items"][0]
        self.assertEqual((row["booking_ref"], row["status"], row["pickup_at"]), (mine[0]["booking_ref"], mine[0]["status"], mine[0]["pickup_at"]))

    def test_missing_ride_and_reference_are_not_found_or_empty(self):
        with self.assertRaises(Problem) as e:
            self.get("staff-support", "/admin/rides/" + str(uuid.uuid4()))
        self.assertEqual(e.exception.status, 404)
        self.assertEqual(self.get("staff-support", "/admin/rides/search?q=RB-00000000")["total"], 0)


if __name__ == "__main__":
    unittest.main()
