# SPDX-License-Identifier: AGPL-3.0-only
"""#191: support and safety cases (#135) and compliance holds (#134) in PostgreSQL.

Cases: a rider or driver opens one, optionally about their own ride. Staff claim, release,
hand off, escalate (to safety or finance), message with templates, add notes, change the
priority and resolve. The reporter replies, withdraws or reopens. The categories, deadlines,
templates, closures and redaction are #135's (`case_queue`), so SQLite and PostgreSQL agree.
The queue state is computed by the database from the facts, in #135's order.

Who can work a case (#135): safety, SOS and identity mismatch need cases.decide; other support
needs support.decide; escalated to safety needs cases.decide; escalated to finance needs
finance.decide, and a finance reviewer sees only those. The reporter never sees staff notes,
staff names or the owner.

Compliance holds: staff with drivers.verify (or cases.decide, for a SAFETY_REVIEW) put a driver,
or one vehicle, on hold. Triggers in the migration then refuse new invitations, offers, holds
and assignments for them, so a hold wins even against a concurrent assignment. Holds are never
edited; lifting adds a row. Nothing is automatic: no case places a hold by itself.

Every command takes an idempotency key and, for an existing case, the expected version; every
change is an append-only event (cases) or staff audit row (holds). Synthetic test schemas only.
"""
import json
from uuid import uuid4

from .case_queue import (CATEGORIES, CLOSURE, FINANCE_ESCALATIONS, HANDOFF_REASONS, PRIORITY_DUE,
                         PRIORITY_REASONS, RELEASE_REASONS, REPLIES, SAFETY_ESCALATIONS, TEMPLATES, redact)
from .postgres_pilot_accounts import _digest, _principal
from .postgres_reservations import ReservationError, bounded, fingerprint, identifier
from .postgres_staff_access import PostgresStaffAccess, capabilities

DEFAULT_PRIORITY = {"SOS": "P1", "SAFETY": "P1", "MISMATCH": "P2", "LOST_ITEM": "P2", "PAYMENT": "P2",
                    "BOOKING": "P3", "SERVICE": "P3"}
NEEDS_RIDE = ("MISMATCH", "LOST_ITEM")
SAFETY_TRACK = ("SOS", "SAFETY", "MISMATCH")
HOLD_REASONS = ("DOCUMENT_EXPIRED", "INSURANCE_LAPSE", "VEHICLE_INSPECTION", "IDENTITY_CHECK", "SAFETY_REVIEW")
DETAILS_MAX, NOTE_MAX, PAGE_MAX, OFFSET_MAX = 500, 280, 100, 5000
QUEUE_FILTERS = {"state", "category", "priority", "owner", "overdue"}
STATES = ("UNASSIGNED", "ASSIGNED", "WAITING", "ESCALATED", "RESOLVED")
PLAIN = {"UNASSIGNED": "Received", "ASSIGNED": "Being worked on", "ESCALATED": "Being worked on",
         "WAITING": "Waiting for your reply", "RESOLVED": "Closed"}
CASE_COLUMNS = ("id, reporter_id, reporter_role, ride_id, category, priority, due_at, owner_id, escalated_to, "
                "waiting_on_reporter, closure, closed_at, state, version, created_at, updated_at")


def case_ref(case_id):
    return "CS-" + str(case_id).replace("-", "")[:8].upper()


def _iso(v):
    return v.isoformat() if v is not None else None


def _text(value, limit, required=False):
    if value is None and not required:
        return None
    if not isinstance(value, str) or not (3 if required else 1) <= len(value.strip()) <= limit:
        raise ReservationError("INVALID_TEXT")
    return redact(value.strip())


def _choice(value, allowed, code="INVALID_CHOICE"):
    if value not in allowed:
        raise ReservationError(code)
    return value


def needed(category, escalated_to):
    if escalated_to == "FINANCE":
        return "finance.decide"
    if escalated_to == "SAFETY" or category in SAFETY_TRACK:
        return "cases.decide"
    return "support.decide"


