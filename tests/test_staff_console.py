# SPDX-License-Identifier: AGPL-3.0-only
"""Admin console: team roles, the permission gate, the audit log and the read views."""
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from backend.app import Problem
from backend.community_market import DEMO_ACTORS, CommunityMarket
from backend.community_store import SQLiteMarket
from backend.staff_console import STAFF_ROLES, gate

NOW = datetime(2026, 12, 21, 15, 0, tzinfo=timezone.utc)
A = DEMO_ACTORS.__getitem__


def status(m, who, method, path, body=None):
    try:
        return m.dispatch(method, path, A(who), body if body is not None else ({} if method == "POST" else None))[0]
    except Problem as e:
        return e.status


class StaffConsoleTests(unittest.TestCase):
    def setUp(self):
        self.m = CommunityMarket(clock=lambda: NOW)

    def book(self):
        pickup = (NOW + timedelta(hours=3)).isoformat()
        self.m.dispatch("POST", "/itineraries", A("rider-a"), {"request_id": "itin-staff-0001", "origin_id": "v1-katy-0",
                        "destination_id": "v1-iah-0", "pickup_at": pickup, "return_at": None, "vehicle": "SEDAN", "seats": 1, "bags": 1})
        return next(iter(self.m._requests.values()))

    def test_each_role_sees_only_its_sections(self):
        expect = {
            "staff-support": {"/admin/rides": 200, "/admin/people": 200, "/admin/audit": 403, "/recovery-desk": 403, "/reviews": 403},
            "staff-safety": {"/admin/rides": 200, "/safety-cases": 200, "/admin/audit": 403, "/reviews": 403},
            "staff-ops": {"/recovery-desk": 200, "/reviews": 200, "/ops-status": 200, "/admin/audit": 403},
            "staff-treasurer": {"/admin/people": 200, "/safety-cases": 403, "/admin/audit": 403},
            "staff-auditor": {"/admin/audit": 200, "/admin/rides": 200, "/safety-cases": 200, "/reviews": 403},
            "staff-admin": {"/admin/audit": 200, "/admin/staff": 200, "/reviews": 403},
            "reviewer": {"/admin/audit": 200, "/reviews": 200, "/recovery-desk": 200},
        }
        for who, paths in expect.items():
            for path, code in paths.items():
                with self.subTest(who=who, path=path):
                    self.assertEqual(status(self.m, who, "GET", path), code)

    def test_only_permitted_roles_act_and_every_action_is_logged(self):
        self.assertEqual(status(self.m, "staff-support", "POST", "/dispatch-cycle"), 403)
        self.assertEqual(status(self.m, "staff-auditor", "POST", "/dispatch-cycle"), 403)
        self.assertEqual(status(self.m, "staff-ops", "POST", "/dispatch-cycle"), 200)
        log = self.m.dispatch("GET", "/admin/audit", A("staff-auditor"), None)[1]
        self.assertEqual([(e["actor"], e["action"]) for e in log], [("staff-ops", "dispatch-cycle")])

    def test_unknown_staff_routes_are_refused_except_for_the_lead(self):
        self.assertFalse(gate("POST", "/requests/x/complete")[0])
        self.assertEqual(status(self.m, "staff-admin", "GET", "/requests"), 403)
        self.assertNotEqual(status(self.m, "reviewer", "GET", "/requests"), 403)

    def test_safety_case_decisions_need_the_safety_role(self):
        ride = self.book()
        case = self.m.dispatch("POST", f"/requests/{ride['id']}/safety-report", A("rider-a"),
                               {"request_id": "case-staff-01", "category": "OTHER"})
        cid = (case[1] if isinstance(case, tuple) else case)["id"]
        body = {"request_id": "decide-0001", "expected_version": 1, "decision": "ACKNOWLEDGE", "reason": "REVIEW_IN_PROGRESS"}
        self.assertEqual(status(self.m, "staff-support", "POST", f"/safety-cases/{cid}/decision", body), 403)
        self.assertEqual(status(self.m, "staff-safety", "POST", f"/safety-cases/{cid}/decision", body), 200)
        entry = self.m.dispatch("GET", "/admin/audit", A("staff-admin"), None)[1][0]
        self.assertEqual((entry["actor"], entry["action"], entry["target"], entry["reason"]),
                         ("staff-safety", "safety-cases.decision", cid, "REVIEW_IN_PROGRESS"))
        overview = self.m.dispatch("GET", "/admin/overview", A("staff-safety"), None)[1]
        self.assertEqual(overview["open_cases"], 1)
        self.assertNotIn("money", overview)

    def test_admin_changes_roles_with_a_reason_and_the_change_is_audited(self):
        change = {"request_id": "role-000001", "role": "SAFETY", "reason": "Covering safety this week", "expected_version": 0}
        self.assertEqual(status(self.m, "staff-support", "POST", "/admin/staff/staff-ops", change), 403)
        row = self.m.dispatch("POST", "/admin/staff/staff-support", A("staff-admin"), change)[1]
        self.assertEqual((row["staff_role"], row["version"], row["updated_by"]), ("SAFETY", 1, "staff-admin"))
        # Same key, same answer; the new role takes effect at once.
        self.assertEqual(self.m.dispatch("POST", "/admin/staff/staff-support", A("staff-admin"), change)[1], row)
        self.assertEqual(status(self.m, "staff-support", "GET", "/admin/people"), 200)
        self.assertEqual(self.m.dispatch("GET", "/admin/me", A("staff-support"), None)[1]["title"], "Safety reviewer")
        log = self.m.dispatch("GET", "/admin/audit", A("staff-auditor"), None)[1]
        self.assertEqual((log[0]["before"], log[0]["after"], log[0]["reason"]), ("SUPPORT", "SAFETY", "Covering safety this week"))
        refused = [
            ("staff-admin", {**change, "request_id": "role-000002"}),                        # own role
            ("reviewer", {**change, "request_id": "role-000003"}),                           # the lead
            ("staff-ops", {**change, "request_id": "role-000004", "role": "LEAD"}),          # can't hand out lead
            ("staff-ops", {**change, "request_id": "role-000005", "reason": ""}),            # reason needed
            ("staff-ops", {**change, "request_id": "role-000006", "expected_version": 3}),   # stale
            ("rider-a", {**change, "request_id": "role-000007"}),                            # not staff
        ]
        for target, body in refused:
            with self.subTest(target=target):
                self.assertIn(status(self.m, "staff-admin", "POST", f"/admin/staff/{target}", body), (400, 404, 409))

    def test_riders_and_drivers_cannot_reach_the_console(self):
        for who in ("rider-a", "driver-a"):
            for path in ("/admin/me", "/admin/rides", "/admin/audit"):
                self.assertEqual(status(self.m, who, "GET", path), 404)

    def test_ride_detail_and_attention(self):
        ride = self.book()
        rows = self.m.dispatch("GET", "/admin/rides", A("staff-support"), None)[1]
        self.assertEqual(rows[0]["id"], ride["id"])
        self.assertEqual(rows[0]["rider"], "rider-a")
        detail = self.m.dispatch("GET", f"/admin/rides/{ride['id']}", A("staff-support"), None)[1]
        self.assertEqual(detail["ride"]["rider"], "rider-a")
        self.assertTrue(any(e["subject"] == ride["id"] for e in detail["timeline"]))
        people = self.m.dispatch("GET", "/admin/people", A("staff-treasurer"), None)[1]
        self.assertEqual(people["riders"][0]["active"], 1)
        # #136: per-driver money moved from the people list to /admin/finance/drivers (finance roles, one period).
        self.assertNotIn("owed_to_coop_cents", people["drivers"][0])
        self.assertIn("items", self.m.dispatch("GET", "/admin/finance/drivers", A("staff-treasurer"), None)[1])
        with self.assertRaises(Problem) as err:
            self.m.dispatch("GET", "/admin/finance/drivers", A("staff-safety"), None)
        self.assertEqual(err.exception.status, 403)

    def test_every_role_is_described(self):
        me = self.m.dispatch("GET", "/admin/me", A("staff-auditor"), None)[1]
        self.assertEqual({r["role"] for r in me["roles"]}, set(STAFF_ROLES))
        self.assertNotIn("staff.manage", me["capabilities"])


