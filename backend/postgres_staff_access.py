# SPDX-License-Identifier: AGPL-3.0-only
"""#190: staff sign-in, roles and the team membership lifecycle (#137) in PostgreSQL.

A staff account is a `pilot_principal` with role 'staff' (Codex's 002, widened by this
change's migration), so sign-in and sessions are Codex's digest-only `login` and
`pilot_session`, unchanged. Roles and capabilities are the #137 ones from
`staff_console.STAFF_ROLES`: one source for SQLite and PostgreSQL.

Rules, as in #137:
- Only an ACTIVE member with staff.manage invites, changes roles or status; never for
  themselves. LEAD is set up on the server only and can't be changed from the console.
- Routine roles apply at once. Elevated roles (ADMIN, TREASURER, AUDITOR) need a second,
  independent staff.manage member: not the person who asked, not the person it is for.
- Invites last 72 hours and are accepted once by the invited account.
- At least one ACTIVE staff.manage member always remains (the lead counts).
- Suspending or removing someone disables the account and ends their sessions in the same
  transaction; their next call is refused. REMOVED is final.
- Every command takes an idempotency key and, when it changes a row, the expected version,
  and writes exactly one append-only audit row with the reason.
Synthetic test schemas only. Accounts are provisioned by the trusted test harness.
"""
from contextlib import contextmanager
import json
from uuid import uuid4

from . import pilot_accounts as accounts
from .app import Problem
from .postgres_pilot_accounts import PostgresPilotAccounts, _digest, _principal
from .postgres_reservations import PostgresReservations, ReservationError, bounded, fingerprint, identifier
from . import community_market  # noqa: F401  loads staff_console in its import order
from .staff_console import ASSIGNABLE, ELEVATED_ROLES, STAFF_ROLES

INVITE_HOURS = 72
PAGE_MAX = 100
REASON = (3, 280)
MANAGERS = tuple(r for r, (_, _, caps) in STAFF_ROLES.items() if "staff.manage" in caps)


def capabilities(role):
    return frozenset(STAFF_ROLES[role][2]) if role in STAFF_ROLES else frozenset()


def _reason(value):
    if not isinstance(value, str) or not REASON[0] <= len(value.strip()) <= REASON[1]:
        raise ReservationError("INVALID_REASON")
    return value.strip()


def _iso(value):
    return value.isoformat() if value is not None else None


