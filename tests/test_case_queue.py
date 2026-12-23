# SPDX-License-Identifier: AGPL-3.0-only
"""#135 support and safety case queue: states and counts, claim and handoff, escalation to the right team,
due-by and overdue without automatic closing, templated messages and the reporter's view. Synthetic data only."""
import unittest
from datetime import datetime, timedelta, timezone

from backend.app import Problem
from backend.case_queue import case_ref
from backend.community_market import DEMO_ACTORS, CommunityMarket
from tests import test_community_pilot as _base
from tests.test_community_pilot import SECRET

NOW = datetime(2026, 12, 21, 15, 0, tzinfo=timezone.utc)
A = DEMO_ACTORS.__getitem__


class DemoQueue(unittest.TestCase):
    def setUp(self):
        self.clock = [NOW]
        self.m = CommunityMarket(clock=lambda: self.clock[0])
        self.n = 0
        self.m.dispatch("POST", "/itineraries", A("rider-a"), {"request_id": "itin-case-0001", "origin_id": "v1-katy-0",
                        "destination_id": "v1-iah-0", "pickup_at": (NOW + timedelta(hours=3)).isoformat(), "return_at": None,
                        "vehicle": "SEDAN", "seats": 1, "bags": 1})
        self.ride = next(iter(self.m._requests.values()))

    def call(self, who, method, path, body=None):
        if body is not None:
            self.n += 1
            body = {"request_id": f"case-test-{self.n:04d}", **body}
        return self.m.dispatch(method, path, A(who), body)[1]

    def refused(self, status, who, method, path, body=None):
        with self.assertRaises(Problem) as e:
            self.call(who, method, path, body)
        self.assertEqual(e.exception.status, status, e.exception.message)
        return e.exception.message

    def report(self, category="UNSAFE_DRIVING", who="rider-a"):
        return self.call(who, "POST", f"/requests/{self.ride['id']}/safety-report", {"category": category})

    def queue(self, who="staff-safety", **q):
        return self.call(who, "GET", "/admin/case-queue" + ("?" + "&".join(f"{k}={v}" for k, v in q.items()) if q else ""))

    def act(self, who, case, action, version=None, **body):
        if version is None:
            version = self.call(who, "GET", f"/admin/case-queue/safety/{case['id']}")["version"]
        return self.call(who, "POST", f"/admin/case-queue/safety/{case['id']}/{action}", {"expected_version": version, **body})

    def test_states_counts_and_filters_reconcile(self):
        a, b = self.report("UNSAFE_DRIVING"), self.report("IDENTITY_MISMATCH")
        self.ride.update(status="ASSIGNED", driver="driver-a")
        sos = self.call("rider-a", "POST", f"/requests/{self.ride['id']}/sos", {})
        q = self.queue()
        self.assertEqual((q["total"], q["counts"]["UNASSIGNED"]), (3, 3))
        rows = {r["id"]: r for r in q["items"]}
        self.assertEqual((rows[a["id"]]["category"], rows[a["id"]]["priority"]), ("SAFETY", "P1"))
        self.assertEqual((rows[b["id"]]["category"], rows[b["id"]]["priority"]), ("MISMATCH", "P2"))
        self.assertEqual((rows[sos["id"]]["kind"], rows[sos["id"]]["priority"]), ("sos", "P1"))
        self.assertEqual(rows[a["id"]]["due_at"], (NOW + timedelta(hours=1)).isoformat())
        self.assertEqual(rows[b["id"]]["due_at"], (NOW + timedelta(hours=24)).isoformat())
        self.act("staff-safety", a, "claim")
        self.act("staff-safety", b, "message", template="NEED_DETAILS", wait=True)
        q = self.queue()
        self.assertEqual({k: v for k, v in q["counts"].items() if v}, {"ASSIGNED": 1, "WAITING": 1, "UNASSIGNED": 1})
        self.assertEqual(sum(q["counts"].values()), q["total"])
        self.assertEqual([r["id"] for r in self.queue(assignee="me")["items"]], [a["id"]])
        self.assertEqual([r["id"] for r in self.queue(state="WAITING")["items"]], [b["id"]])
        self.assertEqual(self.queue(state="WAITING")["counts"], q["counts"], "tab counts ignore the state filter")
        self.assertEqual([r["id"] for r in self.queue(kind="sos")["items"]], [sos["id"]])
        self.assertEqual([r["id"] for r in self.queue(q=case_ref(b["id"]))["items"]], [b["id"]])
        for bad in ("state=LOST", "priority=P9", "colour=red", "limit=101", "q=hello", "overdue=yes"):
            self.refused(400, "staff-safety", "GET", "/admin/case-queue?" + bad)

    def test_two_staff_claim_one_wins_and_handoff_is_audited(self):
        c = self.report()
        v = self.call("staff-safety", "GET", f"/admin/case-queue/safety/{c['id']}")["version"]
        first = self.act("staff-safety", c, "claim", version=v)
        self.assertEqual(first["assignee"], "staff-safety")
        self.assertIn("Already claimed by staff-safety", self.refused(409, "reviewer", "POST", f"/admin/case-queue/safety/{c['id']}/claim",
                                                                       {"expected_version": first["version"]}))
        self.refused(409, "reviewer", "POST", f"/admin/case-queue/safety/{c['id']}/claim", {"expected_version": v})   # stale
        body = {"request_id": "case-handoff-1", "expected_version": first["version"], "staff": "reviewer", "reason": "SHIFT_END"}
        done = self.m.dispatch("POST", f"/admin/case-queue/safety/{c['id']}/handoff", A("staff-safety"), body)[1]
        again = self.m.dispatch("POST", f"/admin/case-queue/safety/{c['id']}/handoff", A("staff-safety"), body)[1]
        self.assertEqual((done, done["assignee"]), (again, "reviewer"))
        self.refused(409, "reviewer", "POST", f"/admin/case-queue/safety/{c['id']}/handoff",
                     {"expected_version": done["version"], "staff": "staff-support", "reason": "WORKLOAD"})   # support can't work safety
        log = self.call("staff-auditor", "GET", "/admin/audit-log?target=" + c["id"])
        actions = [(e["action"], e.get("before"), e.get("after"), e.get("reason")) for e in log["items"]]
        self.assertIn(("case.handoff", "staff-safety", "reviewer", "SHIFT_END"), actions)
        self.assertEqual(sum(1 for a in actions if a[0] == "case.handoff"), 1, "a replay is not a second handoff")
        history = self.call("reviewer", "GET", f"/admin/case-queue/safety/{c['id']}")["history"]
        self.assertEqual([h["action"] for h in history if h["action"].startswith("case.")], ["case.claim", "case.handoff"])

    def test_support_role_reads_but_cannot_work_or_decide_a_safety_report(self):
        c = self.report()
        self.act("staff-safety", c, "note", text="Called +1 713 555 0100, wrote to someone@example.test")
        detail = self.call("staff-support", "GET", f"/admin/case-queue/safety/{c['id']}")
        self.assertEqual((detail["can_work"], detail["allowed_actions"], detail["reporter"]), (False, [], None))
        self.assertNotIn("notes", detail)
        self.refused(403, "staff-support", "POST", f"/admin/case-queue/safety/{c['id']}/claim", {"expected_version": detail["version"]})
        self.refused(403, "staff-support", "POST", f"/safety-cases/{c['id']}/decision",
                     {"expected_version": 1, "decision": "ACKNOWLEDGE", "reason": "REVIEW_IN_PROGRESS"})
        notes = self.call("staff-safety", "GET", f"/admin/case-queue/safety/{c['id']}")["notes"]
        self.assertEqual(notes[0]["text"], "Called [removed], wrote to [removed]")
        for who in ("staff-ops", "staff-membership", "staff-new"):
            self.refused(403, who, "GET", "/admin/case-queue")
        self.assertEqual(self.queue("staff-treasurer")["total"], 0, "finance sees only cases escalated to finance")
        self.refused(404, "staff-treasurer", "GET", f"/admin/case-queue/safety/{c['id']}")

    def test_deadline_flags_overdue_and_never_closes_the_case(self):
        c = self.report("HARASSMENT")
        self.clock[0] = NOW + timedelta(days=3)
        row = self.queue()["items"][0]
        self.assertEqual((row["id"], row["overdue"], row["state"], row["source_status"]), (c["id"], True, "UNASSIGNED", "OPEN"))
        self.assertEqual(row["age_minutes"], 3 * 24 * 60)
        self.assertEqual(self.queue(overdue="1")["overdue"], 1)
        mine = self.call("rider-a", "GET", "/my-cases")
        self.assertEqual(mine[0]["status"], "RECEIVED")

    def test_reporter_sees_reference_next_step_messages_and_closure_only(self):
        c = self.report("OTHER")
        self.act("staff-safety", c, "note", text="Staff-only detail")
        self.act("staff-safety", c, "message", template="NEED_DETAILS", wait=True)
        [mine] = self.call("rider-a", "GET", "/my-cases")
        self.assertEqual((mine["case_ref"], mine["status"], mine["kind"]), (case_ref(c["id"]), "WAITING_ON_YOU", "safety"))
        self.assertEqual([(m["from"], m["text"]) for m in mine["messages"]],
                         [("RIDEGURU", "Can you tell us a bit more? Reply in the app when you're ready.")])
        self.assertNotIn("staff-safety", str(mine))
        self.assertNotIn("Staff-only", str(mine))
        self.assertEqual(self.call("rider-b", "GET", "/my-cases"), [])
        self.refused(404, "rider-b", "POST", f"/my-cases/{c['id']}/reply", {"kind": "safety", "reply": "STILL_NEED_HELP"})
        self.refused(400, "rider-a", "POST", f"/my-cases/{c['id']}/reply", {"kind": "safety", "reply": "Call me at home"})
        after = self.call("rider-a", "POST", f"/my-cases/{c['id']}/reply", {"kind": "safety", "reply": "STILL_NEED_HELP"})
        self.assertEqual((after["status"], after["messages"][-1]["from"]), ("RECEIVED", "YOU"))
        detail = self.call("staff-safety", "GET", f"/admin/case-queue/safety/{c['id']}")
        acks = [a for a in detail["allowed_actions"] if a["action"] == "decide"]
        self.call("staff-safety", "POST", acks[0]["path"], {"expected_version": acks[0]["expected_version"],
                                                            "decision": "ACKNOWLEDGE", "reason": "REVIEW_IN_PROGRESS"})
        self.assertEqual(self.call("rider-a", "GET", "/my-cases")[0]["status"], "WITH_SAFETY_TEAM")
        c2 = self.call("staff-safety", "GET", f"/admin/case-queue/safety/{c['id']}")
        resolve = next(a for a in c2["allowed_actions"] if a["action"] == "decide")
        self.call("staff-safety", "POST", resolve["path"], {"expected_version": resolve["expected_version"],
                                                            "decision": "RESOLVE", "reason": "SYNTHETIC_CHECK_COMPLETE"})
        [closed] = self.call("rider-a", "GET", "/my-cases")
        self.assertEqual((closed["status"], closed["closure"], closed["can_reply"]),
                         ("CLOSED", "We reviewed your report and finished our checks.", False))
        self.refused(409, "rider-a", "POST", f"/my-cases/{c['id']}/reply", {"kind": "safety", "reply": "STILL_NEED_HELP"})
        self.assertEqual(self.queue(state="RESOLVED")["items"][0]["id"], c["id"])
        self.refused(409, "staff-safety", "POST", f"/admin/case-queue/safety/{c['id']}/note", {"expected_version": c2["version"], "text": "late"})

    def test_sos_alerts_can_be_assigned_and_closed_from_the_queue(self):
        self.ride.update(status="IN_PROGRESS", driver="driver-a")
        sos = self.call("rider-a", "POST", f"/requests/{self.ride['id']}/sos", {})
        done = self.call("staff-safety", "POST", f"/admin/cases/sos/{sos['id']}/assign", {"staff": "staff-safety"})
        self.assertEqual(done["staff"], "staff-safety")
        detail = self.call("staff-safety", "GET", f"/admin/case-queue/sos/{sos['id']}")
        self.assertEqual(detail["assignee"], "staff-safety")
        close = next(a for a in detail["allowed_actions"] if a["action"] == "decide")
        self.call("staff-safety", "POST", close["path"], {})
        self.assertEqual(self.call("rider-a", "GET", "/my-cases")[0]["closure"], "This alert is closed.")

    def test_an_open_sos_alert_is_handed_off_when_its_owner_is_suspended(self):
        # Regression: the #137 hand-off looked for SOS status OPEN; alerts are ACTIVE.
        self.ride.update(status="IN_PROGRESS", driver="driver-a")
        sos = self.call("rider-a", "POST", f"/requests/{self.ride['id']}/sos", {})
        self.call("staff-safety", "POST", f"/admin/cases/sos/{sos['id']}/assign", {"staff": "staff-safety"})
        v = next(m for m in self.call("staff-admin", "GET", "/admin/team")["items"] if m["id"] == "staff-safety")["version"]
        body = {"expected_version": v, "status": "SUSPENDED", "reason": "Leave of absence"}
        self.assertIn("Hand off 1", self.refused(409, "staff-admin", "POST", "/admin/team/staff-safety/status", body))
        out = self.call("staff-admin", "POST", "/admin/team/staff-safety/status", {**body, "handoff_to": "reviewer"})
        self.assertEqual(out["handed_off"], ["sos:" + sos["id"]])
        self.assertEqual(self.call("reviewer", "GET", f"/admin/case-queue/sos/{sos['id']}")["assignee"], "reviewer")


