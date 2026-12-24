# SPDX-License-Identifier: AGPL-3.0-only
"""Admin console for the co-op team: roles, permissions, an audit log and read views.

Modelled on Namma Yatri's provider dashboard (Backend/app/dashboard): a role bundles
capabilities, every staff route names the capability it needs, anything not granted is
refused (no fallback), and access changes are written to an audit log with before,
after and reason. Co-op twist: an elected auditor can read everything, including the
log, and change nothing. Synthetic data only.
"""
import re
from copy import deepcopy
from urllib.parse import parse_qs, urlsplit

from .app import Problem
from .community_market import fields, new_id, request_id

READ = frozenset({"rides.read", "people.read", "cases.read", "payments.read", "ops.read", "finance.read", "drivers.read"})
ALL = READ | {"drivers.verify", "cases.decide", "support.decide", "dispatch.run", "recovery.act", "offers.review", "finance.decide", "staff.manage", "audit.read",
             "policy.propose", "policy.publish"}

# Role -> (title, what the role is for, capabilities).
STAFF_ROLES = {
    "LEAD": ("Operations lead", "Everything, including the older operations console.", ALL),
    "ADMIN": ("Co-op admin", "Manages who is on the team and what each person can do, and approves service rule changes. Reads everything.",
              READ | {"staff.manage", "audit.read", "policy.publish"}),
    "SUPPORT": ("Support agent", "Looks up rides, riders, drivers and payments to answer questions.",
                frozenset({"rides.read", "people.read", "cases.read", "payments.read", "support.decide"})),
    "SAFETY": ("Safety reviewer", "Reviews safety reports and closes them.",
               frozenset({"rides.read", "people.read", "cases.read", "cases.decide", "support.decide"})),
    "OPERATIONS": ("Dispatch and operations", "Keeps rides moving: dispatch, recovery, offer review, and drafting service rule changes.",
                   frozenset({"rides.read", "people.read", "ops.read", "dispatch.run", "recovery.act", "offers.review", "policy.propose"})),
    "MEMBERSHIP": ("Membership", "Checks new drivers' documents and decides the cases the automatic checks can't.",
                   frozenset({"rides.read", "people.read", "drivers.read", "drivers.verify"})),
    "TREASURER": ("Treasurer", "Watches the money: in-app payments, card fees and what drivers owe the co-op.",
                  frozenset({"rides.read", "people.read", "payments.read", "finance.read", "finance.decide"})),
    "AUDITOR": ("Auditor", "Elected by members. Reads everything, including the audit log. Changes nothing.",
                READ | {"audit.read"}),
}
ASSIGNABLE = tuple(r for r in STAFF_ROLES if r != "LEAD")
ELEVATED_ROLES = ("ADMIN", "TREASURER", "AUDITOR")    # need a second admin's approval (#137)

# Synthetic team for the quick demo. "reviewer" is the original all-access identity.
DEMO_STAFF = {
    "reviewer": "LEAD",
    "staff-admin": "ADMIN",
    "staff-support": "SUPPORT",
    "staff-safety": "SAFETY",
    "staff-ops": "OPERATIONS",
    "staff-treasurer": "TREASURER",
    "staff-membership": "MEMBERSHIP",
    "staff-auditor": "AUDITOR",
}

