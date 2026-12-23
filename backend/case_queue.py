# SPDX-License-Identifier: AGPL-3.0-only
"""Support and safety case queue (#135). Synthetic data only.

One work queue over the cases that already exist: safety reports (`_cases`), SOS alerts (`_sos_alerts`) and,
signed in, support cases (`_support_cases`). Those records and their decisions are unchanged; this module keeps
the work around them in `_case_work`, keyed "kind:id": priority, escalation, waiting on the reporter, staff-only
notes and templated messages. The owner is `_case_assignments` (#137). Every staff action has a request id and the
work version, and is written to the audit log; the history shown is that log plus the case's own events.

Rules
- Priority and due-by come from the category; a priority change keeps the created time, so due-by is
  deterministic for a given clock. Overdue cases are flagged and sorted first. Nothing closes on a deadline.
- Queue state, exclusive, in this order: RESOLVED (the case is closed), WAITING (on the reporter), ESCALATED,
  ASSIGNED, UNASSIGNED.
- Who can work a case: safety reports and SOS need cases.decide; support cases need support.decide; a support case
  escalated to safety needs cases.decide (ordinary support can no longer decide it); escalated to finance needs
  finance.decide. A finance reviewer sees only cases escalated to finance.
- Escalating a support case to safety opens a linked safety report through the existing review (and, signed in,
  the existing precautionary guard). Escalation is never undone by support. No sanction is automatic.
- Decisions use the existing endpoints (/safety-cases/{id}/decision, /support-cases/{id}/decision,
  /sos-alerts/{id}/close); the panel lists them with the case's version.
- The reporter sees a case reference, a plain status, the next step, RideGuru's messages and the closure reason.
  Never staff notes, staff names or the other person's details.
"""
import re
from copy import deepcopy
from datetime import timedelta

from .app import Problem, dt, integer


def _market():
    """community_market imports this module; take its helpers when they're needed, not at import time."""
    from . import community_market
    return community_market


def fields(body, required):
    return _market().fields(body, required)


def get_enum(value, choices, label):
    return _market().get_enum(value, choices, label)


def new_id():
    return _market().new_id()


def request_id(value):
    return _market().request_id(value)

PRIORITY_DUE = {"P1": timedelta(hours=1), "P2": timedelta(hours=24), "P3": timedelta(hours=72)}
STATES = ("UNASSIGNED", "ASSIGNED", "WAITING", "ESCALATED", "RESOLVED")
KINDS = ("safety", "sos", "support")
CATEGORIES = ("SOS", "SAFETY", "MISMATCH", "LOST_ITEM", "PAYMENT", "BOOKING", "SERVICE")
HANDOFF_REASONS = ("SHIFT_END", "SPECIALIST_NEEDED", "WORKLOAD", "CONFLICT_OF_INTEREST")
RELEASE_REASONS = ("SHIFT_END", "WORKLOAD", "CONFLICT_OF_INTEREST")
SAFETY_ESCALATIONS = {"IDENTITY_MISMATCH": "IDENTITY_MISMATCH", "UNSAFE_DRIVING": "UNSAFE_DRIVING",
                      "HARASSMENT": "HARASSMENT", "OTHER_SAFETY": "OTHER"}
