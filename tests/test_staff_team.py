# SPDX-License-Identifier: AGPL-3.0-only
"""#137: team membership lifecycle: invitations, second-admin approval, suspend/offboard, hand-off."""
import tempfile
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from backend.app import Problem
from backend.community_market import DEMO_ACTORS, CommunityMarket
from backend.community_store import SQLiteMarket
from tests import test_community_pilot as _base
from tests.test_community_pilot import SECRET  # noqa: F401

A = DEMO_ACTORS.__getitem__
START = datetime(2026, 12, 22, 15, 0, tzinfo=timezone.utc)


class Team(unittest.TestCase):
    def setUp(self):
        self.now = START
        self.m = CommunityMarket(clock=lambda: self.now)
        self.n = 0

    def call(self, who, method, path, body=None, expected=200):
        if body is not None:
            self.n += 1
            body = {"request_id": f"team-test-{self.n:04d}", **body}
        status, result = self.m.dispatch(method, path, A(who), body)
        self.assertEqual(status, expected, result)
        return result

    def refused(self, status, who, method, path, body=None):
        with self.assertRaises(Problem) as err:
            self.call(who, method, path, body)
        self.assertEqual(err.exception.status, status, err.exception.message)
        return err.exception.message

    def invite(self, role="SUPPORT", by="staff-admin", account="staff-new", expected=201):
        return self.call(by, "POST", "/admin/team/invites", {"account": account, "role": role, "reason": "Holiday cover"}, expected)

    def answer(self, r, accept=True, who="staff-new"):
        return self.call(who, "POST", f"/team/invitations/{r['id']}/answer", {"expected_version": r["version"], "accept": accept})

    def review(self, r, who="reviewer", decision="APPROVE"):
        return self.call(who, "POST", f"/admin/team/requests/{r['id']}/review",
                         {"expected_version": r["version"], "decision": decision, "reason": "Second admin checked"})

    def member(self, uid):
        return next(x for x in self.call("staff-admin", "GET", "/admin/team?limit=100")["items"] if x["id"] == uid)

    # ---------- invitations ----------
    def test_routine_invite_is_accepted_once_and_joins_the_team(self):
        self.refused(403, "staff-new", "GET", "/admin/me")                  # not on the team yet
        r = self.invite()
        self.assertEqual(r["status"], "PENDING_ACCEPT")
        self.assertEqual([i["id"] for i in self.call("staff-new", "GET", "/team/invitations")], [r["id"]])
        done = self.answer(r)
        self.assertEqual(done["status"], "ACCEPTED")
        me = self.call("staff-new", "GET", "/admin/me")
        self.assertEqual(me["staff_role"], "SUPPORT")
        self.assertEqual((self.member("staff-new")["status"], self.member("staff-new")["invited_by"]), ("ACTIVE", "staff-admin"))
        self.refused(409, "staff-new", "POST", f"/team/invitations/{r['id']}/answer", {"expected_version": done["version"], "accept": True})
        self.refused(409, "staff-admin", "POST", "/admin/team/invites", {"account": "staff-new", "role": "SAFETY", "reason": "Again please"})
        # Being on the team never makes anyone a driver.
        self.refused(403, "staff-new", "GET", "/invitations")

    def test_invites_refused_for_the_wrong_people(self):
        self.refused(403, "staff-support", "POST", "/admin/team/invites", {"account": "staff-new", "role": "SUPPORT", "reason": "Holiday cover"})
        self.refused(403, "staff-auditor", "POST", "/admin/team/invites", {"account": "staff-new", "role": "SUPPORT", "reason": "Holiday cover"})
        self.refused(404, "staff-admin", "POST", "/admin/team/invites", {"account": "rider-a", "role": "SUPPORT", "reason": "Holiday cover"})
        self.refused(409, "staff-admin", "POST", "/admin/team/invites", {"account": "staff-ops", "role": "SUPPORT", "reason": "Holiday cover"})
        self.refused(400, "staff-admin", "POST", "/admin/team/invites", {"account": "staff-new", "role": "LEAD", "reason": "Holiday cover"})
        self.refused(400, "staff-admin", "POST", "/admin/team/invites", {"account": "staff-new", "role": "SUPPORT", "reason": "x"})
        self.invite()
        self.refused(409, "staff-admin", "POST", "/admin/team/invites", {"account": "staff-new", "role": "SAFETY", "reason": "Second one"})

    def test_elevated_invite_needs_a_second_admin(self):
        r = self.invite("ADMIN")
        self.assertEqual((r["status"], r["needs_second_admin"]), ("AWAITING_APPROVAL", True))
        self.refused(409, "staff-new", "POST", f"/team/invitations/{r['id']}/answer", {"expected_version": r["version"], "accept": True})
        self.refused(409, "staff-admin", "POST", f"/admin/team/requests/{r['id']}/review",
                     {"expected_version": r["version"], "decision": "APPROVE", "reason": "Approving my own"})
        r = self.review(r)
        self.assertEqual((r["status"], r["reviewed_by"]), ("PENDING_ACCEPT", "reviewer"))
        self.answer(r)
        self.assertEqual(self.call("staff-new", "GET", "/admin/me")["staff_role"], "ADMIN")

    def test_expired_revoked_and_declined_invites_cannot_be_accepted(self):
        r = self.invite()
        self.now += timedelta(hours=73)
        self.assertEqual(self.call("staff-admin", "GET", "/admin/team/requests?status=EXPIRED")["total"], 1)
        self.refused(409, "staff-new", "POST", f"/team/invitations/{r['id']}/answer", {"expected_version": r["version"], "accept": True})
        r = self.invite()
        r = self.call("staff-admin", "POST", f"/admin/team/requests/{r['id']}/revoke", {"expected_version": r["version"], "reason": "Not needed now"})
        self.refused(409, "staff-new", "POST", f"/team/invitations/{r['id']}/answer", {"expected_version": r["version"], "accept": True})
        r = self.invite()
        self.answer(r, accept=False)
        self.refused(403, "staff-new", "GET", "/admin/me")
        self.refused(409, "staff-admin", "POST", f"/admin/team/requests/{r['id']}/revoke", {"expected_version": r["version"] + 1, "reason": "Too late now"})

    # ---------- role changes ----------
    def test_elevated_role_change_waits_for_approval_and_routine_applies(self):
        status, r = self.m.dispatch("POST", "/admin/staff/staff-ops", A("staff-admin"),
                                    {"request_id": "role-elev-1", "role": "TREASURER", "reason": "Month-end help", "expected_version": 0})
        self.assertEqual((status, r["status"]), (202, "AWAITING_APPROVAL"))
        self.assertEqual(self.call("staff-ops", "GET", "/admin/me")["staff_role"], "OPERATIONS")    # not yet
        again = self.m.dispatch("POST", "/admin/staff/staff-ops", A("staff-admin"),
                                {"request_id": "role-elev-1", "role": "TREASURER", "reason": "Month-end help", "expected_version": 0})
        self.assertEqual(again, (202, r))                                                         # idempotent
        self.refused(403, "staff-ops", "POST", f"/admin/team/requests/{r['id']}/review",          # nor the person it's for
                     {"expected_version": r["version"], "decision": "APPROVE", "reason": "Approve for me"})
        self.review(r)
        self.assertEqual(self.call("staff-ops", "GET", "/admin/me")["staff_role"], "TREASURER")
        self.refused(409, "staff-admin", "POST", "/admin/staff/staff-admin", {"role": "SUPPORT", "reason": "Self change", "expected_version": 0})
        done = self.call("staff-admin", "POST", "/admin/staff/staff-support", {"role": "SAFETY", "reason": "Safety rota", "expected_version": 0})
        self.assertEqual(done["staff_role"], "SAFETY")

    def test_rejected_request_changes_nothing(self):
        r = self.invite("AUDITOR")
        r = self.review(r, decision="REJECT")
        self.assertEqual(r["status"], "REJECTED")
        self.refused(409, "staff-new", "POST", f"/team/invitations/{r['id']}/answer", {"expected_version": r["version"], "accept": True})

    # ---------- suspend, offboard, hand-off ----------
    def open_case(self):
        cid = str(uuid.uuid4())
        self.m._cases[cid] = {"id": cid, "ride_id": str(uuid.uuid4()), "reporter": "rider-a", "reporter_role": "passenger",
                              "category": "UNSAFE_DRIVING", "status": "OPEN", "created_at": self.now.isoformat(), "version": 1, "synthetic": True}
        return cid

    def test_suspend_needs_a_hand_off_and_stops_access_at_once(self):
        cid = self.open_case()
        self.call("staff-safety", "POST", f"/admin/cases/safety/{cid}/assign", {"staff": "staff-safety"})
        self.refused(409, "staff-safety", "POST", f"/admin/cases/safety/{cid}/assign", {"staff": "staff-support"})  # can't decide cases
        v = self.member("staff-safety")["version"]
        body = {"expected_version": v, "status": "SUSPENDED", "reason": "Leave of absence"}
        self.assertIn("Hand off 1", self.refused(409, "staff-admin", "POST", "/admin/team/staff-safety/status", body))
        self.refused(409, "staff-admin", "POST", "/admin/team/staff-safety/status", {**body, "handoff_to": "staff-support"})
        out = self.call("staff-admin", "POST", "/admin/team/staff-safety/status", {**body, "handoff_to": "reviewer"})
        self.assertEqual((out["status"], out["handed_off"]), ("SUSPENDED", ["safety:" + cid]))
        self.assertEqual(self.m._case_assignments["safety:" + cid]["staff"], "reviewer")
        self.assertIn("suspended", self.refused(403, "staff-safety", "GET", "/safety-cases"))
        self.refused(403, "staff-safety", "GET", "/admin/me")
        log = self.call("staff-auditor", "GET", "/admin/audit-log?action=case.handoff")
        self.assertEqual((log["total"], log["items"][0]["before"], log["items"][0]["after"]), (1, "staff-safety", "reviewer"))
        # Reactivate, then offboard for good.
        v = self.member("staff-safety")["version"]
        self.call("staff-admin", "POST", "/admin/team/staff-safety/status", {"expected_version": v, "status": "ACTIVE", "reason": "Back from leave"})
        self.call("staff-safety", "GET", "/safety-cases")
        v = self.member("staff-safety")["version"]
        self.call("staff-admin", "POST", "/admin/team/staff-safety/status", {"expected_version": v, "status": "OFFBOARDED", "reason": "Left the co-op"})
        v = self.member("staff-safety")["version"]
        self.refused(409, "staff-admin", "POST", "/admin/team/staff-safety/status", {"expected_version": v, "status": "ACTIVE", "reason": "Undo please"})
        self.refused(403, "staff-safety", "GET", "/admin/me")

    def test_status_changes_are_guarded(self):
        self.refused(409, "staff-admin", "POST", "/admin/team/staff-admin/status", {"expected_version": 0, "status": "SUSPENDED", "reason": "Myself"})
        self.refused(409, "staff-admin", "POST", "/admin/team/reviewer/status", {"expected_version": 0, "status": "SUSPENDED", "reason": "The lead"})
        self.refused(403, "staff-support", "POST", "/admin/team/staff-ops/status", {"expected_version": 0, "status": "SUSPENDED", "reason": "Not allowed"})
        self.refused(409, "staff-admin", "POST", "/admin/team/staff-ops/status", {"expected_version": 7, "status": "SUSPENDED", "reason": "Stale version"})
        self.refused(404, "staff-admin", "POST", "/admin/team/staff-new/status", {"expected_version": 0, "status": "SUSPENDED", "reason": "Not a member"})

    # ---------- views ----------
    def test_roster_requests_audit_and_permissions_are_paged_and_filtered(self):
        roster = self.call("staff-support", "GET", "/admin/team?status=ACTIVE&limit=3")
        self.assertEqual((len(roster["items"]), roster["limit"], roster["total"]), (3, 3, 8))
        self.assertEqual(self.call("staff-support", "GET", "/admin/team?q=treasurer")["items"][0]["id"], "staff-treasurer")
        self.refused(400, "staff-support", "GET", "/admin/team?limit=many")
        self.refused(403, "staff-support", "GET", "/admin/team/requests")
        self.invite()
        self.assertEqual(self.call("staff-auditor", "GET", "/admin/team/requests?status=OPEN")["total"], 1)
        self.assertEqual(self.call("staff-admin", "GET", "/admin/team/candidates"), [])          # the open invite holds it
        matrix = self.call("staff-support", "GET", "/admin/permissions")
        finance = next(r for r in matrix["routes"] if r["route"].startswith("/finance/"))
        self.assertEqual(finance["roles"], ["LEAD", "TREASURER"])
        self.assertTrue(next(r for r in matrix["roles"] if r["role"] == "ADMIN")["elevated"])