class StaffConsoleStorage(unittest.TestCase):
    def test_roles_and_audit_survive_a_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "demo.sqlite3"
            first = SQLiteMarket(path, mode="demo")
            first.dispatch("POST", "/admin/staff/staff-ops", A("staff-admin"),
                           {"request_id": "role-store-1", "role": "MEMBERSHIP", "reason": "Driver check backlog", "expected_version": 0})
            again = SQLiteMarket(path, mode="demo")
            me = again.dispatch("GET", "/admin/me", A("staff-ops"), None)[1]
            self.assertEqual(me["staff_role"], "MEMBERSHIP")
            self.assertEqual(len(again.dispatch("GET", "/admin/audit", A("staff-auditor"), None)[1]), 1)

    def test_signed_in_reviewers_are_leads(self):
        with tempfile.TemporaryDirectory() as tmp:
            pilot = SQLiteMarket(Path(tmp) / "pilot.sqlite3", mode="pilot")
            pilot.bootstrap_reviewer("ops-lead-1", "correct horse battery 9")
            token = pilot.pilot_dispatch("POST", "/auth/login", None, {"username": "ops-lead-1", "password": "correct horse battery 9"})[1]["token"]
            me = pilot.pilot_dispatch("GET", "/admin/me", token, None)[1]
            self.assertEqual(me["staff_role"], "LEAD")
            staff = pilot.pilot_dispatch("GET", "/admin/staff", token, None)[1]
            self.assertEqual([s["staff_role"] for s in staff], ["LEAD"])


if __name__ == "__main__":
    unittest.main()