FINANCE_ESCALATIONS = ("FARE_DISPUTE", "COLLECTION_DISPUTE", "CANCELLATION_FEE", "REFUND_REQUEST")
PRIORITY_REASONS = ("SAFETY_RISK", "TIME_SENSITIVE", "LOWER_IMPACT")
# Staff messages are templates: nothing free-form reaches a rider or driver.
TEMPLATES = {
    "NEED_DETAILS": "Can you tell us a bit more? Reply in the app when you're ready.",
    "CHECKING": "We're looking into this and will update you here.",
    "ITEM_SEARCH": "We're checking with the other person about the item.",
    "WITH_TEAM": "A specialist team is reviewing this now.",
}
REPLIES = {"STILL_NEED_HELP": "I still need help.", "NO_LONGER_NEEDED": "I don't need help with this any more."}
CLOSURE = {
    "SYNTHETIC_CHECK_COMPLETE": "We reviewed your report and finished our checks.",
    "DUPLICATE": "This matched another report, and we handled them together.",
    "ITEM_NOT_LOCATED": "We couldn't find the item.",
    "EXTERNAL_COORDINATION_REQUIRED": "This has to be arranged outside the app. We've sent the next steps.",
    "INFORMATION_PROVIDED": "We sent you the information you needed.",
    "REFERRED_TO_FINANCE": "Our finance team took this over.",
    "REFERRED_TO_DISPATCH": "Our dispatch team took this over.",
    "NO_ACTION_REQUIRED": "No action was needed.",
    "WITHDRAWN": "You withdrew this request.",
    "SOS_CLOSED": "This alert is closed.",
}
NOTE_MAX, NOTES_MAX, MESSAGES_MAX = 280, 20, 30
PAGE_MAX = 100
QUEUE_KEYS = {"state", "kind", "category", "priority", "assignee", "overdue", "q", "limit", "offset"}
REF = re.compile(r"(CS|RB)-([0-9A-F]{8})")
KEY = re.compile(r"(safety|sos|support):[0-9a-f-]{36}")


def case_ref(cid):
    return "CS-" + cid[:8].upper()


def redact(text):
    """Staff notes stay minimal: anything that looks like an email, a phone number or a long number is removed."""
    text = re.sub(r"[\w.+-]+@[\w-]+(\.[\w-]+)+", "[removed]", text)
    return re.sub(r"\+?\d[\d\s().-]{6,}\d", "[removed]", text)