class PostgresSupportCompliance:
    def __init__(self, connect, schema):
        self._staff = PostgresStaffAccess(connect, schema)
        self._db = self._staff._db

    def migrate(self):
        self._db.migrate()

    # ---------- plumbing ----------
    @staticmethod
    def _reporter(cur, token):
        principal, role, _ = _principal(cur, _digest(token))
        if role not in ("passenger", "driver"):
            raise ReservationError("FORBIDDEN")
        cur.execute("SELECT rider_id, driver_id FROM pilot_principal WHERE id=%s", (principal,))
        rider, driver = cur.fetchone()
        return principal, role, str(rider or driver)

    def _run(self, token, command, key, payload, action, side):
        key = identifier(key)
        digest = fingerprint([command, payload])
        try:
            with self._db.transaction() as cur:
                if side == "staff":
                    actor, _, caps, _ = self._staff._caller(cur, token)
                    who = (actor, caps)
                else:
                    who = self._reporter(cur, token)
                    actor = who[0]
                cur.execute("""INSERT INTO staff_command_receipt (actor_id, command, idempotency_key, payload_sha256)
                               VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING actor_id""",
                            (actor, command, key, digest))
                if cur.fetchone() is None:
                    cur.execute("""SELECT payload_sha256, response FROM staff_command_receipt
                                   WHERE actor_id=%s AND command=%s AND idempotency_key=%s""", (actor, command, key))
                    prior, response = cur.fetchone()
                    if prior != digest:
                        raise ReservationError("IDEMPOTENCY_MISMATCH")
                    return response
                result = action(cur, who)
                cur.execute("""UPDATE staff_command_receipt SET response=%s::jsonb
                               WHERE actor_id=%s AND command=%s AND idempotency_key=%s""",
                            (json.dumps(result), actor, command, key))
                return result
        except ReservationError:
            raise
        except Exception as exc:
            code = getattr(exc, "sqlstate", None)
            if code == "23505":
                raise ReservationError("CONFLICT") from None
            if code in ("40001", "40P01", "55P03", "57014"):
                raise ReservationError("RETRY_SAME_KEY") from None
            raise

    @staticmethod
    def _case(cur, case_id, version=None):
        cur.execute(f"SELECT {CASE_COLUMNS} FROM support_case WHERE id=%s FOR UPDATE", (identifier(case_id),))
        row = cur.fetchone()
        if row is None:
            raise ReservationError("NOT_FOUND")
        c = dict(zip([k.strip() for k in CASE_COLUMNS.split(",")], row))
        if version is not None and c["version"] != bounded(version, 1, 2**63 - 1):
            raise ReservationError("STALE_VERSION")
        return c

    @staticmethod
    def _event(cur, case_id, actor, kind, visibility, body=None, data=None):
        cur.execute("""UPDATE support_case SET version=version+1, updated_at=clock_timestamp() WHERE id=%s
                       RETURNING version""", (case_id,))
        version = cur.fetchone()[0]
        cur.execute("""INSERT INTO case_event (id, case_id, actor_id, kind, visibility, body, data, case_version)
                       VALUES (%s,%s,%s,%s,%s,%s,%s::jsonb,%s)""",
                    (str(uuid4()), case_id, actor, kind, visibility, body, json.dumps(data or {}), version))
        return version

    @staticmethod
    def _set_owner(cur, case_id, owner):
        cur.execute("UPDATE case_owner_history SET ended_at=clock_timestamp() WHERE case_id=%s AND ended_at IS NULL",
                    (case_id,))
        if owner:
            cur.execute("INSERT INTO case_owner_history (case_id, owner_id) VALUES (%s,%s)", (case_id, owner))
        cur.execute("UPDATE support_case SET owner_id=%s WHERE id=%s", (owner, case_id))

    @staticmethod
    def _staff_caps(cur, principal):
        cur.execute("""SELECT m.status, g.role, g.expires_at IS NOT NULL AND g.expires_at <= clock_timestamp()
                       FROM staff_member m LEFT JOIN staff_role_grant g
                         ON g.principal_id = m.principal_id AND g.ended_at IS NULL
                       WHERE m.principal_id = %s""", (principal,))
        row = cur.fetchone()
        return capabilities(row[1]) if row and row[0] == "ACTIVE" and row[1] and not row[2] else frozenset()

    # ---------- reporter side ----------
    def open_case(self, token, key, category, ride_id=None, details=None):
        _choice(category, CATEGORIES, "INVALID_CATEGORY")
        ride_id = identifier(ride_id) if ride_id is not None else None
        details = _text(details, DETAILS_MAX)
        if category in NEEDS_RIDE and ride_id is None:
            raise ReservationError("RIDE_REQUIRED")

        def action(cur, who):
            actor, role, linked = who
            if ride_id:
                if role == "passenger":
                    cur.execute("SELECT 1 FROM ride WHERE id=%s AND rider_id=%s", (ride_id, linked))
                else:
                    cur.execute("SELECT 1 FROM reservation WHERE ride_id=%s AND driver_id=%s LIMIT 1", (ride_id, linked))
                if cur.fetchone() is None:
                    raise ReservationError("NOT_FOUND")
            cid, priority = str(uuid4()), DEFAULT_PRIORITY[category]
            cur.execute("""INSERT INTO support_case (id, reporter_id, reporter_role, ride_id, category, priority, due_at)
                           VALUES (%s,%s,%s,%s,%s,%s,clock_timestamp() + %s)""",
                        (cid, actor, role, ride_id, category, priority, PRIORITY_DUE[priority]))
            version = self._event(cur, cid, actor, "OPENED", "REPORTER", details, {"category": category})
            return {"case_id": cid, "case_ref": case_ref(cid), "version": version, "status": PLAIN["UNASSIGNED"]}
        return self._run(token, "case_open", key, [category, ride_id, details], action, "reporter")

    def _mine(self, cur, actor, case_id, version):
        c = self._case(cur, case_id, version)
        if str(c["reporter_id"]) != actor:
            raise ReservationError("NOT_FOUND")
        return c

    def reply(self, token, key, case_id, expected_version, reply):
        _choice(reply, REPLIES, "INVALID_REPLY")

        def action(cur, who):
            c = self._mine(cur, who[0], case_id, expected_version)
            if c["state"] != "WAITING":
                raise ReservationError("NOT_WAITING")
            cur.execute("UPDATE support_case SET waiting_on_reporter=false WHERE id=%s", (c["id"],))
            return {"version": self._event(cur, c["id"], who[0], "REPLY", "REPORTER", REPLIES[reply], {"reply": reply})}
        return self._run(token, "case_reply", key, [identifier(case_id), expected_version, reply], action, "reporter")

    @staticmethod
    def _reopened(cur, case_id, after):
        cur.execute("""SELECT 1 FROM case_event WHERE case_id=%s AND kind='REOPENED' AND data->>'after'=%s""",
                    (case_id, after))
        return cur.fetchone() is not None

    def _reporter_actions(self, cur, c):
        """#135: only support cases are withdrawn or reopened by the reporter (staff close safety and SOS);
        one reopen after a resolution and one after a withdrawal."""
        if c["category"] in SAFETY_TRACK:
            return ["REPLY"] if c["state"] == "WAITING" else []
        if not c["closure"]:
            return (["REPLY"] if c["state"] == "WAITING" else []) + ["WITHDRAW"]
        after = "WITHDRAWN" if c["closure"] == "WITHDRAWN" else "RESOLVED"
        return [] if self._reopened(cur, c["id"], after) else ["REOPEN"]

    def withdraw(self, token, key, case_id, expected_version):
        def action(cur, who):
            c = self._mine(cur, who[0], case_id, expected_version)
            if "WITHDRAW" not in self._reporter_actions(cur, c):
                raise ReservationError("NOT_ALLOWED")
            if c["closure"]:
                raise ReservationError("NOT_OPEN")
            cur.execute("""UPDATE support_case SET closure='WITHDRAWN', closed_at=clock_timestamp(),
                           waiting_on_reporter=false WHERE id=%s""", (c["id"],))
            return {"version": self._event(cur, c["id"], who[0], "WITHDRAWN", "REPORTER", CLOSURE["WITHDRAWN"])}
        return self._run(token, "case_withdraw", key, [identifier(case_id), expected_version], action, "reporter")

    def reopen(self, token, key, case_id, expected_version):
        def action(cur, who):
            c = self._mine(cur, who[0], case_id, expected_version)
            if "REOPEN" not in self._reporter_actions(cur, c):
                raise ReservationError("NOT_ALLOWED")
            after = "WITHDRAWN" if c["closure"] == "WITHDRAWN" else "RESOLVED"
            cur.execute("UPDATE support_case SET closure=NULL, closed_at=NULL WHERE id=%s", (c["id"],))
            return {"version": self._event(cur, c["id"], who[0], "REOPENED", "REPORTER", data={"after": after})}
        return self._run(token, "case_reopen", key, [identifier(case_id), expected_version], action, "reporter")

    def my_cases(self, token, limit=20):
        limit = bounded(limit, 1, PAGE_MAX)
        with self._db.transaction() as cur:
            actor, _, _ = self._reporter(cur, token)
            cur.execute(f"""SELECT {CASE_COLUMNS} FROM support_case WHERE reporter_id=%s
                            ORDER BY created_at DESC, id DESC LIMIT %s""", (actor, limit))
            cases = [dict(zip([k.strip() for k in CASE_COLUMNS.split(",")], r)) for r in cur.fetchall()]
            out = []
            for c in cases:
                cur.execute("""SELECT kind, body, occurred_at FROM case_event WHERE case_id=%s AND visibility='REPORTER'
                               ORDER BY occurred_at, id""", (c["id"],))
                messages = [{"kind": k, "text": b, "at": _iso(t)} for k, b, t in cur.fetchall()]
                actions = self._reporter_actions(cur, c)
                out.append({"case_id": str(c["id"]), "case_ref": case_ref(c["id"]), "category": c["category"],
                            "status": PLAIN[c["state"]], "version": c["version"], "created_at": _iso(c["created_at"]),
                            "closure": CLOSURE.get(c["closure"]) if c["closure"] else None,
                            "ride_ref": ("RB-" + str(c["ride_id"]).replace("-", "")[:8].upper()) if c["ride_id"] else None,
                            "messages": messages, "actions": actions})
            return out

    # ---------- staff side ----------
    @staticmethod
    def _may_see(caps, c):
        return "cases.read" in caps or ("finance.decide" in caps and c["escalated_to"] == "FINANCE")

    def queue(self, token, filters=None, limit=25, offset=0):
        f = filters or {}
        if not isinstance(f, dict) or set(f) - QUEUE_FILTERS:
            raise ReservationError("INVALID_FILTER")
        limit, offset = bounded(limit, 1, PAGE_MAX), bounded(offset, 0, OFFSET_MAX)
        with self._db.transaction() as cur:
            actor, _, caps, _ = self._staff._caller(cur, token)
            if not caps & {"cases.read", "finance.decide"}:
                raise ReservationError("FORBIDDEN")
            where, params = [], []
            if "cases.read" not in caps:
                where.append("escalated_to = 'FINANCE'")
            if f.get("state"):
                where.append("state = %s"); params.append(_choice(f["state"], STATES, "INVALID_FILTER"))
            if f.get("category"):
                where.append("category = %s"); params.append(_choice(f["category"], CATEGORIES, "INVALID_FILTER"))
            if f.get("priority"):
                where.append("priority = %s"); params.append(_choice(f["priority"], PRIORITY_DUE, "INVALID_FILTER"))
            if f.get("owner"):
                where.append("owner_id = %s"); params.append(actor if f["owner"] == "me" else identifier(f["owner"]))
            if f.get("overdue") is not None:
                if type(f["overdue"]) is not bool:
                    raise ReservationError("INVALID_FILTER")
                where.append("(closure IS NULL AND due_at < clock_timestamp()) = %s"); params.append(f["overdue"])
            clause = (" WHERE " + " AND ".join(where)) if where else ""
            cur.execute(f"SELECT count(*) FROM support_case{clause}", params)
            total = cur.fetchone()[0]
            cur.execute(f"""SELECT {CASE_COLUMNS}, closure IS NULL AND due_at < clock_timestamp() FROM support_case{clause}
                            ORDER BY (closure IS NULL AND due_at < clock_timestamp()) DESC, closure IS NOT NULL,
                                     due_at, id LIMIT %s OFFSET %s""", (*params, limit, offset))
            names = [k.strip() for k in CASE_COLUMNS.split(",")] + ["overdue"]
            items = []
            for r in cur.fetchall():
                c = dict(zip(names, r))
                items.append({"case_id": str(c["id"]), "case_ref": case_ref(c["id"]), "category": c["category"],
                              "priority": c["priority"], "state": c["state"], "overdue": c["overdue"],
                              "due_at": _iso(c["due_at"]), "owner_id": str(c["owner_id"]) if c["owner_id"] else None,
                              "escalated_to": c["escalated_to"], "version": c["version"],
                              "may_work": needed(c["category"], c["escalated_to"]) in caps})
            return {"total": total, "items": items, "offset": offset}

    def detail(self, token, case_id):
        with self._db.transaction() as cur:
            _, _, caps, _ = self._staff._caller(cur, token)
            cur.execute(f"SELECT {CASE_COLUMNS} FROM support_case WHERE id=%s", (identifier(case_id),))
            row = cur.fetchone()
            if row is None:
                raise ReservationError("NOT_FOUND")
            c = dict(zip([k.strip() for k in CASE_COLUMNS.split(",")], row))
            if not self._may_see(caps, c):
                raise ReservationError("NOT_FOUND")
            cur.execute("""SELECT kind, visibility, body, data, actor_id, case_version, occurred_at FROM case_event
                           WHERE case_id=%s ORDER BY occurred_at, id""", (c["id"],))
            events = [{"kind": k, "visibility": v, "text": b, "data": d, "actor_id": str(a), "case_version": n,
                       "at": _iso(t)} for k, v, b, d, a, n, t in cur.fetchall()]
            cur.execute("""SELECT id, reason_code, vehicle_id, placed_at FROM active_compliance_hold WHERE case_id=%s""",
                        (c["id"],))
            holds = [{"hold_id": str(h[0]), "reason_code": h[1], "vehicle_id": str(h[2]) if h[2] else None,
                      "placed_at": _iso(h[3])} for h in cur.fetchall()]
            return {"case_id": str(c["id"]), "case_ref": case_ref(c["id"]), "category": c["category"],
                    "priority": c["priority"], "state": c["state"], "due_at": _iso(c["due_at"]),
                    "reporter_role": c["reporter_role"], "ride_id": str(c["ride_id"]) if c["ride_id"] else None,
                    "owner_id": str(c["owner_id"]) if c["owner_id"] else None, "escalated_to": c["escalated_to"],
                    "closure": c["closure"], "version": c["version"], "events": events, "holds": holds,
                    "may_work": needed(c["category"], c["escalated_to"]) in caps}

    def act(self, token, key, case_id, expected_version, action, **args):
        allowed = {"claim": set(), "release": {"reason"}, "handoff": {"to", "reason"}, "escalate": {"to", "reason"},
                   "message": {"template"}, "note": {"text"}, "priority": {"priority", "reason"},
                   "resolve": {"closure"}}
        if action not in allowed or set(args) != allowed[action]:
            raise ReservationError("INVALID_ACTION")
        payload = [identifier(case_id), expected_version, action, sorted(args.items())]

        def run(cur, who):
            actor, caps = who
            c = self._case(cur, case_id, expected_version)
            if not self._may_see(caps, c):
                raise ReservationError("NOT_FOUND")
            if needed(c["category"], c["escalated_to"]) not in caps:
                raise ReservationError("FORBIDDEN")
            if c["closure"]:
                raise ReservationError("NOT_OPEN")
            owner = str(c["owner_id"]) if c["owner_id"] else None
            cid = c["id"]
            if action == "claim":
                if owner:
                    raise ReservationError("ALREADY_OWNED")
                self._set_owner(cur, cid, actor)
                return {"version": self._event(cur, cid, actor, "CLAIMED", "STAFF")}
            if action == "note":
                text = _text(args["text"], NOTE_MAX, required=True)
                return {"version": self._event(cur, cid, actor, "NOTE", "STAFF", text)}
            if owner != actor:
                raise ReservationError("NOT_OWNER")
            if action == "release":
                _choice(args["reason"], RELEASE_REASONS, "INVALID_REASON")
                self._set_owner(cur, cid, None)
                return {"version": self._event(cur, cid, actor, "RELEASED", "STAFF", data={"reason": args["reason"]})}
            if action == "handoff":
                _choice(args["reason"], HANDOFF_REASONS, "INVALID_REASON")
                to = identifier(args["to"])
                if to == actor:
                    raise ReservationError("NOT_YOURSELF")
                if needed(c["category"], c["escalated_to"]) not in self._staff_caps(cur, to):
                    raise ReservationError("CANNOT_TAKE_CASE")
                self._set_owner(cur, cid, to)
                return {"version": self._event(cur, cid, actor, "HANDOFF", "STAFF",
                                               data={"to": to, "reason": args["reason"]})}
            if action == "escalate":
                if c["escalated_to"]:
                    raise ReservationError("ALREADY_ESCALATED")
                if c["category"] in SAFETY_TRACK:
                    raise ReservationError("NOT_ALLOWED")
                to, reason = args["to"], args["reason"]
                if to == "SAFETY":
                    _choice(reason, SAFETY_ESCALATIONS, "INVALID_REASON")
                    priority = "P1" if reason in ("UNSAFE_DRIVING", "HARASSMENT") else min(c["priority"], "P2")
                elif to == "FINANCE":
                    _choice(reason, FINANCE_ESCALATIONS, "INVALID_REASON")
                    priority = c["priority"]
                else:
                    raise ReservationError("INVALID_CHOICE")
                cur.execute("""UPDATE support_case SET escalated_to=%s, priority=%s, due_at=created_at + %s WHERE id=%s""",
                            (to, priority, PRIORITY_DUE[priority], cid))
                self._set_owner(cur, cid, None)        # the specialist team picks it up
                self._event(cur, cid, actor, "ESCALATED", "STAFF", data={"to": to, "reason": reason})
                return {"version": self._event(cur, cid, actor, "WITH_TEAM", "REPORTER", TEMPLATES["WITH_TEAM"])}
            if action == "message":
                _choice(args["template"], TEMPLATES, "INVALID_TEMPLATE")
                cur.execute("UPDATE support_case SET waiting_on_reporter=%s WHERE id=%s",
                            (args["template"] == "NEED_DETAILS", cid))
                return {"version": self._event(cur, cid, actor, "MESSAGE", "REPORTER", TEMPLATES[args["template"]],
                                               {"template": args["template"]})}
            if action == "priority":
                _choice(args["priority"], PRIORITY_DUE, "INVALID_CHOICE")
                _choice(args["reason"], PRIORITY_REASONS, "INVALID_REASON")
                cur.execute("UPDATE support_case SET priority=%s, due_at=created_at + %s WHERE id=%s",
                            (args["priority"], PRIORITY_DUE[args["priority"]], cid))
                return {"version": self._event(cur, cid, actor, "PRIORITY", "STAFF",
                                               data={"priority": args["priority"], "reason": args["reason"]})}
            closure = _choice(args["closure"], set(CLOSURE) - {"WITHDRAWN"}, "INVALID_CLOSURE")
            if (closure == "SOS_CLOSED") != (c["category"] == "SOS"):
                raise ReservationError("INVALID_CLOSURE")
            cur.execute("""UPDATE support_case SET closure=%s, closed_at=clock_timestamp(), waiting_on_reporter=false
                           WHERE id=%s""", (closure, cid))
            return {"version": self._event(cur, cid, actor, "RESOLVED", "REPORTER", CLOSURE[closure],
                                           {"closure": closure})}
        return self._run(token, "case_" + action, key, payload, run, "staff")

    # ---------- compliance holds ----------
    @staticmethod
    def _may_hold(caps, reason):
        return "drivers.verify" in caps or (reason == "SAFETY_REVIEW" and "cases.decide" in caps)

    def place_hold(self, token, key, driver, reason_code, note=None, vehicle=None, case_id=None):
        _choice(reason_code, HOLD_REASONS, "INVALID_REASON")
        driver = identifier(driver)
        vehicle = identifier(vehicle) if vehicle is not None else None
        case_id = identifier(case_id) if case_id is not None else None
        note = _text(note, NOTE_MAX)

        def action(cur, who):
            actor, caps = who
            if not self._may_hold(caps, reason_code):
                raise ReservationError("FORBIDDEN")
            cur.execute("SELECT 1 FROM driver WHERE id=%s FOR UPDATE", (driver,))   # serializes with the triggers
            if cur.fetchone() is None:
                raise ReservationError("NOT_FOUND")
            if vehicle:
                cur.execute("SELECT 1 FROM synthetic_vehicle WHERE id=%s AND driver_id=%s", (vehicle, driver))
                if cur.fetchone() is None:
                    raise ReservationError("NOT_FOUND")
            if case_id:
                cur.execute("SELECT 1 FROM support_case WHERE id=%s", (case_id,))
                if cur.fetchone() is None:
                    raise ReservationError("NOT_FOUND")
            cur.execute("""SELECT 1 FROM active_compliance_hold WHERE driver_id=%s AND vehicle_id IS NOT DISTINCT FROM %s
                           AND reason_code=%s""", (driver, vehicle, reason_code))
            if cur.fetchone() is not None:
                raise ReservationError("ALREADY_HELD")
            hold = str(uuid4())
            cur.execute("""INSERT INTO compliance_hold (id, driver_id, vehicle_id, reason_code, case_id, note, placed_by)
                           VALUES (%s,%s,%s,%s,%s,%s,%s)""", (hold, driver, vehicle, reason_code, case_id, note, actor))
            self._staff._audit(cur, actor, "staff.hold", driver, None,
                               {"hold_id": hold, "vehicle_id": vehicle, "reason_code": reason_code}, note or reason_code)
            return {"hold_id": hold, "status": "ACTIVE"}
        return self._run(token, "hold_place", key, [driver, vehicle, reason_code, note, case_id], action, "staff")

    def lift_hold(self, token, key, hold_id, reason):
        hold_id = identifier(hold_id)
        reason = _text(reason, NOTE_MAX, required=True)

        def action(cur, who):
            actor, caps = who
            cur.execute("SELECT driver_id, reason_code FROM compliance_hold WHERE id=%s", (hold_id,))
            row = cur.fetchone()
            if row is None:
                raise ReservationError("NOT_FOUND")
            if not self._may_hold(caps, row[1]):
                raise ReservationError("FORBIDDEN")
            cur.execute("SELECT 1 FROM driver WHERE id=%s FOR UPDATE", (row[0],))
            cur.execute("INSERT INTO compliance_hold_lift (hold_id, lifted_by, reason) VALUES (%s,%s,%s)"
                        " ON CONFLICT DO NOTHING RETURNING hold_id", (hold_id, actor, reason))
            if cur.fetchone() is None:
                raise ReservationError("NOT_OPEN")
            self._staff._audit(cur, actor, "staff.hold_lift", row[0], {"hold_id": hold_id}, {"status": "LIFTED"}, reason)
            return {"hold_id": hold_id, "status": "LIFTED"}
        return self._run(token, "hold_lift", key, [hold_id, reason], action, "staff")

    def holds(self, token, driver=None, active_only=True, limit=50):
        limit = bounded(limit, 1, PAGE_MAX)
        with self._db.transaction() as cur:
            _, _, caps, _ = self._staff._caller(cur, token)
            if not caps & {"drivers.read", "drivers.verify", "cases.decide"}:
                raise ReservationError("FORBIDDEN")
            where, params = [], []
            if driver is not None:
                where.append("h.driver_id = %s"); params.append(identifier(driver))
            if active_only:
                where.append("l.hold_id IS NULL")
            clause = (" WHERE " + " AND ".join(where)) if where else ""
            cur.execute(f"""SELECT h.id, h.driver_id, h.vehicle_id, h.reason_code, h.case_id, h.note, h.placed_by,
                                   h.placed_at, l.lifted_by, l.lifted_at, l.reason
                            FROM compliance_hold h LEFT JOIN compliance_hold_lift l ON l.hold_id = h.id{clause}
                            ORDER BY h.placed_at DESC, h.id LIMIT %s""", (*params, limit))
            return [{"hold_id": str(r[0]), "driver_id": str(r[1]), "vehicle_id": str(r[2]) if r[2] else None,
                     "reason_code": r[3], "case_id": str(r[4]) if r[4] else None, "note": r[5],
                     "placed_by": str(r[6]), "placed_at": _iso(r[7]), "status": "LIFTED" if r[8] else "ACTIVE",
                     "lifted_by": str(r[8]) if r[8] else None, "lifted_at": _iso(r[9]), "lift_reason": r[10]}
                    for r in cur.fetchall()]