class TeamStorage(unittest.TestCase):
    def test_membership_and_requests_survive_a_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "demo.sqlite3"
            first = SQLiteMarket(path, mode="demo")
            r = first.dispatch("POST", "/admin/team/invites", A("staff-admin"),
                               {"request_id": "store-invite-1", "account": "staff-new", "role": "MEMBERSHIP", "reason": "Driver checks"})[1]
            first.dispatch("POST", f"/team/invitations/{r['id']}/answer", A("staff-new"),
                           {"request_id": "store-accept-1", "expected_version": r["version"], "accept": True})
            again = SQLiteMarket(path, mode="demo")
            self.assertEqual(again.dispatch("GET", "/admin/me", A("staff-new"), None)[1]["staff_role"], "MEMBERSHIP")
            reqs = again.dispatch("GET", "/admin/team/requests", A("staff-admin"), None)[1]
            self.assertEqual(reqs["items"][0]["status"], "ACCEPTED")


class PilotTeam(_base.PilotTests):
    def test_founding_lead_invites_a_later_staff_account_and_suspension_ends_its_sessions(self):
        self.assertEqual(self.get("review-test", "/admin/me")["staff_role"], "LEAD")
        self.market.bootstrap_reviewer("review-two", SECRET)
        self.login("review-two")
        self.bad(403, lambda: self.get("review-two", "/admin/me"))                 # no role until invited
        uid = self.get("review-test", "/admin/team/candidates")[0]
        r = self.post("review-test", "/admin/team/invites", {"request_id": self.token(), "account": uid, "role": "TREASURER",
                                                             "reason": "Month-end help"}, 201)
        self.assertEqual(r["status"], "AWAITING_APPROVAL")
        # No second admin exists yet: it waits; nothing approves it silently.
        self.assertEqual(self.get("review-test", "/admin/team/requests")["items"][0]["approvers_available"], 0)
        recovered = self.market.staff_recovery(r["id"], "Founding treasurer, set up by the operator")
        self.assertEqual((recovered["status"], recovered["reviewed_by"]), ("PENDING_ACCEPT", "local-recovery"))
        log = self.get("review-test", "/admin/audit-log?action=team.recovery")
        self.assertEqual((log["total"], log["items"][0]["actor"]), (1, "local-recovery"))
        r = recovered
        self.bad(409, lambda: self.post("review-test", "/admin/team/invites",          # one open invite at a time
                                        {"request_id": self.token(), "account": uid, "role": "SUPPORT", "reason": "Answering riders"}, 201))
        self.post("review-test", f"/admin/team/requests/{r['id']}/revoke", {"request_id": self.token(), "expected_version": r["version"],
                                                                            "reason": "Start with support"})
        with self.assertRaises(Problem):
            self.market.staff_recovery(r["id"], "Too late, it was revoked")
        r = self.post("review-test", "/admin/team/invites", {"request_id": self.token(), "account": uid, "role": "SUPPORT",
                                                             "reason": "Answering riders"}, 201)
        invitations = self.get("review-two", "/team/invitations")
        self.post("review-two", f"/team/invitations/{invitations[0]['id']}/answer",
                  {"request_id": self.token(), "expected_version": r["version"], "accept": True})
        self.assertEqual(self.get("review-two", "/admin/me")["staff_role"], "SUPPORT")
        self.get("review-two", "/support-cases")                                    # support can now read cases
        self.bad(403, lambda: self.get("review-two", "/finance-desk"))               # but not the money
        member = next(m for m in self.get("review-test", "/admin/team")["items"] if m["id"] == uid)
        self.post("review-test", f"/admin/team/{uid}/status", {"request_id": self.token(), "expected_version": member["version"],
                                                               "status": "SUSPENDED", "reason": "Account review"})
        self.bad(401, lambda: self.get("review-two", "/admin/me"))                  # the session is gone
        self.reopen()
        self.assertEqual(next(m for m in self.get("review-test", "/admin/team")["items"] if m["id"] == uid)["status"], "SUSPENDED")


for _name in [n for n in dir(_base.PilotTests) if n.startswith("test_")]:
    setattr(PilotTeam, _name, None)

if __name__ == "__main__":
    unittest.main()