class CaseQueue:

    # ---------- the cases behind the queue ----------
    def _case_sources(self, archived=False):
        """(kind, record) for every case; with archived, those of rides moved to history too."""
        buckets = (("safety", "_cases"), ("sos", "_sos_alerts"), ("support", "_support_cases"))
        for kind, bucket in buckets:
            for c in getattr(self, bucket, {}).values():
                yield kind, c
        if archived:
            for kind, bucket in buckets:
                if hasattr(self, bucket):
                    for _, c in self._archived().entities(bucket):
                        yield kind, c

    def _case(self, kind, cid):
        bucket = {"safety": "_cases", "sos": "_sos_alerts", "support": "_support_cases"}.get(kind)
        c = getattr(self, bucket, {}).get(cid) if bucket else None
        if not c:
            raise Problem(404, "Case not found")
        return c

    @staticmethod
    def _facts(kind, c):
        """category, source category, reporter, reporter role, opened at, closed?, closure code."""
        if kind == "sos":
            return ("SOS", "SOS", c["by"], "passenger" if c["role"] == "RIDER" else "driver", c["raised_at"],
                    c["status"] != "ACTIVE", "SOS_CLOSED" if c["status"] != "ACTIVE" else None)
        if kind == "safety":
            closed = c["status"] == "RESOLVED"
            return ("MISMATCH" if c["category"] == "IDENTITY_MISMATCH" else "SAFETY", c["category"], c["reporter"],
                    c["reporter_role"], c["created_at"], closed, c.get("reason") if closed else None)
        k = c["kind"]
        category = "LOST_ITEM" if k in ("LOST_ITEM", "FOUND_ITEM") else "PAYMENT" if k == "PAYMENT" else \
            "BOOKING" if k == "BOOKING" else "SERVICE"
        closed = c["status"] in ("RESOLVED", "WITHDRAWN")
        return (category, k, c["reporter"], c["reporter_role"], c["created_at"], closed,
                "WITHDRAWN" if c["status"] == "WITHDRAWN" else c.get("resolution") if closed else None)

    @staticmethod
    def _default_priority(kind, source):
        if kind == "sos" or source in ("EMERGENCY", "HARASSMENT", "UNSAFE_DRIVING"):
            return "P1"
        if source in ("IDENTITY_MISMATCH", "OTHER", "PAYMENT", "LOST_ITEM", "FOUND_ITEM"):
            return "P2"
        return "P3"

    def _work(self, kind, cid):
        return self._case_work.get(kind + ":" + cid) or {"version": 0}

    def _row(self, kind, c, now):
        category, source, reporter, role, opened, closed, closure = self._facts(kind, c)
        key = kind + ":" + c["id"]
        w = self._case_work.get(key) or {}
        priority = w.get("priority") or self._default_priority(kind, source)
        due = dt(opened) + PRIORITY_DUE[priority]
        owner = (self._case_assignments.get(key) or {}).get("staff")     # kept after closing: who worked it
        escalation = w.get("escalation")
        state = "RESOLVED" if closed else "WAITING" if w.get("waiting") else "ESCALATED" if escalation else \
            "ASSIGNED" if owner else "UNASSIGNED"
        rid = c.get("ride_id")
        return {"key": key, "kind": kind, "id": c["id"], "case_ref": case_ref(c["id"]), "category": category,
                "source_category": source, "source_status": c["status"], "source_version": c.get("version"),
                "priority": priority, "state": state, "assignee": owner, "escalation": escalation,
                "linked": w.get("linked"), "opened_at": opened, "due_at": due.isoformat(),
                "overdue": not closed and now > due, "age_minutes": int((now - dt(opened)).total_seconds() // 60),
                "closure": closure, "ride_id": rid, "booking_ref": "RB-" + rid[:8].upper() if rid else None,
                "reporter": reporter, "reporter_role": role, "version": w.get("version", 0)}

    # ---------- who may see and work a case ----------
    def _need_for(self, kind, escalation):
        if kind in ("safety", "sos") or escalation == "SAFETY":
            return "cases.decide"
        return "finance.decide" if escalation == "FINANCE" else "support.decide"

    def _can_view(self, uid, row):
        caps = self.staff_caps(uid)
        return "cases.read" in caps or (row["escalation"] == "FINANCE" and "finance.decide" in caps)

    def _can_work(self, uid, row):
        return self._need_for(row["kind"], row["escalation"]) in self.staff_caps(uid)

    def _restricted(self, uid, row):
        """Staff notes and the reporter's id of a safety report are for those who can decide it."""
        if row["kind"] in ("safety", "sos") and "cases.decide" not in self.staff_caps(uid):
            return {**row, "reporter": None}
        return row

    # ---------- the queue ----------
    def case_queue(self, uid, query):
        extra = sorted(set(query) - QUEUE_KEYS)
        if extra:
            raise Problem(400, "Unknown filter: " + ", ".join(extra))
        try:
            limit, offset = int(query.get("limit", 25)), int(query.get("offset", 0))
        except ValueError:
            raise Problem(400, "limit and offset must be whole numbers")
        if not 1 <= limit <= PAGE_MAX or not 0 <= offset <= 5000:
            raise Problem(400, f"limit is 1 to {PAGE_MAX}; offset 0 to 5000")
        for name, allowed in (("state", STATES), ("kind", KINDS), ("category", CATEGORIES), ("priority", tuple(PRIORITY_DUE))):
            if query.get(name) and query[name] not in allowed:
                raise Problem(400, "Invalid " + name)
        if query.get("overdue") not in (None, "", "1"):
            raise Problem(400, "overdue is 1")
        q = (query.get("q") or "").strip().upper()
        ref = REF.fullmatch(q) if q else None
        if q and not ref:
            raise Problem(400, "Search by case reference (CS-…) or booking reference (RB-…)")
        now = self.clock()
        seen, rows = set(), []
        for kind, c in self._case_sources(archived=True):
            if (kind, c["id"]) in seen:
                continue
            seen.add((kind, c["id"]))
            row = self._row(kind, c, now)
            if self._can_view(uid, row):
                rows.append(row)
        def keep(r, skip_state=False):
            if query.get("kind") and r["kind"] != query["kind"]:
                return False
            if query.get("category") and r["category"] != query["category"]:
                return False
            if query.get("priority") and r["priority"] != query["priority"]:
                return False
            who = query.get("assignee")
            if who and r["assignee"] != (uid if who == "me" else None if who == "none" else who):
                return False
            if query.get("overdue") == "1" and not r["overdue"]:
                return False
            if ref and not (r["case_ref"] if ref.group(1) == "CS" else r["booking_ref"] or "") == q:
                return False
            return skip_state or not query.get("state") or r["state"] == query["state"]
        counts = {s: 0 for s in STATES}
        for r in rows:
            if keep(r, skip_state=True):
                counts[r["state"]] += 1
        shown = [r for r in rows if keep(r)]
        # Open work first: overdue, then priority, then due time. Closed cases after, newest first.
        open_rows = sorted((r for r in shown if r["state"] != "RESOLVED"),
                           key=lambda r: (not r["overdue"], r["priority"], dt(r["due_at"]), r["id"]))
        closed = sorted((r for r in shown if r["state"] == "RESOLVED"), key=lambda r: (dt(r["opened_at"]), r["id"]), reverse=True)
        shown = open_rows + closed
        return {"items": [self._restricted(uid, r) for r in shown[offset:offset + limit]], "total": len(shown),
                "counts": counts, "overdue": sum(1 for r in rows if keep(r, skip_state=True) and r["overdue"]),
                "offset": offset, "limit": limit, "as_of": now.isoformat()}

    def _queue_row(self, uid, kind, cid, work=False):
        if kind not in KINDS:
            raise Problem(404, "Case not found")
        row = self._row(kind, self._case(kind, cid), self.clock())
        if not self._can_view(uid, row):
            raise Problem(404, "Case not found")
        if work and not self._can_work(uid, row):
            raise Problem(403, "Your team role can't work this case")
        return row

    def case_detail(self, uid, kind, cid):
        row = self._queue_row(uid, kind, cid)
        w = self._work(kind, cid)
        workable = self._can_work(uid, row)
        subjects = {cid} | ({row["linked"].split(":", 1)[1]} if row["linked"] else set())
        staff_log = [{"at": e["at"], "by": e["actor"], "action": e["action"], "before": e.get("before"),
                      "after": e.get("after"), "reason": e.get("reason")}
                     for e in self._staff_audit.values() if e.get("target") in subjects]
        # Every staff action is in the staff audit log (with its reason); the case's own events add what the
        # rider or driver did. A staff decision is in both logs, so its market event is left out.
        events = [{"at": e["at"], "by": e.get("actor"), "action": e["type"]} for e in self._audit_for(subjects)
                  if not (e.get("actor") and self.staff_role(e["actor"]))]
        out = {**self._restricted(uid, row), "messages": deepcopy(w.get("messages", [])),
               "history": sorted(staff_log + events, key=lambda e: e["at"]), "can_work": workable,
               "allowed_actions": self._case_actions(uid, row) if workable else []}
        if workable or (kind == "support" and "cases.read" in self.staff_caps(uid)):
            out["notes"] = deepcopy(w.get("notes", []))
        return out

    def _case_actions(self, uid, row):
        if row["state"] == "RESOLVED":
            return []
        acts = []
        mine = row["assignee"] == uid
        if not row["assignee"]:
            acts.append({"action": "claim"})
        colleagues = [i for i in self._active_with(self._need_for(row["kind"], row["escalation"])) if i != row["assignee"]]
        acts += [{"action": "handoff", "reasons": list(HANDOFF_REASONS), "to": colleagues}, {"action": "message", "templates": list(TEMPLATES)},
                 {"action": "note"}, {"action": "priority", "reasons": list(PRIORITY_REASONS)}]
        if mine:
            acts.append({"action": "release", "reasons": list(RELEASE_REASONS)})
        if row["kind"] == "support" and not row["escalation"]:
            acts.append({"action": "escalate", "to": ["SAFETY"] + (["FINANCE"] if row["category"] in ("PAYMENT", "BOOKING") else []),
                         "reasons": {"SAFETY": list(SAFETY_ESCALATIONS), "FINANCE": list(FINANCE_ESCALATIONS)}})
        c = self._case(row["kind"], row["id"])
        # The existing decisions, with the case's own version.
        if row["kind"] == "safety":
            if c["status"] == "OPEN":
                acts.append({"action": "decide", "path": f"/safety-cases/{row['id']}/decision", "decision": "ACKNOWLEDGE",
                             "reasons": ["REVIEW_IN_PROGRESS", "REFERRED_TO_SUPPORT"], "expected_version": c["version"]})
            elif c["status"] == "ACKNOWLEDGED":
                acts.append({"action": "decide", "path": f"/safety-cases/{row['id']}/decision", "decision": "RESOLVE",
                             "reasons": ["SYNTHETIC_CHECK_COMPLETE", "DUPLICATE"], "expected_version": c["version"]})
        elif row["kind"] == "sos":
            acts.append({"action": "decide", "path": f"/sos-alerts/{row['id']}/close", "decision": "CLOSE", "reasons": []})
        elif c["status"] in ("OPEN", "REOPENED"):
            acts.append({"action": "decide", "path": f"/support-cases/{row['id']}/decision", "decision": "ACKNOWLEDGE",
                         "reasons": ["REVIEW_IN_PROGRESS"], "expected_version": c["version"]})
        elif c["status"] == "ACKNOWLEDGED":
            item = c["kind"] in ("LOST_ITEM", "FOUND_ITEM")
            acts.append({"action": "decide", "path": f"/support-cases/{row['id']}/decision", "decision": "RESOLVE",
                         "reasons": ["ITEM_NOT_LOCATED", "EXTERNAL_COORDINATION_REQUIRED", "INFORMATION_PROVIDED"] if item else
                         ["INFORMATION_PROVIDED", "REFERRED_TO_FINANCE", "REFERRED_TO_DISPATCH", "NO_ACTION_REQUIRED"],
                         "expected_version": c["version"]})
        return acts

    def case_decision_guard(self, uid, kind, cid):
        """Called before an existing decision endpoint runs for a staff member (staff_console)."""
        try:
            row = self._row(kind, self._case(kind, cid), self.clock())
        except Problem:
            return False
        if not self._can_work(uid, row):
            raise Problem(403, "This case is with the " + ("safety" if row["escalation"] == "SAFETY" else "finance") +
                          " team; your team role can't decide it" if row["escalation"] else "Your team role can't decide this case")
        return True

    # ---------- staff actions ----------
    def case_action(self, uid, kind, cid, action, body):
        required = {"claim": (), "release": ("reason",), "handoff": ("staff", "reason"), "escalate": ("to", "reason"),
                    "message": ("template", "wait"), "note": ("text",), "priority": ("priority", "reason")}
        if action not in required:
            raise Problem(404, "Unknown case action")
        fields(body, ("request_id", "expected_version", *required[action]))
        key, prior = self._once_staff(uid, kind + ":" + cid, "case-" + action, body)
        if prior:
            return prior
        row = self._queue_row(uid, kind, cid, work=True)
        if row["state"] == "RESOLVED":
            raise Problem(409, "This case is closed")
        if integer(body["expected_version"], 0, 1000000, "expected_version") != row["version"]:
            raise Problem(409, "Case changed; refresh")
        ckey = kind + ":" + cid
        w = self._case_work.setdefault(ckey, {"version": 0})
        now = self.clock().isoformat()
        before = after = reason = None
        if action == "claim":
            if row["assignee"]:
                raise Problem(409, ("You already have this case" if row["assignee"] == uid else "Already claimed by " + row["assignee"]))
            self._case_assignments[ckey] = {"kind": kind, "case_id": cid, "staff": uid, "assigned_by": uid, "assigned_at": now}
            after = uid
        elif action == "release":
            if row["assignee"] != uid:
                raise Problem(409, "Only the person working this case can release it")
            reason = get_enum(body["reason"], RELEASE_REASONS, "reason")
            self._case_assignments.pop(ckey, None)
            before = uid
        elif action == "handoff":
            reason = get_enum(body["reason"], HANDOFF_REASONS, "reason")
            to = body["staff"]
            if not isinstance(to, str) or to == row["assignee"]:
                raise Problem(409, "Hand off to someone else")
            need = self._need_for(kind, row["escalation"])
            if to not in self._active_with(need):
                raise Problem(409, "Hand off to an active team member who can work this case")
            before, after = row["assignee"], to
            self._case_assignments[ckey] = {"kind": kind, "case_id": cid, "staff": to, "assigned_by": uid, "assigned_at": now}
        elif action == "escalate":
            to = get_enum(body["to"], ("SAFETY", "FINANCE"), "escalation")
            if kind != "support" or row["escalation"]:
                raise Problem(409, "Only an unescalated support case can be escalated")
            if to == "FINANCE":
                reason = get_enum(body["reason"], FINANCE_ESCALATIONS, "reason")
                if row["category"] not in ("PAYMENT", "BOOKING"):
                    raise Problem(409, "Only payment and booking cases go to finance")
                w["priority"] = min(w.get("priority") or row["priority"], "P2")
            else:
                reason = get_enum(body["reason"], tuple(SAFETY_ESCALATIONS), "reason")
                w["linked"] = "safety:" + self._open_linked_safety(uid, self._case(kind, cid), SAFETY_ESCALATIONS[reason])
                w["priority"] = "P1" if reason in ("UNSAFE_DRIVING", "HARASSMENT") else min(w.get("priority") or row["priority"], "P2")
            w.update(escalation=to, escalated_at=now)
            self._case_assignments.pop(ckey, None)      # the specialist team claims it
            self._post(w, "STAFF", "WITH_TEAM", now)
            before, after = None, to
        elif action == "message":
            template = get_enum(body["template"], tuple(TEMPLATES), "message")
            if type(body["wait"]) is not bool:
                raise Problem(400, "wait must be true or false")
            self._post(w, "STAFF", template, now)
            w["waiting"] = body["wait"]
            after, reason = template, "WAITING" if body["wait"] else None
        elif action == "note":
            text = body["text"]
            if not isinstance(text, str) or not 3 <= len(text.strip()) <= NOTE_MAX:
                raise Problem(400, f"A note is 3 to {NOTE_MAX} characters")
            notes = w.setdefault("notes", [])
            notes.append({"id": new_id(), "by": uid, "at": now, "text": redact(text.strip())})
            del notes[:-NOTES_MAX]
        elif action == "priority":
            priority = get_enum(body["priority"], tuple(PRIORITY_DUE), "priority")
            reason = get_enum(body["reason"], PRIORITY_REASONS, "reason")
            if priority == row["priority"]:
                raise Problem(409, "That is already the priority")
            before, after = row["priority"], priority
            w["priority"] = priority
        w["version"] = w.get("version", 0) + 1
        self._audit(uid, "case." + action, cid, before=before, after=after, reason=reason)
        return self._done(key, body, self._row(kind, self._case(kind, cid), self.clock()))

    @staticmethod
    def _post(w, by, code, at):
        msgs = w.setdefault("messages", [])
        msgs.append({"id": new_id(), "from": by, "code": code, "text": TEMPLATES.get(code) or REPLIES[code], "at": at})
        del msgs[:-MESSAGES_MAX]

    def _open_linked_safety(self, uid, support, category):
        """A support case raised to safety becomes a safety report in the existing review."""
        cid = new_id()
        case = {"id": cid, "ride_id": support["ride_id"], "reporter": support["reporter"], "reporter_role": support["reporter_role"],
                "category": category, "status": "OPEN", "created_at": self.clock().isoformat(), "version": 1, "synthetic": True,
                "opened_by_staff": True, "linked_support": support["id"]}
        r = self._requests.get(support["ride_id"])
        if hasattr(self, "_safety_block") and r is not None:      # signed in: the same subject link as a reporter's report
            case["assignment_driver"] = r.get("driver")
        self._cases[cid] = case
        self._case_work["safety:" + cid] = {"version": 0, "linked": "support:" + support["id"]}
        self._event("SAFETY_CASE_REPORTED", cid, uid)
        return cid

    # ---------- the reporter's side ----------
    def my_cases(self, uid):
        now = self.clock()
        rows = []
        for kind, c in self._case_sources(archived=False):
            if kind == "safety" and c.get("opened_by_staff"):
                continue                       # shown through the support case it came from
            row = self._row(kind, c, now)
            if row["reporter"] == uid:
                rows.append(self._reporter_view(row))
        return sorted(rows, key=lambda r: (r["status"] == "CLOSED", -dt(r["opened_at"]).timestamp()))

    def _reporter_view(self, row):
        w = self._case_work.get(row["key"]) or {}
        if row["state"] == "RESOLVED":
            status, step = "CLOSED", None
        elif row["state"] == "WAITING":
            status, step = "WAITING_ON_YOU", "Reply below so we can keep going."
        elif row["escalation"] == "SAFETY" or row["kind"] in ("safety", "sos") and row["source_status"] == "ACKNOWLEDGED":
            status, step = "WITH_SAFETY_TEAM", "Our safety team is reviewing this. You don't need to do anything."
        elif row["escalation"] == "FINANCE":
            status, step = "WITH_FINANCE_TEAM", "Our finance team is reviewing this. You don't need to do anything."
        elif row["assignee"] or row["source_status"] == "ACKNOWLEDGED":
            status, step = "IN_REVIEW", "Someone is working on this. We'll update you here."
        else:
            status, step = "RECEIVED", "We have your request. Someone will pick it up soon."
        return {"kind": row["kind"], "id": row["id"], "case_ref": row["case_ref"], "category": row["source_category"],
                "ride_id": row["ride_id"], "booking_ref": row["booking_ref"], "opened_at": row["opened_at"], "status": status,
                "next_step": step, "closure": CLOSURE.get(row["closure"]) if row["closure"] else None,
                "messages": [{"from": "RIDEGURU" if m["from"] == "STAFF" else "YOU", "text": m["text"], "at": m["at"]}
                             for m in w.get("messages", [])],
                "can_reply": row["state"] != "RESOLVED", "reply_options": list(REPLIES) if row["state"] != "RESOLVED" else [],
                "version": row["source_version"], "case_actions": self._reporter_actions(row)}

    def _reporter_actions(self, row):
        """Withdraw an open help request; reopen once after it is resolved, or once after withdrawing (#18/#21).
        Safety reports and SOS alerts are closed by staff only."""
        if row["kind"] != "support":
            return []
        c = self._case("support", row["id"])
        if c["status"] in ("OPEN", "ACKNOWLEDGED", "REOPENED"):
            return ["WITHDRAW"]
        if (c["status"] == "RESOLVED" and not c.get("appeal_used")) or (c["status"] == "WITHDRAWN" and not c.get("restored_after_withdrawal")):
            return ["REOPEN"]
        return []

    def reply_case(self, uid, cid, body):
        fields(body, ("request_id", "kind", "reply"))
        kind = body["kind"]
        key = (uid, str(kind) + ":" + cid, "case-reply", request_id(body["request_id"]))
        prior = self._action_keys.get(key)
        if prior:
            if prior[0] != body:
                raise Problem(409, "Request ID reused with different details")
            return deepcopy(prior[1])
        if kind not in KINDS:
            raise Problem(404, "Case not found")
        row = self._row(kind, self._case(kind, cid), self.clock())
        if row["reporter"] != uid:
            raise Problem(404, "Case not found")
        reply = get_enum(body["reply"], tuple(REPLIES), "reply")
        if row["state"] == "RESOLVED":
            raise Problem(409, "This case is closed")
        self._admit_action(uid, "case-reply")
        w = self._case_work.setdefault(row["key"], {"version": 0})
        self._post(w, "REPORTER", reply, self.clock().isoformat())
        w.update(waiting=False, version=w.get("version", 0) + 1)
        self._event("CASE_REPLY_" + reply, cid, uid)
        result = self._reporter_view(self._row(kind, self._case(kind, cid), self.clock()))
        self._action_keys[key] = (deepcopy(body), deepcopy(result))
        return result

    def case_notices(self):
        """(reporter, subject, revision, details) for the signed-in inbox: RideGuru messages and closures."""
        now = self.clock()
        for kind, c in self._case_sources(archived=False):
            row = self._row(kind, c, now)
            if kind == "safety" and c.get("opened_by_staff"):
                continue
            staff_msgs = sum(1 for m in (self._case_work.get(row["key"]) or {}).get("messages", []) if m["from"] == "STAFF")
            if staff_msgs or row["state"] == "RESOLVED":
                yield row["reporter"], row["key"], (staff_msgs, row["state"] == "RESOLVED"), {"case_ref": row["case_ref"]}