class PilotQueue(_base.PilotTests):
    def staff(self, name, role):
        self.market.bootstrap_reviewer(name, SECRET)
        self.login(name)
        uid = self.actors[name]
        r = self.post("review-test", "/admin/team/invites", {"request_id": self.token(), "account": uid, "role": role, "reason": "Case cover"}, 201)
        if r["status"] == "AWAITING_APPROVAL":
            r = self.market.staff_recovery(r["id"], "Synthetic test team member")
        inv = self.get(name, "/team/invitations")[0]
        self.post(name, f"/team/invitations/{inv['id']}/answer", {"request_id": self.token(), "expected_version": r["version"], "accept": True})
        return uid

    def qpost(self, who, c, action, kind="support", expected=200, **body):
        v = self.get("review-test", f"/admin/case-queue/{kind}/{c['id']}")["version"]
        return self.post(who, f"/admin/case-queue/{kind}/{c['id']}/{action}", {"request_id": self.token(), "expected_version": v, **body}, expected)

    def test_payment_dispute_goes_to_finance_and_only_finance_decides(self):
        agent, money = self.staff("support-one", "SUPPORT"), self.staff("money-one", "TREASURER")
        r = self.assigned()
        c = self.post("rider-test", f"/requests/{r['id']}/support", {"request_id": self.token(), "kind": "PAYMENT",
                                                                     "item_category": None, "share_with_counterpart": False}, 201)
        self.assertEqual(self.get("money-one", "/admin/case-queue")["total"], 0)
        self.qpost("support-one", c, "claim")
        row = self.qpost("support-one", c, "escalate", to="FINANCE", reason="COLLECTION_DISPUTE")
        self.assertEqual((row["state"], row["escalation"], row["assignee"]), ("ESCALATED", "FINANCE", None))
        self.bad(403, lambda: self.post("support-one", f"/support-cases/{c['id']}/decision", {"request_id": self.token(),
                 "expected_version": c["version"], "decision": "ACKNOWLEDGE", "reason": "REVIEW_IN_PROGRESS"}))
        self.bad(403, lambda: self.qpost("support-one", c, "claim"))
        self.assertEqual([x["id"] for x in self.get("money-one", "/admin/case-queue")["items"]], [c["id"]])
        self.qpost("money-one", c, "claim")
        ack = self.post("money-one", f"/support-cases/{c['id']}/decision", {"request_id": self.token(), "expected_version": c["version"],
                                                                            "decision": "ACKNOWLEDGE", "reason": "REVIEW_IN_PROGRESS"})
        self.post("money-one", f"/support-cases/{c['id']}/decision", {"request_id": self.token(), "expected_version": ack["version"],
                                                                      "decision": "RESOLVE", "reason": "INFORMATION_PROVIDED"})
        [mine] = self.get("rider-test", "/my-cases")
        self.assertEqual((mine["status"], mine["closure"]), ("CLOSED", "We sent you the information you needed."))
        self.assertEqual(mine["messages"][0]["text"], "A specialist team is reviewing this now.")
        self.assertTrue(agent and money)

    def test_escalation_to_safety_opens_a_linked_report_support_cannot_clear(self):
        self.staff("support-one", "SUPPORT")
        r = self.assigned()
        c = self.post("rider-test", f"/requests/{r['id']}/support", {"request_id": self.token(), "kind": "SERVICE",
                                                                     "item_category": None, "share_with_counterpart": False}, 201)
        self.bad(409, lambda: self.qpost("support-one", c, "escalate", to="FINANCE", reason="FARE_DISPUTE"))
        row = self.qpost("support-one", c, "escalate", to="SAFETY", reason="UNSAFE_DRIVING")
        self.assertEqual((row["escalation"], row["priority"]), ("SAFETY", "P1"))
        kind, sid = row["linked"].split(":")
        self.assertEqual(kind, "safety")
        report = next(x for x in self.get("review-test", "/safety-cases") if x["id"] == sid)
        self.assertEqual((report["category"], report["status"], report["assignment_driver"]), ("UNSAFE_DRIVING", "OPEN", self.actors["driver-test"]))
        self.bad(403, lambda: self.post("support-one", f"/support-cases/{c['id']}/decision", {"request_id": self.token(),
                 "expected_version": c["version"], "decision": "ACKNOWLEDGE", "reason": "REVIEW_IN_PROGRESS"}))
        self.bad(409, lambda: self.qpost("review-test", c, "escalate", to="SAFETY", reason="OTHER_SAFETY"))   # never twice, never undone
        mine = self.get("rider-test", "/my-cases")
        self.assertEqual([(m["kind"], m["status"]) for m in mine], [("support", "WITH_SAFETY_TEAM")], "one case for the rider, not two")

    def test_rider_gets_an_inbox_notice_and_old_cases_stay_searchable(self):
        r = self.assigned()
        c = self.post("rider-test", f"/requests/{r['id']}/support", {"request_id": self.token(), "kind": "BOOKING",
                                                                     "item_category": None, "share_with_counterpart": False}, 201)
        self.qpost("review-test", c, "message", template="CHECKING", wait=False)
        notices = [n for n in self.get("rider-test", "/notifications") if n["kind"] == "CASE_UPDATE"]
        self.assertEqual([n["case_ref"] for n in notices], [case_ref(c["id"])])
        self.assertEqual([n for n in self.get("driver-test", "/notifications") if n["kind"] == "CASE_UPDATE"], [])
        ack = self.post("review-test", f"/support-cases/{c['id']}/decision", {"request_id": self.token(), "expected_version": c["version"],
                                                                              "decision": "ACKNOWLEDGE", "reason": "REVIEW_IN_PROGRESS"})
        self.post("review-test", f"/support-cases/{c['id']}/decision", {"request_id": self.token(), "expected_version": ack["version"],
                                                                        "decision": "RESOLVE", "reason": "NO_ACTION_REQUIRED"})
        self.now += timedelta(days=30)
        self.market = self.reopen()
        self.login("review-test")
        hit = self.get("review-test", "/admin/case-queue?state=RESOLVED&q=" + case_ref(c["id"]))
        self.assertEqual([(x["id"], x["closure"]) for x in hit["items"]], [(c["id"], "NO_ACTION_REQUIRED")])

    def test_reporter_withdraws_and_reopens_once_as_the_case_list_offers(self):
        r = self.assigned()
        c = self.post("rider-test", f"/requests/{r['id']}/support", {"request_id": self.token(), "kind": "SERVICE",
                                                                     "item_category": None, "share_with_counterpart": False}, 201)
        [mine] = self.get("rider-test", "/my-cases")
        self.assertEqual(mine["case_actions"], ["WITHDRAW"])
        self.post("rider-test", f"/support-cases/{c['id']}/withdraw", {"request_id": self.token(), "expected_version": mine["version"]})
        [mine] = self.get("rider-test", "/my-cases")
        self.assertEqual((mine["status"], mine["closure"], mine["case_actions"]), ("CLOSED", "You withdrew this request.", ["REOPEN"]))
        self.assertEqual(self.get("review-test", "/admin/case-queue?state=RESOLVED")["counts"]["RESOLVED"], 1)
        self.post("rider-test", f"/support-cases/{c['id']}/reopen", {"request_id": self.token(), "expected_version": mine["version"]})
        [mine] = self.get("rider-test", "/my-cases")
        self.assertEqual((mine["status"], mine["case_actions"]), ("RECEIVED", ["WITHDRAW"]))
        self.post("rider-test", f"/support-cases/{c['id']}/withdraw", {"request_id": self.token(), "expected_version": mine["version"]})
        [mine] = self.get("rider-test", "/my-cases")
        self.assertEqual(mine["case_actions"], [], "a second reopen after withdrawing is not offered")
        self.bad(409, lambda: self.post("rider-test", f"/support-cases/{c['id']}/reopen", {"request_id": self.token(), "expected_version": mine["version"]}))


for _name in [n for n in dir(_base.PilotTests) if n.startswith("test_")]:
    setattr(PilotQueue, _name, None)


if __name__ == "__main__":
    unittest.main()