# The capability each existing staff route needs. Anything else is refused for every
# role but LEAD: a new staff route has to be added here before the team can use it.
UUID = r"[a-f0-9-]{36}"
GATES = (
    ("GET", r"/safety-cases", "cases.read"),
    ("POST", rf"/safety-cases/{UUID}/decision", "cases.decide"),
    ("GET", r"/sos-alerts", "cases.read"),
    ("POST", rf"/sos-alerts/{UUID}/close", "cases.decide"),
    ("GET", r"/ops-status", "ops.read"),
    ("POST", r"/dispatch-cycle", "dispatch.run"),
    ("GET", r"/recovery-desk", "ops.read"),
    ("POST", rf"/requests/{UUID}/(flight|retry)", "recovery.act"),
    ("GET", r"/reviews", "offers.review"),
    ("POST", rf"/reviews/{UUID}/decision", "offers.review"),
    # Signed-in pilot staff routes (#137): each role gets what its description promises.
    ("GET", r"/return-impact", "ops.read"),
    ("POST", rf"/requests/{UUID}/flight-observation", "recovery.act"),
    ("POST", rf"/requests/{UUID}/(review-reset|review-recovery)", "recovery.act"),
    ("POST", r"/eligibility/[a-z0-9-]{1,80}/decision", "drivers.verify"),
    ("GET", r"/onboarding-queue", "drivers.read"),
    ("POST", r"/onboarding/[a-z0-9-]{1,80}/decision", "drivers.verify"),
    ("POST", rf"/safety-restrictions/{UUID}/decision", "cases.decide"),
    ("GET", r"/support-cases", "cases.read"),
    ("POST", rf"/support-cases/{UUID}/decision", "support.decide"),
    ("POST", rf"/support-cases/{UUID}/(share|respond)", "cases.decide"),
    ("GET", r"/finance-desk|/finance-journal", "finance.read"),
    ("POST", rf"/finance/{UUID}/(payout|refund)", "finance.decide"),
    ("GET", r"/public/.*|/health", None),
)
# Console routes and the capability each needs, for the permission view (#137). "member" means
# any active team member.
ADMIN_ROUTES = (
    ("GET", "/admin/me", None), ("GET", "/admin/overview", None), ("GET", "/admin/team", None),
    ("GET", "/admin/permissions", None), ("GET", "/admin/staff", None),
    ("GET", "/admin/rides", "rides.read"), ("GET", "/admin/people", "people.read"),
    ("GET", "/admin/case-queue", "cases.read"), ("GET", "/admin/case-queue/{kind}/{id}", "cases.read"),
    ("POST", "/admin/case-queue/{kind}/{id}/{action}", "cases.read"),
    ("GET", "/admin/finance/summary", "finance.read"), ("GET", "/admin/finance/rides", "finance.read"),
    ("GET", "/admin/finance/drivers", "finance.read"), ("GET", "/admin/finance/exceptions", "finance.read"),
    ("GET", "/admin/finance/export", "finance.read"), ("POST", "/admin/finance/exceptions/{code}/{ride_id}/review", "finance.decide"),
    ("GET", "/admin/rides/search", "rides.read"), ("GET", "/admin/people/search", "people.read"),
    ("GET", "/admin/dashboard", "rides.read"),
    ("POST", "/admin/staff/{id}", "staff.manage"), ("GET", "/admin/team/candidates", "staff.manage"),
    ("POST", "/admin/team/invites", "staff.manage"), ("POST", "/admin/team/requests/{id}/review", "staff.manage"),
    ("POST", "/admin/team/requests/{id}/revoke", "staff.manage"), ("POST", "/admin/team/{id}/status", "staff.manage"),
    ("GET", "/admin/team/requests", "staff.manage"), ("GET", "/admin/audit", "audit.read"),
    ("GET", "/admin/audit-log", "audit.read"), ("POST", "/admin/cases/{kind}/{id}/assign", "cases.decide"),
    ("GET", "/admin/verifications", "drivers.read"), ("POST", "/admin/verifications/{id}/decision", "drivers.verify"),
    ("GET", "/admin/vehicles", "drivers.read"), ("POST", "/admin/vehicles/{id}/decision", "drivers.verify"),
    ("GET", "/admin/service-policy", None), ("GET", "/admin/service-policy/{id}/preview", None),
    ("POST", "/admin/service-policy/drafts", "policy.propose"), ("POST", "/admin/service-policy/{id}/edit", "policy.propose"),
    ("POST", "/admin/service-policy/{id}/submit", "policy.propose"), ("POST", "/admin/service-policy/{id}/review", "policy.publish"),
    ("POST", "/admin/service-policy/{id}/withdraw", "policy.propose"),   # the author, before review
    ("POST", "/admin/service-policy/{id}/withdraw", "policy.publish"),   # a publisher, before an approved version's time
)
AUDIT_LIMIT = 2000
REASON_MAX = 200
LIST_LIMIT = 200
OPEN_STATES = ("REQUESTED", "RECOVERY_PENDING")
LIVE_STATES = ("ASSIGNED", "IN_PROGRESS")