class PostgresStaffAccess:
    def __init__(self, connect, schema):
        self._db = PostgresReservations(connect, schema)
        self._accounts = PostgresPilotAccounts(connect, schema)

    def migrate(self):
        self._db.migrate()

    # ---------- trusted setup (test harness / server operator only) ----------
    def provision_test_staff_account(self, username, password):
        """A staff account that is not on the team yet (like #137's server-made accounts)."""
        try:
            username = accounts.username(username)
            credentials = accounts.credentials(password)
        except Problem:
            raise ReservationError("INVALID_CREDENTIALS") from None
        principal = str(uuid4())
        with self._db.transaction() as cur:
            cur.execute("""INSERT INTO pilot_principal (id, username, role, salt, password_hash)
                           VALUES (%s,%s,'staff',%s,%s) ON CONFLICT DO NOTHING RETURNING id""",
                        (principal, username, credentials["salt"], credentials["password_hash"]))
            if cur.fetchone() is None:
                raise ReservationError("ACCOUNT_EXISTS")
        return principal

    def provision_test_member(self, username, password, role, expires_at=None):
        """Server setup of an ACTIVE member, the only way to make a LEAD. Audited as setup."""
        if role not in STAFF_ROLES:
            raise ReservationError("INVALID_ROLE")
        principal = self.provision_test_staff_account(username, password)
        with self._db.transaction() as cur:
            cur.execute("INSERT INTO staff_member (principal_id, status) VALUES (%s, 'ACTIVE')", (principal,))
            cur.execute("""INSERT INTO staff_role_grant (id, principal_id, role, expires_at)
                           VALUES (%s,%s,%s,%s)""", (str(uuid4()), principal, role, expires_at))
            self._audit(cur, None, "staff.setup", principal, None, {"status": "ACTIVE", "role": role},
                        "trusted server setup")
        return principal

    def login(self, username, password):
        return self._accounts.login(username, password)

    def logout(self, token):
        return self._accounts.logout(token)

    # ---------- who is calling ----------
    @staticmethod
    def _member(cur, principal, lock=False):
        cur.execute(f"""SELECT m.status, m.version, g.role, g.expires_at, g.expires_at IS NOT NULL
                               AND g.expires_at <= clock_timestamp()
                        FROM staff_member m LEFT JOIN staff_role_grant g
                          ON g.principal_id = m.principal_id AND g.ended_at IS NULL
                        WHERE m.principal_id = %s {"FOR UPDATE OF m" if lock else ""}""", (principal,))
        return cur.fetchone()

    def _caller(self, cur, token):
        """(principal, role, capabilities) for a valid staff session; locks the principal
        FOR SHARE (Codex's lock order), so a concurrent suspension waits or wins."""
        principal, kind, _ = _principal(cur, _digest(token))
        if kind != "staff":
            raise ReservationError("FORBIDDEN")
        row = self._member(cur, principal)
        if row is None:
            return principal, None, frozenset(), None
        status, _, role, _, expired = row
        caps = capabilities(role) if status == "ACTIVE" and role and not expired else frozenset()
        return principal, role, caps, status

    def session(self, token):
        """What a staff session may do now. The console read models take this set."""
        with self._db.transaction() as cur:
            principal, role, caps, status = self._caller(cur, token)
            return {"principal_id": principal, "status": status, "role": role,
                    "role_label": STAFF_ROLES[role][0] if role else None, "capabilities": sorted(caps)}

    def capabilities(self, token):
        with self._db.transaction() as cur:
            return self._caller(cur, token)[2]

    # ---------- command plumbing ----------
    @staticmethod
    def _audit(cur, actor, action, target, before, after, reason):
        cur.execute("""INSERT INTO staff_audit (id, actor_id, action, target_id, before, after, reason)
                       VALUES (%s,%s,%s,%s,%s::jsonb,%s::jsonb,%s)""",
                    (str(uuid4()), actor, action, target, json.dumps(before), json.dumps(after), reason))

    def _command(self, token, command, key, payload, action, need="staff.manage"):
        key = identifier(key)
        digest = fingerprint(payload)
        # Expiry is housekeeping that must stick even when the command itself is refused
        # (an expired invite is refused, and stays expired), so it commits on its own first.
        with self._db.transaction() as cur:
            self._expire_open(cur)
        try:
            with self._db.transaction() as cur:
                actor, role, caps, status = self._caller(cur, token)
                if need and need not in caps:
                    raise ReservationError("FORBIDDEN")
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
                result = action(cur, actor)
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

    def _target(self, cur, actor, target, version=None):
        target = identifier(target)
        if target == actor:
            raise ReservationError("NOT_YOURSELF")
        row = self._member(cur, target, lock=True)
        if row is None:
            raise ReservationError("NOT_FOUND")
        if version is not None and row[1] != bounded(version, 1, 2**63 - 1):
            raise ReservationError("STALE_VERSION")
        if row[2] == "LEAD":
            raise ReservationError("LEAD_IS_SERVER_SET")
        return target, row

    @staticmethod
    def _bump(cur, target, status):
        cur.execute("""UPDATE staff_member SET status=%s, version=version+1, updated_at=clock_timestamp()
                       WHERE principal_id=%s RETURNING version""", (status, target))
        return cur.fetchone()[0]

    @staticmethod
    def _grant(cur, target, role, by, approved_by=None):
        cur.execute("""UPDATE staff_role_grant SET ended_at=clock_timestamp()
                       WHERE principal_id=%s AND ended_at IS NULL""", (target,))
        cur.execute("""INSERT INTO staff_role_grant (id, principal_id, role, granted_by, approved_by)
                       VALUES (%s,%s,%s,%s,%s)""", (str(uuid4()), target, role, by, approved_by))

    @staticmethod
    def _guard_managers(cur, leaving):
        """Serialize every change that could remove the last ACTIVE staff.manage member:
        lock all of them in one order, then count who would remain."""
        cur.execute("""SELECT m.principal_id FROM staff_member m JOIN staff_role_grant g
                         ON g.principal_id = m.principal_id AND g.ended_at IS NULL
                       WHERE m.status = 'ACTIVE' AND g.role = ANY(%s)
                         AND (g.expires_at IS NULL OR g.expires_at > clock_timestamp())
                       ORDER BY m.principal_id FOR UPDATE OF m""", (list(MANAGERS),))
        remaining = [str(r[0]) for r in cur.fetchall() if str(r[0]) != leaving]
        if not remaining:
            raise ReservationError("LAST_MANAGER")

    @staticmethod
    def _expire_open(cur):
        cur.execute("""UPDATE staff_request SET status='EXPIRED', version=version+1, decided_at=clock_timestamp()
                       WHERE status IN ('AWAITING_APPROVAL','PENDING_ACCEPT') AND expires_at <= clock_timestamp()
                       RETURNING id, principal_id, kind""")
        for rid, principal, kind in cur.fetchall():
            if kind == "INVITE":
                cur.execute("""UPDATE staff_member SET status='REMOVED', version=version+1, updated_at=clock_timestamp()
                               WHERE principal_id=%s AND status='INVITED'""", (principal,))

    @staticmethod
    def _request_view(r):
        keys = ("request_id", "kind", "principal_id", "role", "status", "requested_by", "reviewed_by", "version",
                "created_at", "expires_at", "decided_at", "reason")
        return {k: (str(v) if k in ("request_id", "principal_id", "requested_by", "reviewed_by") and v else
                    _iso(v) if k in ("created_at", "expires_at", "decided_at") else v) for k, v in zip(keys, r)}

    @staticmethod
    def _request(cur, rid, version):
        cur.execute("""SELECT id, kind, principal_id, role, status, requested_by, reviewed_by, version, created_at,
                              expires_at, decided_at, reason
                       FROM staff_request WHERE id=%s FOR UPDATE""", (identifier(rid),))
        r = cur.fetchone()
        if r is None:
            raise ReservationError("NOT_FOUND")
        if version is not None and r[7] != bounded(version, 1, 2**63 - 1):
            raise ReservationError("STALE_VERSION")
        return r

    # ---------- commands ----------
    def invite(self, token, key, account, role, reason):
        if role not in ASSIGNABLE:
            raise ReservationError("INVALID_ROLE")
        reason = _reason(reason)
        account = identifier(account)

        def action(cur, actor):
            if account == actor:
                raise ReservationError("NOT_YOURSELF")
            cur.execute("SELECT role FROM pilot_principal WHERE id=%s FOR UPDATE", (account,))
            row = cur.fetchone()
            if row is None or row[0] != "staff":
                raise ReservationError("NOT_FOUND")
            cur.execute("SELECT status FROM staff_member WHERE principal_id=%s", (account,))
            if cur.fetchone() is not None:
                raise ReservationError("ALREADY_ON_TEAM")
            cur.execute("INSERT INTO staff_member (principal_id, status) VALUES (%s,'INVITED')", (account,))
            status = "AWAITING_APPROVAL" if role in ELEVATED_ROLES else "PENDING_ACCEPT"
            rid = str(uuid4())
            cur.execute("""INSERT INTO staff_request (id, kind, principal_id, role, status, requested_by, reason, expires_at)
                           VALUES (%s,'INVITE',%s,%s,%s,%s,%s,clock_timestamp() + %s * interval '1 hour')""",
                        (rid, account, role, status, actor, reason, INVITE_HOURS))
            self._audit(cur, actor, "staff.invite", account, None, {"role": role, "status": status}, reason)
            return {"request_id": rid, "status": status, "version": 1}
        return self._command(token, "invite", key, [account, role, reason], action)

    def review(self, token, key, request_id, expected_version, decision, reason):
        if decision not in ("APPROVE", "REJECT"):
            raise ReservationError("INVALID_DECISION")
        reason = _reason(reason)

        def action(cur, actor):
            r = self._request(cur, request_id, expected_version)
            if r[4] != "AWAITING_APPROVAL":
                raise ReservationError("NOT_OPEN")
            if actor in (str(r[2]), str(r[5])):
                raise ReservationError("SECOND_ADMIN_REQUIRED")
            target, kind, role = str(r[2]), r[1], r[3]
            if decision == "REJECT":
                status = "REJECTED"
                if kind == "INVITE":
                    self._bump(cur, target, "REMOVED")
            elif kind == "INVITE":
                status = "PENDING_ACCEPT"
            else:
                status = "APPLIED"
                member = self._member(cur, target, lock=True)
                if member is None or member[0] != "ACTIVE":
                    raise ReservationError("NOT_ACTIVE")
                if member[2] in MANAGERS and role not in MANAGERS:
                    self._guard_managers(cur, target)
                self._grant(cur, target, role, str(r[5]), actor)
                self._bump(cur, target, "ACTIVE")
            cur.execute("""UPDATE staff_request SET status=%s, reviewed_by=%s, version=version+1,
                                  decided_at=CASE WHEN %s='PENDING_ACCEPT' THEN NULL ELSE clock_timestamp() END
                           WHERE id=%s RETURNING version""", (status, actor, status, str(r[0])))
            version = cur.fetchone()[0]
            self._audit(cur, actor, "staff.review", target, {"request": r[4]}, {"request": status, "role": role}, reason)
            return {"request_id": str(r[0]), "status": status, "version": version}
        return self._command(token, "review", key, [identifier(request_id), expected_version, decision, reason], action)

    def answer_invitation(self, token, key, request_id, accept):
        if type(accept) is not bool:
            raise ReservationError("INVALID_DECISION")

        def action(cur, actor):
            r = self._request(cur, request_id, None)
            if str(r[2]) != actor or r[1] != "INVITE":
                raise ReservationError("NOT_FOUND")
            if r[4] != "PENDING_ACCEPT":
                raise ReservationError("NOT_OPEN")
            status = "ACCEPTED" if accept else "DECLINED"
            if accept:
                self._grant(cur, actor, r[3], str(r[5]), str(r[6]) if r[6] else None)
            self._bump(cur, actor, "ACTIVE" if accept else "REMOVED")
            cur.execute("""UPDATE staff_request SET status=%s, version=version+1, decided_at=clock_timestamp()
                           WHERE id=%s""", (status, str(r[0])))
            self._audit(cur, actor, "staff.answer", actor, {"status": "INVITED"},
                        {"status": "ACTIVE" if accept else "REMOVED", "role": r[3] if accept else None},
                        "accepted the invitation" if accept else "declined the invitation")
            return {"request_id": str(r[0]), "status": status}
        return self._command(token, "answer_invitation", key, [identifier(request_id), accept], action, need=None)

    def change_role(self, token, key, target, expected_version, role, reason):
        if role not in ASSIGNABLE:
            raise ReservationError("INVALID_ROLE")
        reason = _reason(reason)

        def action(cur, actor):
            who, row = self._target(cur, actor, target, expected_version)
            if row[0] != "ACTIVE":
                raise ReservationError("NOT_ACTIVE")
            if row[2] == role:
                raise ReservationError("NO_CHANGE")
            if role in ELEVATED_ROLES:
                rid = str(uuid4())
                cur.execute("""INSERT INTO staff_request (id, kind, principal_id, role, status, requested_by, reason, expires_at)
                               VALUES (%s,'ROLE_CHANGE',%s,%s,'AWAITING_APPROVAL',%s,%s,
                                       clock_timestamp() + %s * interval '1 hour')""",
                            (rid, who, role, actor, reason, INVITE_HOURS))
                self._audit(cur, actor, "staff.role_request", who, {"role": row[2]}, {"role": role}, reason)
                return {"request_id": rid, "status": "AWAITING_APPROVAL", "version": row[1]}
            if row[2] in MANAGERS:
                self._guard_managers(cur, who)
            self._grant(cur, who, role, actor)
            version = self._bump(cur, who, "ACTIVE")
            self._audit(cur, actor, "staff.role", who, {"role": row[2]}, {"role": role}, reason)
            return {"principal_id": who, "role": role, "status": "APPLIED", "version": version}
        return self._command(token, "change_role", key, [identifier(target), expected_version, role, reason], action)

    def set_status(self, token, key, target, expected_version, status, reason):
        if status not in ("ACTIVE", "SUSPENDED", "REMOVED"):
            raise ReservationError("INVALID_STATUS")
        reason = _reason(reason)

        def action(cur, actor):
            who, row = self._target(cur, actor, target, expected_version)
            current = row[0]
            allowed = {"ACTIVE": ("SUSPENDED", "REMOVED"), "SUSPENDED": ("ACTIVE", "REMOVED")}
            if status not in allowed.get(current, ()):
                raise ReservationError("NOT_ALLOWED")
            if status != "ACTIVE" and current == "ACTIVE":
                self._guard_managers(cur, who)
            cur.execute("UPDATE pilot_principal SET disabled=%s WHERE id=%s", (status != "ACTIVE", who))
            if status != "ACTIVE":
                cur.execute("DELETE FROM pilot_session WHERE principal_id=%s", (who,))
                cur.execute("""UPDATE staff_request SET status='REJECTED', version=version+1, decided_at=clock_timestamp()
                               WHERE principal_id=%s AND status IN ('AWAITING_APPROVAL','PENDING_ACCEPT')""", (who,))
            if status == "REMOVED":
                cur.execute("""UPDATE staff_role_grant SET ended_at=clock_timestamp()
                               WHERE principal_id=%s AND ended_at IS NULL""", (who,))
            version = self._bump(cur, who, status)
            self._audit(cur, actor, "staff.status", who, {"status": current}, {"status": status}, reason)
            return {"principal_id": who, "status": status, "version": version}
        return self._command(token, "set_status", key, [identifier(target), expected_version, status, reason], action)

    # ---------- reads ----------
    def roster(self, token, limit=50, after=None):
        limit = bounded(limit, 1, PAGE_MAX)
        with self._db.transaction() as cur:
            _, _, caps, _ = self._caller(cur, token)
            if not caps & {"staff.manage", "audit.read"}:
                raise ReservationError("FORBIDDEN")
            params, clause = [], ""
            if after is not None:
                clause, params = "WHERE m.principal_id > %s", [identifier(after)]
            cur.execute(f"""SELECT m.principal_id, p.username, m.status, m.version, g.role, g.expires_at, m.updated_at
                            FROM staff_member m JOIN pilot_principal p ON p.id = m.principal_id
                            LEFT JOIN staff_role_grant g ON g.principal_id = m.principal_id AND g.ended_at IS NULL
                            {clause} ORDER BY m.principal_id LIMIT %s""", (*params, limit + 1))
            rows = cur.fetchall()
            cur.execute("""SELECT id, kind, principal_id, role, status, requested_by, reviewed_by, version, created_at,
                                  expires_at, decided_at, reason FROM staff_request
                           WHERE status IN ('AWAITING_APPROVAL','PENDING_ACCEPT') AND expires_at > clock_timestamp()
                           ORDER BY created_at, id LIMIT %s""", (PAGE_MAX,))
            requests = [self._request_view(r) for r in cur.fetchall()]
            return {"members": [{"principal_id": str(r[0]), "username": r[1], "status": r[2], "version": r[3],
                                 "role": r[4], "role_label": STAFF_ROLES[r[4]][0] if r[4] else None,
                                 "role_expires_at": _iso(r[5]), "updated_at": _iso(r[6])} for r in rows[:limit]],
                    "next": str(rows[limit - 1][0]) if len(rows) > limit else None, "open_requests": requests}

    def audit_page(self, token, limit=50, before=None, target=None):
        limit = bounded(limit, 1, PAGE_MAX)
        with self._db.transaction() as cur:
            _, _, caps, _ = self._caller(cur, token)
            if "audit.read" not in caps:
                raise ReservationError("FORBIDDEN")
            where, params = [], []
            if target is not None:
                where.append("target_id = %s"); params.append(identifier(target))
            if before is not None:
                where.append("(occurred_at, id) < (SELECT occurred_at, id FROM staff_audit WHERE id = %s)")
                params.append(identifier(before))
            clause = ("WHERE " + " AND ".join(where)) if where else ""
            cur.execute(f"""SELECT id, actor_id, action, target_id, before, after, reason, occurred_at FROM staff_audit
                            {clause} ORDER BY occurred_at DESC, id DESC LIMIT %s""", (*params, limit + 1))
            rows = cur.fetchall()
            return {"items": [{"id": str(r[0]), "actor_id": str(r[1]) if r[1] else None, "action": r[2],
                               "target_id": str(r[3]), "before": r[4], "after": r[5], "reason": r[6],
                               "at": _iso(r[7])} for r in rows[:limit]],
                    "next": str(rows[limit - 1][0]) if len(rows) > limit else None}

    def my_invitations(self, token):
        with self._db.transaction() as cur:
            actor, _, _, _ = self._caller(cur, token)
            cur.execute("""SELECT id, kind, principal_id, role, status, requested_by, reviewed_by, version, created_at,
                                  expires_at, decided_at, reason FROM staff_request
                           WHERE principal_id=%s AND kind='INVITE' AND status IN ('AWAITING_APPROVAL','PENDING_ACCEPT')
                             AND expires_at > clock_timestamp()""", (actor,))
            return [self._request_view(r) for r in cur.fetchall()]
