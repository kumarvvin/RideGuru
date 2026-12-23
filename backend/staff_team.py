# SPDX-License-Identifier: AGPL-3.0-only
"""Team membership lifecycle for the co-op admin console (#137). Synthetic data only.

Builds on staff_console.py (roles, capabilities, the route gate and the audit log); this module
adds who is on the team and how they get on and off it.

Membership (one row per staff account, in `_staff`, alongside the role it already held):
    ACTIVE  <->  SUSPENDED  ->  OFFBOARDED          (offboarded is final; rejoining is a new invite)
A row with no status is ACTIVE (rows written before #137).

Requests (`_staff_requests`), one per proposed change:
    INVITE:       AWAITING_APPROVAL -> PENDING_ACCEPT -> ACCEPTED
                  (or straight to PENDING_ACCEPT for routine roles)
                  any open state -> REVOKED | EXPIRED | REJECTED | DECLINED
    ROLE_CHANGE:  AWAITING_APPROVAL -> APPLIED | REJECTED | REVOKED | EXPIRED
Elevated roles (ADMIN, TREASURER, AUDITOR) need a second, independent admin to approve: not the
person who asked and not the person it is for. Routine roles (SUPPORT, SAFETY, OPERATIONS,
MEMBERSHIP) skip that step. LEAD is never granted through the console.

Rules:
- Only an ACTIVE member with staff.manage invites, approves, changes roles or status; never for
  themselves. A suspended or offboarded member's next staff request is refused at once, whatever
  session they hold; offboarding also ends their signed-in sessions.
- Invites go to an existing staff (reviewer) account that is not on the team, one open invite
  per account, valid 72 hours, accepted once by that account. Team membership never makes anyone
  a driver: driver eligibility stays with driver accounts and their own checks.
- A member with open cases assigned can be suspended or offboarded only with a hand-off to an
  ACTIVE member who can decide cases; at least one ACTIVE member who can decide cases must remain
  while any safety case or SOS alert is open, and at least one ACTIVE staff.manage holder must
  remain (the lead always counts).
- If no second admin exists to approve an elevated request, it waits. The local operator can
  approve it from the server machine (`SQLiteMarket.staff_recovery`), recorded in the audit log
  as `local-recovery`. Nothing approves silently.
- Every write takes request_id (idempotent) and, when changing an existing row, expected_version.
  Every change is in the audit log with before, after, actor and reason.
"""
from copy import deepcopy
from datetime import timedelta

from .app import Problem, dt
from .community_market import fields as _exact, get_enum, new_id, request_id
from .staff_console import ASSIGNABLE, ELEVATED_ROLES as ELEVATED, REASON_MAX, STAFF_ROLES
INVITE_TTL = timedelta(hours=72)
OPEN = ("AWAITING_APPROVAL", "PENDING_ACCEPT")
MEMBER_STATES = ("ACTIVE", "SUSPENDED", "OFFBOARDED")
PAGE_MAX = 100
CASE_KINDS = ("safety", "sos", "support")


def fields(body, required, optional=()):
    if isinstance(body, dict) and set(required) <= set(body) <= set(required) | set(optional):
        return
    _exact(body, required)        # raises the usual "expected fields" error


def _reason(body, key="reason"):
    reason = body.get(key)
    if not isinstance(reason, str) or not 3 <= len(reason.strip()) <= REASON_MAX:
        raise Problem(400, f"Give a reason (3–{REASON_MAX} characters)")
    return reason.strip()


def page(rows, query):
    """Bounded pagination: ?limit=1..100&offset=0.. Returns {items, total, offset, limit}."""
    try:
        limit = min(PAGE_MAX, max(1, int(query.get("limit", 50))))
        offset = max(0, int(query.get("offset", 0)))
    except (TypeError, ValueError):
        raise Problem(400, "limit and offset must be whole numbers")
    return {"items": rows[offset:offset + limit], "total": len(rows), "offset": offset, "limit": limit}