def gate(method, path):
    """(known, capability): known is False for a route no team role may use."""
    for verb, pattern, cap in GATES:
        if verb == method and re.fullmatch(pattern, path):
            return True, cap
    return False, None


def label(path):
    """/safety-cases/<id>/decision -> safety-cases.decision (ids live in target)."""
    parts = [p for p in path.split("/") if p and not re.fullmatch(UUID, p)]
    return ".".join(parts) or "root"


class StaffConsole:
    """Mixed into CommunityMarket. Needs _requests, _cases, _events, _profiles, _availability."""

    def _audit_for(self, subjects):
        """Audit events about these subjects: stored ones (SQLite) plus this request's."""
        query = getattr(self, "_audit_query", None)
        stored = query(sorted(subjects)) if query else []
        seen = {e["event_id"] for e in stored}
        return stored + [e for e in self._events if e.get("subject") in subjects and e["event_id"] not in seen]

    STAFF_DEFAULTS = DEMO_STAFF
    DEMO_UNASSIGNED = ("staff-new",)

    # ---- roles and permissions ----
    def staff_role(self, uid):
        row = self._staff.get(uid)
        if row and row.get("role"):
            return row["role"]
        if uid in self.STAFF_DEFAULTS:
            return self.STAFF_DEFAULTS[uid]
        # Signed-in pilot: the founding staff account (the first one set up on the server) is the
        # operations lead. Any later staff account has no role until invited and accepted (#137).
        if self._role(uid) == "reviewer" and self._founding_lead() == uid:
            return "LEAD"
        return None

    def _founding_lead(self):
        marked = [i for i, row in self._staff.items() if row.get("founding")]
        if marked:
            return marked[0]
        staff = self._staff_accounts()
        return staff[0] if len(staff) == 1 else None   # stores from before #137 with one staff account

    def staff_caps(self, uid):
        role = self.staff_role(uid)
        if role not in STAFF_ROLES or self.staff_status(uid) != "ACTIVE":
            return frozenset()
        return STAFF_ROLES[role][2]

    def _need(self, uid, cap):
        if cap not in self.staff_caps(uid):
            raise Problem(403, "Your team role can't do this. Ask a co-op admin.")

    def _staff_ids(self):
        ids = set(self.STAFF_DEFAULTS) | set(self._staff) | set(self._staff_accounts())
        return sorted(i for i in ids if self._role(i) == "reviewer")

    def _staff_accounts(self):
        # Signed-in mode: reviewer accounts. The quick demo has only the demo team.
        return [i for i, a in getattr(self, "_accounts", {}).items() if a.get("role") == "reviewer"]

    def _audit(self, uid, action, target=None, before=None, after=None, reason=None, request_id=None):
        entry = {"id": new_id(), "actor": uid, "actor_role": self.staff_role(uid), "action": action,
                 "target": target, "before": before, "after": after, "reason": reason,
                 "at": self.clock().isoformat(), "synthetic": True}
        if request_id:
            entry["request_id"] = request_id
        self._staff_audit[entry["id"]] = entry
        if len(self._staff_audit) > AUDIT_LIMIT:
            for old in sorted(self._staff_audit.values(), key=lambda e: e["at"])[:len(self._staff_audit) - AUDIT_LIMIT]:
                self._staff_audit.pop(old["id"], None)

    # ---- entry point for every staff request ----
    def staff_dispatch(self, method, path, uid, body, route):
        if path.startswith("/team/invitations"):        # a staff account answering its invitation
            return self._invitation_route(uid, method, path, body)
        role = self.staff_role(uid)
        if role not in STAFF_ROLES:
            raise Problem(403, "No team role yet. Ask a co-op admin.")
        status = self.staff_status(uid)
        if status != "ACTIVE":
            raise Problem(403, "Your team access is " + ("suspended" if status == "SUSPENDED" else "ended") + ". Ask a co-op admin.")
        if path.startswith("/admin/"):
            self._refresh()
            parts = urlsplit(path)
            query = {k: v[0] for k, v in parse_qs(parts.query).items()}
            return self._admin(uid, method, parts.path, body, query)
        known, cap = gate(method, path)
        decided = re.fullmatch(rf"/(safety-cases|support-cases|sos-alerts)/({UUID})/(decision|close)", path)
        # #135: a case decision is allowed by who can work that case (an escalated case only by its team);
        # the static gate applies when there is no such case.
        handled = method == "POST" and decided and self.case_decision_guard(
            uid, {"safety-cases": "safety", "support-cases": "support", "sos-alerts": "sos"}[decided.group(1)], decided.group(2))
        if not handled and role != "LEAD" and (not known or (cap and cap not in STAFF_ROLES[role][2])):
            raise Problem(403, "Your team role can't do this. Ask a co-op admin.")
        status, result = route()
        if method == "POST" and status < 400:
            target = next(iter(re.findall(UUID, path)), None)
            why = (body or {}).get("reason") or (body or {}).get("decision")
            key = (body or {}).get("request_id")
            # A repeated request (same request_id) returns the first result: it is not a second action.
            if not (isinstance(key, str) and any(e.get("request_id") == key and e["actor"] == uid and e["action"] == label(path)
                                                 and e["target"] == target for e in self._staff_audit.values())):
                self._audit(uid, label(path), target, reason=why if isinstance(why, str) else None,
                            request_id=key if isinstance(key, str) else None)
        return status, result

    def _invitation_route(self, uid, method, path, body):
        if self._role(uid) != "reviewer":
            raise Problem(403, "Only staff accounts can join the team")
        if path == "/team/invitations" and method == "GET":
            return 200, self.my_invitations(uid)
        m = re.fullmatch(rf"/team/invitations/({UUID})/answer", path)
        if m and method == "POST":
            return 200, self.answer_invitation(uid, m.group(1), body)
        raise Problem(404, "Endpoint unavailable")

    def permission_matrix(self):
        """Every staff route, the capability it needs and which roles have it (#137)."""
        rows = [{"method": v, "route": p, "capability": c,
                 "roles": sorted(r for r, (_, _, caps) in STAFF_ROLES.items() if c is None or c in caps)}
                for v, p, c in GATES]
        rows += [{"method": v, "route": p, "capability": c,
                  "roles": sorted(r for r, (_, _, caps) in STAFF_ROLES.items() if c is None or c in caps)}
                 for v, p, c in ADMIN_ROUTES]
        return {"roles": [{"role": r, "title": t, "about": a, "capabilities": sorted(c), "elevated": r in ELEVATED_ROLES}
                          for r, (t, a, c) in STAFF_ROLES.items()], "routes": rows,
                "rule": "Anything not listed is refused for every role but the operations lead."}

    def _admin(self, uid, method, path, body, query=None):
        query = query or {}
        if path == "/admin/team" and method == "GET":
            return 200, self.team_roster(query)
        if path == "/admin/permissions" and method == "GET":
            return 200, self.permission_matrix()
        if path == "/admin/team/requests" and method == "GET":
            if not ({"staff.manage", "audit.read"} & self.staff_caps(uid)):
                raise Problem(403, "Your team role can't do this. Ask a co-op admin.")
            return 200, self.team_requests(query)
        if path == "/admin/team/candidates" and method == "GET":
            self._need(uid, "staff.manage")
            return 200, self.staff_candidates()
        if path == "/admin/team/invites" and method == "POST":
            self._need(uid, "staff.manage")
            return self.invite_staff(uid, body)
        m = re.fullmatch(rf"/admin/team/requests/({UUID})/(review|revoke)", path)
        if m and method == "POST":
            self._need(uid, "staff.manage")
            fn = self.review_staff_request if m.group(2) == "review" else self.revoke_staff_request
            return 200, fn(uid, m.group(1), body)
        m = re.fullmatch(r"/admin/team/([a-z0-9][a-z0-9_-]{1,63})/status", path)
        if m and method == "POST":
            self._need(uid, "staff.manage")
            return 200, self.set_member_status(uid, m.group(1), body)
        m = re.fullmatch(rf"/admin/cases/(safety|sos|support)/({UUID})/assign", path)
        if m and method == "POST":
            self._need(uid, "cases.decide")
            return 200, self.assign_case(uid, m.group(1), m.group(2), body)
        if path == "/admin/audit-log" and method == "GET":
            self._need(uid, "audit.read")
            return 200, self.audit_page(query)
        if path == "/admin/me" and method == "GET":
            return 200, self.admin_me(uid)
        if path == "/admin/overview" and method == "GET":
            return 200, self.admin_overview(uid)
        # #136: finance reconciliation. Reports are GET only and never change anything.
        reports = {"/admin/finance/summary": self.finance_summary, "/admin/finance/rides": self.finance_rides,
                   "/admin/finance/drivers": self.finance_drivers, "/admin/finance/exceptions": self.finance_exceptions,
                   "/admin/finance/export": self.finance_export}
        if path in reports and method == "GET":
            self._need(uid, "finance.read")
            return 200, reports[path](uid, query)
        m = re.fullmatch(rf"/admin/finance/exceptions/([A-Z0-9_]{{3,40}})/({UUID})/review", path)
        if m and method == "POST":
            self._need(uid, "finance.decide")
            return 200, self.review_finance_exception(uid, m.group(1), m.group(2), body)
        # #140: versioned service rules. Any team member reads them; drafting and approving need their own capability.
        if path == "/admin/service-policy" and method == "GET":
            return 200, self.service_policy(uid, query)
        if path == "/admin/service-policy/drafts" and method == "POST":
            return 201, self.draft_service_policy(uid, body)
        m = re.fullmatch(rf"/admin/service-policy/({UUID})/preview", path)
        if m and method == "GET":
            return 200, self.preview_service_policy(uid, m.group(1), query)
        m = re.fullmatch(rf"/admin/service-policy/({UUID})/(edit|submit|review|withdraw)", path)
        if m and method == "POST":
            fn = {"edit": self.edit_service_policy, "submit": self.submit_service_policy,
                  "review": self.review_service_policy, "withdraw": self.withdraw_service_policy}[m.group(2)]
            return 200, fn(uid, m.group(1), body)
        if path == "/admin/case-queue" and method == "GET":
            if not ({"cases.read", "finance.decide"} & self.staff_caps(uid)):
                raise Problem(403, "Your team role can't do this. Ask a co-op admin.")
            return 200, self.case_queue(uid, query)
        m = re.fullmatch(rf"/admin/case-queue/(safety|sos|support)/({UUID})", path)
        if m and method == "GET":
            return 200, self.case_detail(uid, m.group(1), m.group(2))
        m = re.fullmatch(rf"/admin/case-queue/(safety|sos|support)/({UUID})/([a-z]+)", path)
        if m and method == "POST":
            return 200, self.case_action(uid, m.group(1), m.group(2), m.group(3), body)
        if path == "/admin/rides/search" and method == "GET":
            self._need(uid, "rides.read")
            return 200, self.admin_ride_search(query)
        if path == "/admin/people/search" and method == "GET":
            self._need(uid, "people.read")
            return 200, self.admin_people_search(uid, query)
        if path == "/admin/dashboard" and method == "GET":
            if not ({"rides.read", "ops.read"} & self.staff_caps(uid)):
                raise Problem(403, "Your team role can't do this. Ask a co-op admin.")
            return 200, self.admin_dashboard(query)
        if path == "/admin/rides" and method == "GET":
            self._need(uid, "rides.read")
            return 200, self.admin_rides()
        m = re.fullmatch(rf"/admin/rides/({UUID})", path)
        if m and method == "GET":
            self._need(uid, "rides.read")
            return 200, self.admin_ride(uid, m.group(1))
        if path == "/admin/people" and method == "GET":
            self._need(uid, "people.read")
            return 200, self.admin_people(uid)
        if path == "/admin/staff" and method == "GET":
            return 200, self.admin_staff()
        m = re.fullmatch(r"/admin/staff/([a-z0-9][a-z0-9_-]{1,63})", path)
        if m and method == "POST":
            self._need(uid, "staff.manage")
            return self.set_staff_role(uid, m.group(1), body)
        if path == "/admin/verifications" and method == "GET":
            self._need(uid, "drivers.read")
            return 200, self.admin_verifications()
        m = re.fullmatch(r"/admin/verifications/([a-z0-9][a-z0-9_-]{1,63})/decision", path)
        if m and method == "POST":
            self._need(uid, "drivers.verify")
            return 200, self.decide_verification(uid, m.group(1), body)
        if path == "/admin/vehicles" and method == "GET":
            self._need(uid, "drivers.read")
            self._refresh()
            return 200, self.vehicle_queue()
        m = re.fullmatch(r"/admin/vehicles/([A-Za-z0-9-]{1,40})/(decision|hold)", path)
        if m and method == "POST":
            self._need(uid, "drivers.verify")
            return (self.vehicle_decide if m.group(2) == "decision" else self.vehicle_hold)(uid, m.group(1), body)
        if path == "/admin/audit" and method == "GET":
            self._need(uid, "audit.read")
            rows = sorted(self._staff_audit.values(), key=lambda e: e["at"], reverse=True)[:LIST_LIMIT]
            return 200, deepcopy(rows)
        raise Problem(404, "Endpoint unavailable for this team role")

    # ---- views ----
    def admin_me(self, uid):
        role = self.staff_role(uid)
        return {"id": uid, "staff_role": role, "title": STAFF_ROLES[role][0], "about": STAFF_ROLES[role][1],
                "capabilities": sorted(STAFF_ROLES[role][2]),
                "roles": [{"role": r, "title": t, "about": a, "capabilities": sorted(c), "elevated": r in ELEVATED_ROLES}
                          for r, (t, a, c) in STAFF_ROLES.items()]}

    def admin_overview(self, uid):
        caps = self.staff_caps(uid)
        rides = list(self._requests.values())
        by_status = dict(self._archived().status_counts())
        for r in rides:
            by_status[r["status"]] = by_status.get(r["status"], 0) + 1
        now = self.clock()
        online = sum(1 for d, a in self._availability.items() if a.get("available") and a.get("until", "") > now.isoformat())
        result = {"staff_role": self.staff_role(uid), "rides_by_status": by_status, "drivers_online": online,
                  "open_cases": sum(1 for c in self._cases.values() if c["status"] != "RESOLVED"), "attention": []}
        attention = result["attention"]
        if "cases.read" in caps:
            for c in self._cases.values():
                if c["status"] != "RESOLVED":
                    attention.append({"kind": "SAFETY_CASE", "id": c["id"], "ride_id": c["ride_id"], "status": c["status"],
                                      "category": c["category"], "since": c["created_at"]})
        if "rides.read" in caps or "ops.read" in caps:
            for r in rides:
                if r["status"] == "RECOVERY_PENDING":
                    attention.append({"kind": "RECOVERY", "id": r["id"], "ride_id": r["id"], "status": r["status"], "since": r["pickup_at"]})
                elif r["status"] == "REQUESTED" and self._request_view(r, share_readiness=False).get("dispatch_status") == "SUPPORT_REQUIRED":
                    attention.append({"kind": "NO_DRIVER", "id": r["id"], "ride_id": r["id"], "status": r["status"], "since": r["pickup_at"]})
        if "payments.read" in caps:
            result["money"] = self.money_overview()
            for r in rides:
                p = r.get("locked_pricing") or {}
                if r["status"] == "COMPLETED" and p.get("collection") == "IN_APP" and r.get("collection_status") != "PAID":
                    attention.append({"kind": "UNPAID", "id": r["id"], "ride_id": r["id"], "status": r.get("collection_status") or "DUE",
                                      "since": r.get("completed_at") or r["pickup_at"]})
        attention.sort(key=lambda a: a["since"])
        del attention[LIST_LIMIT:]
        return result

    def _ride_row(self, r):
        p = r.get("locked_pricing") or {}
        return {"id": r["id"], "status": r["status"], "direction": r.get("direction"), "airport": r.get("airport"),
                "zone": r.get("zone"), "destination_zone": r.get("destination_zone"), "pickup_at": r["pickup_at"],
                "rider": r["passenger"], "driver": r.get("driver"), "vehicle": r.get("vehicle"),
                "price_mode": r.get("price_mode", "OFFERS"), "total_cents": p.get("total_cents"),
                "collection": p.get("collection"), "collection_status": r.get("collection_status"),
                "safety_review_required": bool(r.get("safety_review_required"))}

    def admin_rides(self):
        past = self._archived().rides(limit=LIST_LIMIT)
        rows = sorted(list(self._requests.values()) + past, key=lambda r: r["pickup_at"], reverse=True)[:LIST_LIMIT]
        with self._with_history(past):
            return [self._ride_row(self._requests.get(r["id"], r)) for r in rows]

    def admin_ride(self, uid, rid):
        # An archived ride opened by its id is brought back into the working set by the store first.
        r = self._requests.get(rid)
        if not r:
            raise Problem(404, "Ride not found")
        caps = self.staff_caps(uid)
        view = self._request_view(r, share_readiness=False)
        view["rider"] = r["passenger"]
        cases = [c for c in self._cases.values() if c["ride_id"] == rid]
        subjects = {rid} | {c["id"] for c in cases} | {o["id"] for o in self._offers.values() if o.get("request") == rid}
        timeline = self._audit_for(subjects)
        out = {"ride": view, "row": self._ride_row(r), "timeline": deepcopy(timeline[-100:]),
               "offers": sum(1 for o in self._offers.values() if o.get("request") == rid),
               **self._workbench_detail(uid, r, timeline)}
        if "cases.read" in caps:
            out["cases"] = [self._case_view(c) for c in cases]
        if "payments.read" not in caps:
            for k in ("collected_method", "collected_at", "paid_at", "payment_requested_at"):
                view.pop(k, None)
        return out

    def admin_people(self, uid):
        caps = self.staff_caps(uid)
        rides = list(self._requests.values())
        riders = {}
        for r in rides:
            row = riders.setdefault(r["passenger"], {"id": r["passenger"], "rides": 0, "completed": 0, "cancelled": 0, "active": 0})
            row["rides"] += 1
            row["completed"] += r["status"] == "COMPLETED"
            row["cancelled"] += r["status"] in ("CANCELLED", "EXPIRED")
            row["active"] += r["status"] in OPEN_STATES + LIVE_STATES
        past = self._archived().people()
        for rid_, counts in past["riders"].items():
            row = riders.setdefault(rid_, {"id": rid_, "rides": 0, "completed": 0, "cancelled": 0, "active": 0})
            for k in ("rides", "completed", "cancelled"):
                row[k] += counts[k]
        drivers = {}
        for d in set(self._profiles) | {r["driver"] for r in rides if r.get("driver")} | set(past["drivers"]):
            done = [r for r in rides if r.get("driver") == d and r["status"] == "COMPLETED"]
            a = self._availability.get(d, {})
            settings = getattr(self, "_pay_settings", {}).get(d)
            old = past["drivers"].get(d, {"completed": 0, "payout_cents": 0, "owed_to_coop_cents": 0})
            row = {"id": d, "available": bool(a.get("available")) and a.get("until", "") > self.clock().isoformat(),
                   "completed": len(done) + old["completed"], "active": sum(1 for r in rides if r.get("driver") == d and r["status"] in LIVE_STATES),
                   "eligible": not self._driver_issues(d), "issues": self._driver_issues(d),
                   "collect": (settings or {}).get("collect", "EITHER")}
            drivers[d] = row
        return {"riders": sorted(riders.values(), key=lambda x: x["id"]), "drivers": sorted(drivers.values(), key=lambda x: x["id"])}

    def _driver_issues(self, driver):
        from .eligibility import evaluate
        profile = self._profiles.get(driver)
        if not profile:
            return ["NO_PROFILE"]
        probe = {"pickup_at": self.clock().isoformat(), "vehicle": profile.get("vehicle_class", "SEDAN"),
                 "airport": "IAH", "seats": 1, "bags": 0}
        try:
            return sorted({str(i) for i in evaluate(profile, probe, self.clock())})
        except (KeyError, TypeError, ValueError, AttributeError):
            return []

    def admin_staff(self):
        rows = []
        for i in self._staff_ids():
            role = self.staff_role(i)
            row = self._staff.get(i, {})
            if role is None and not row:
                continue                     # a staff account not on the team yet
            rows.append({"id": i, "staff_role": role, "title": STAFF_ROLES.get(role, ("No role",))[0],
                         "status": self.staff_status(i), "version": row.get("version", 0), "updated_by": row.get("updated_by"),
                         "reason": row.get("reason"), "updated_at": row.get("updated_at")})
        return rows

    def set_staff_role(self, uid, target, body):
        fields(body, ("request_id", "role", "reason", "expected_version"))
        key = (uid, target, "staff-role", request_id(body["request_id"]))
        prior = self._action_keys.get(key)
        if prior:
            if prior[0] != body:
                raise Problem(409, "Request ID reused")
            saved = prior[1]   # (status, result); stores from before #137 kept the result alone
            return (saved[0], deepcopy(saved[1])) if isinstance(saved, (tuple, list)) and len(saved) == 2 and isinstance(saved[0], int) \
                else (200, deepcopy(saved))
        self._admit_action(uid, "staff-role")
        if target == uid:
            raise Problem(409, "Ask another admin to change your own role")
        if target not in self._staff_ids():
            raise Problem(404, "Team member not found")
        before = self.staff_role(target)
        if before == "LEAD":
            raise Problem(409, "The operations lead's role is set when the co-op is set up")
        role = body["role"]
        if role not in ASSIGNABLE:
            raise Problem(400, "role must be one of " + ", ".join(ASSIGNABLE))
        reason = body["reason"]
        if not isinstance(reason, str) or not 3 <= len(reason.strip()) <= REASON_MAX:
            raise Problem(400, f"Give a reason (3–{REASON_MAX} characters)")
        row = self._staff.get(target, {"version": 0})
        if body["expected_version"] != row["version"]:
            raise Problem(409, "Team member changed; refresh")
        if self.staff_status(target) != "ACTIVE":
            raise Problem(409, "Only active team members can change role")
        if role in ELEVATED_ROLES:
            # #137: an elevated role needs a second admin's approval before it applies.
            result = self.request_role(uid, target, body, before)
            self._action_keys[key] = (deepcopy(body), (202, deepcopy(result)))
            return 202, result
        self._guard_coverage(target, new_role=role)
        self._write_member(target, uid, role=role, reason=reason.strip())
        self._audit(uid, "staff.role", target, before=before, after=role, reason=reason.strip())
        result = next(s for s in self.admin_staff() if s["id"] == target)
        self._action_keys[key] = (deepcopy(body), (200, deepcopy(result)))
        return 200, result