class StaffTeam:
    """Mixed into CommunityMarket next to StaffConsole. Needs _staff, _staff_requests, _case_assignments."""

    # ---- membership state ----
    def staff_status(self, uid):
        row = self._staff.get(uid)
        if row:
            return row.get("status", "ACTIVE")
        return "ACTIVE" if self.staff_role(uid) else None

    def _active_with(self, cap, exclude=()):
        return [i for i in self._staff_ids() if i not in exclude and self.staff_status(i) == "ACTIVE"
                and cap in self.staff_caps(i)]

    def _write_member(self, uid, actor, **changes):
        row = dict(self._staff.get(uid) or {"version": 0, "status": "ACTIVE"})
        row.setdefault("status", "ACTIVE")
        if "role" not in row:
            row["role"] = self.staff_role(uid)
        row.update(changes, version=row["version"] + 1, updated_by=actor, updated_at=self.clock().isoformat())
        self._staff[uid] = row
        return row

    def _once_staff(self, uid, subject, action, body):
        key = (uid, subject, action, request_id(body["request_id"]))
        prior = self._action_keys.get(key)
        if prior:
            if prior[0] != body:
                raise Problem(409, "Request ID reused with different details")
            return key, deepcopy(prior[1])
        self._admit_action(uid, action)
        return key, None

    def _done(self, key, body, result):
        self._action_keys[key] = (deepcopy(body), deepcopy(result))
        return result

    def _expire_requests(self):
        now = self.clock()
        for r in self._staff_requests.values():
            if r["status"] in OPEN and dt(r["expires_at"]) <= now:
                r.update(status="EXPIRED", decided_at=now.isoformat(), version=r["version"] + 1)

    def _staff_request_view(self, r):
        v = deepcopy(r)
        v["role_title"] = STAFF_ROLES.get(r["role"], (r["role"],))[0]
        v["needs_second_admin"] = r["status"] == "AWAITING_APPROVAL"
        v["approvers_available"] = len(self._approvers(r)) if r["status"] == "AWAITING_APPROVAL" else None
        return v

    def _approvers(self, r):
        return self._active_with("staff.manage", exclude=(r["requested_by"], r["account"]))

    # ---- invitations ----
    def invite_staff(self, uid, body):
        fields(body, ("request_id", "account", "role", "reason"))
        key, prior = self._once_staff(uid, "team", "staff-invite", body)
        if prior:
            return 200, prior
        self._expire_requests()
        account, role = body["account"], body["role"]
        if role not in ASSIGNABLE:
            raise Problem(400, "role must be one of " + ", ".join(ASSIGNABLE))
        reason = _reason(body)
        if account == uid:
            raise Problem(409, "You can't invite yourself")
        if not isinstance(account, str) or self._role(account) != "reviewer" or self._deleted_account(account):
            raise Problem(404, "No staff account with that ID. Staff accounts are set up on the server.")
        if self.staff_status(account) in ("ACTIVE", "SUSPENDED"):
            raise Problem(409, "Already on the team")
        if any(r["account"] == account and r["kind"] == "INVITE" and r["status"] in OPEN for r in self._staff_requests.values()):
            raise Problem(409, "An invitation for this account is already open")
        now = self.clock()
        r = {"id": new_id(), "kind": "INVITE", "account": account, "role": role, "from_role": None,
             "status": "AWAITING_APPROVAL" if role in ELEVATED else "PENDING_ACCEPT",
             "requested_by": uid, "reason": reason, "reviewed_by": None, "review_reason": None,
             "created_at": now.isoformat(), "expires_at": (now + INVITE_TTL).isoformat(), "decided_at": None,
             "version": 1, "synthetic": True}
        self._staff_requests[r["id"]] = r
        self._audit(uid, "team.invite", account, after={"role": role, "status": r["status"]}, reason=reason)
        return 201, self._done(key, body, self._staff_request_view(r))

    def _open_request(self, rid, expected_version):
        self._expire_requests()
        r = self._staff_requests.get(rid)
        if not r:
            raise Problem(404, "Request not found")
        if r["status"] not in OPEN:
            raise Problem(409, "This request is " + r["status"].lower().replace("_", " "))
        if expected_version != r["version"]:
            raise Problem(409, "This request changed; refresh")
        return r

    def review_staff_request(self, uid, rid, body):
        fields(body, ("request_id", "expected_version", "decision", "reason"))
        key, prior = self._once_staff(uid, rid, "staff-review", body)
        if prior:
            return prior
        decision = get_enum(body["decision"], ("APPROVE", "REJECT"), "decision")
        reason = _reason(body)
        r = self._open_request(rid, body["expected_version"])
        if r["status"] != "AWAITING_APPROVAL":
            raise Problem(409, "This request doesn't need approval")
        if uid in (r["requested_by"], r["account"]):
            raise Problem(409, "A second admin has to decide this: not the person who asked or the person it's for")
        now = self.clock().isoformat()
        r.update(reviewed_by=uid, review_reason=reason, version=r["version"] + 1)
        if decision == "REJECT":
            r.update(status="REJECTED", decided_at=now)
        elif r["kind"] == "INVITE":
            r["status"] = "PENDING_ACCEPT"
        else:
            self._apply_role(uid, r, now)
        self._audit(uid, "team.review", r["account"], before="AWAITING_APPROVAL", after=r["status"], reason=reason)
        return self._done(key, body, self._staff_request_view(r))

    def local_recovery_approve(self, rid, reason):
        """Operator on the server machine approves an elevated request when no second admin exists.
        Refused while any eligible admin could decide it in the console. Audited as local-recovery."""
        if not isinstance(reason, str) or not 3 <= len(reason.strip()) <= REASON_MAX:
            raise Problem(400, f"Give a reason (3–{REASON_MAX} characters)")
        self._expire_requests()
        r = self._staff_requests.get(rid)
        if not r or r["status"] != "AWAITING_APPROVAL":
            raise Problem(409, "No request waiting for approval with that ID")
        if self._approvers(r):
            raise Problem(409, "Another admin can approve this in the console; local recovery is only for when none exists")
        now = self.clock().isoformat()
        r.update(reviewed_by="local-recovery", review_reason=reason.strip(), version=r["version"] + 1)
        if r["kind"] == "INVITE":
            r["status"] = "PENDING_ACCEPT"
        else:
            self._apply_role("local-recovery", r, now)
        self._audit("local-recovery", "team.recovery", r["account"], before="AWAITING_APPROVAL", after=r["status"], reason=reason.strip())
        return self._staff_request_view(r)

    def revoke_staff_request(self, uid, rid, body):
        fields(body, ("request_id", "expected_version", "reason"))
        key, prior = self._once_staff(uid, rid, "staff-revoke", body)
        if prior:
            return prior
        reason = _reason(body)
        r = self._open_request(rid, body["expected_version"])
        before = r["status"]
        r.update(status="REVOKED", decided_at=self.clock().isoformat(), reviewed_by=uid, review_reason=reason,
                 version=r["version"] + 1)
        self._audit(uid, "team.revoke", r["account"], before=before, after="REVOKED", reason=reason)
        return self._done(key, body, self._staff_request_view(r))

    def my_invitations(self, uid):
        self._expire_requests()
        return [self._staff_request_view(r) for r in self._staff_requests.values()
                if r["account"] == uid and r["kind"] == "INVITE" and r["status"] in OPEN]

    def answer_invitation(self, uid, rid, body):
        fields(body, ("request_id", "expected_version", "accept"))
        key, prior = self._once_staff(uid, rid, "staff-accept", body)
        if prior:
            return prior
        if not isinstance(body["accept"], bool):
            raise Problem(400, "accept must be true or false")
        r = self._open_request(rid, body["expected_version"])
        if r["kind"] != "INVITE" or r["account"] != uid:
            raise Problem(404, "Request not found")
        if r["status"] != "PENDING_ACCEPT":
            raise Problem(409, "This invitation still needs a second admin's approval")
        now = self.clock().isoformat()
        r.update(status="ACCEPTED" if body["accept"] else "DECLINED", decided_at=now, version=r["version"] + 1)
        if body["accept"]:
            self._write_member(uid, uid, role=r["role"], status="ACTIVE", joined_at=now, invited_by=r["requested_by"],
                               approved_by=r["reviewed_by"], reason=r["reason"])
        self._audit(uid, "team.accept" if body["accept"] else "team.decline", uid, after=r["role"] if body["accept"] else None)
        return self._done(key, body, self._staff_request_view(r))

    # ---- role changes (existing route POST /admin/staff/{id}) ----
    def request_role(self, uid, target, body, before):
        """Elevated role: a ROLE_CHANGE request that a second admin approves. Returns (202, request)."""
        if any(r["account"] == target and r["kind"] == "ROLE_CHANGE" and r["status"] in OPEN for r in self._staff_requests.values()):
            raise Problem(409, "A role change for this person is already waiting for approval")
        now = self.clock()
        r = {"id": new_id(), "kind": "ROLE_CHANGE", "account": target, "role": body["role"], "from_role": before,
             "status": "AWAITING_APPROVAL", "requested_by": uid, "reason": body["reason"].strip(), "reviewed_by": None,
             "review_reason": None, "created_at": now.isoformat(), "expires_at": (now + INVITE_TTL).isoformat(),
             "decided_at": None, "version": 1, "member_version": (self._staff.get(target) or {}).get("version", 0),
             "synthetic": True}
        self._staff_requests[r["id"]] = r
        self._audit(uid, "team.role-request", target, before=before, after=body["role"], reason=r["reason"])
        return self._staff_request_view(r)

    def _apply_role(self, uid, r, now):
        if self.staff_status(r["account"]) != "ACTIVE":
            raise Problem(409, "This person is no longer an active team member")
        if (self._staff.get(r["account"]) or {}).get("version", 0) != r["member_version"]:
            raise Problem(409, "This person's membership changed since the request; ask again")
        self._guard_coverage(r["account"], new_role=r["role"])
        self._write_member(r["account"], uid, role=r["role"], reason=r["reason"])
        r.update(status="APPLIED", decided_at=now)
        self._audit(uid, "staff.role", r["account"], before=r["from_role"], after=r["role"], reason=r["reason"])

    # ---- suspend, reactivate, offboard ----
    def _guard_coverage(self, target, new_role=None, leaving=False):
        """Keep someone able to manage the team and someone able to decide open safety cases."""
        def keeps(cap):
            if self.staff_role(target) == "LEAD":
                return True
            still = (not leaving) and cap in STAFF_ROLES.get(new_role or self.staff_role(target), ("", "", ()))[2]
            return still or bool(self._active_with(cap, exclude=(target,)))
        if not keeps("staff.manage"):
            raise Problem(409, "Someone else must be able to manage the team first")
        open_safety = any(c["status"] != "RESOLVED" for c in self._cases.values()) or \
            any(a.get("status") == "OPEN" for a in getattr(self, "_sos_alerts", {}).values())
        if open_safety and not keeps("cases.decide"):
            raise Problem(409, "Open safety cases need another active member who can decide them")

    def assigned_cases(self, uid):
        return sorted(k for k, a in self._case_assignments.items() if a["staff"] == uid and self._case_open(k))

    def _case_open(self, key):
        kind, cid = key.split(":", 1)
        if kind == "safety":
            c = self._cases.get(cid)
            return bool(c) and c["status"] != "RESOLVED"
        if kind == "sos":
            a = getattr(self, "_sos_alerts", {}).get(cid)
            return bool(a) and a.get("status") == "ACTIVE"
        c = getattr(self, "_support_cases", {}).get(cid)
        return bool(c) and c.get("status") not in ("RESOLVED", "WITHDRAWN", "CLOSED")

    def assign_case(self, uid, kind, cid, body):
        """Give an open case an owner. #135 builds the queue on this; #137 uses it for hand-offs."""
        fields(body, ("request_id", "staff"))
        key, prior = self._once_staff(uid, kind + ":" + cid, "case-assign", body)
        if prior:
            return prior
        if kind not in CASE_KINDS:
            raise Problem(404, "Unknown case kind")
        ckey = kind + ":" + cid
        if not self._case_open(ckey):
            raise Problem(404, "Open case not found")
        staff = body["staff"]
        need = "cases.read" if kind == "support" else "cases.decide"
        if staff not in self._active_with(need):
            raise Problem(409, "Assign to an active team member who can work this case")
        before = (self._case_assignments.get(ckey) or {}).get("staff")
        self._case_assignments[ckey] = {"kind": kind, "case_id": cid, "staff": staff, "assigned_by": uid,
                                        "assigned_at": self.clock().isoformat()}
        self._audit(uid, "case.assign", cid, before=before, after=staff, reason=kind)
        return self._done(key, body, deepcopy(self._case_assignments[ckey]))

    def set_member_status(self, uid, target, body):
        fields(body, ("request_id", "expected_version", "status", "reason"), ("handoff_to",))
        key, prior = self._once_staff(uid, target, "staff-status", body)
        if prior:
            return prior
        status = get_enum(body["status"], MEMBER_STATES, "status")
        reason = _reason(body)
        if target == uid:
            raise Problem(409, "Ask another admin to change your own membership")
        if target not in self._staff_ids() or self.staff_status(target) is None:
            raise Problem(404, "Team member not found")
        if self.staff_role(target) == "LEAD":
            raise Problem(409, "The operations lead changes only through the local recovery process")
        row = self._staff.get(target) or {"version": 0}
        if body["expected_version"] != row.get("version", 0):
            raise Problem(409, "Team member changed; refresh")
        before = self.staff_status(target)
        allowed = {"ACTIVE": ("SUSPENDED", "OFFBOARDED"), "SUSPENDED": ("ACTIVE", "OFFBOARDED"), "OFFBOARDED": ()}
        if status not in allowed[before]:
            raise Problem(409, f"Can't go from {before.lower()} to {status.lower()}")
        moved = []
        if status != "ACTIVE":
            self._guard_coverage(target, leaving=True)
            cases = self.assigned_cases(target)
            if cases:
                to = body.get("handoff_to")
                if not to:
                    raise Problem(409, f"Hand off {len(cases)} open case(s) first: choose who takes them")
                for ckey in cases:
                    kind = ckey.split(":", 1)[0]
                    need = "cases.read" if kind == "support" else "cases.decide"
                    if to == target or to not in self._active_with(need):
                        raise Problem(409, "Hand off to an active team member who can work these cases")
                for ckey in cases:
                    self._case_assignments[ckey].update(staff=body["handoff_to"], assigned_by=uid,
                                                        assigned_at=self.clock().isoformat())
                    self._audit(uid, "case.handoff", ckey.split(":", 1)[1], before=target, after=body["handoff_to"], reason=reason)
                    moved.append(ckey)
            for r in self._staff_requests.values():   # nothing waits on someone who has left
                if r["status"] in OPEN and r["requested_by"] == target and status == "OFFBOARDED":
                    r.update(status="REVOKED", decided_at=self.clock().isoformat(), reviewed_by=uid,
                             review_reason="Requester offboarded", version=r["version"] + 1)
        changes = {"status": status, "reason": reason}
        if status == "OFFBOARDED":
            changes["offboarded_at"] = self.clock().isoformat()
        self._write_member(target, uid, **changes)
        if status != "ACTIVE":
            self._end_staff_sessions(target)
        self._audit(uid, "team.status", target, before=before, after=status, reason=reason)
        return self._done(key, body, {**self.member_view(target), "handed_off": moved})

    def _end_staff_sessions(self, uid):
        sessions = getattr(self, "_sessions", None)
        if sessions:
            for k in [k for k, s in sessions.items() if s["uid"] == uid]:
                del sessions[k]

    def _deleted_account(self, uid):
        check = getattr(self, "_deleted", None)
        return bool(check and check(uid))

    # ---- views ----
    def member_view(self, uid):
        role, row = self.staff_role(uid), self._staff.get(uid, {})
        return {"id": uid, "staff_role": role, "title": STAFF_ROLES.get(role, ("No role",))[0],
                "status": self.staff_status(uid) or "NOT_A_MEMBER", "version": row.get("version", 0),
                "updated_by": row.get("updated_by"), "reason": row.get("reason"), "updated_at": row.get("updated_at"),
                "joined_at": row.get("joined_at"), "invited_by": row.get("invited_by"), "approved_by": row.get("approved_by"),
                "open_cases": len(self.assigned_cases(uid)), "elevated": role in ELEVATED or role == "LEAD"}

    def team_roster(self, query):
        self._expire_requests()
        rows = [self.member_view(i) for i in self._staff_ids()]
        q = (query.get("q") or "").strip().lower()
        if q:
            rows = [r for r in rows if q in r["id"].lower() or q in r["title"].lower()]
        if query.get("status"):
            rows = [r for r in rows if r["status"] == query["status"]]
        if query.get("role"):
            rows = [r for r in rows if r["staff_role"] == query["role"]]
        return page(rows, query)

    def team_requests(self, query):
        self._expire_requests()
        rows = sorted(self._staff_requests.values(), key=lambda r: r["created_at"], reverse=True)
        if query.get("status") == "OPEN":
            rows = [r for r in rows if r["status"] in OPEN]
        elif query.get("status"):
            rows = [r for r in rows if r["status"] == query["status"]]
        if query.get("account"):
            rows = [r for r in rows if r["account"] == query["account"]]
        return page([self._staff_request_view(r) for r in rows], query)

    def audit_page(self, query):
        rows = sorted(self._staff_audit.values(), key=lambda e: e["at"], reverse=True)
        for f in ("actor", "target"):
            if query.get(f):
                rows = [e for e in rows if e.get(f) == query[f]]
        if query.get("action"):
            rows = [e for e in rows if e["action"].startswith(query["action"])]
        return page(deepcopy(rows), query)

    def staff_candidates(self):
        """Staff accounts that could be invited: set up on the server, not on the team, no open invite."""
        open_for = {r["account"] for r in self._staff_requests.values() if r["kind"] == "INVITE" and r["status"] in OPEN}
        pool = list(getattr(self, "_accounts", {}).items()) or [(i, None) for i in getattr(self, "DEMO_UNASSIGNED", ())]
        return [i for i, a in pool if self._role(i) == "reviewer" and not self._deleted_account(i)
                and self.staff_status(i) not in ("ACTIVE", "SUSPENDED") and i not in open_for]
