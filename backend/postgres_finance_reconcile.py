# SPDX-License-Identifier: AGPL-3.0-only
"""#192: finance reconciliation (#136) over Codex's PostgreSQL completion and capture journal (#181).

Read only. One money row per completed reservation, computed in one snapshot from the
records the ride commands wrote: the reservation and its offer (the locked fare), the test
payment authorization (004), the trip completion, the capture journal and its balanced
entries (005). Nothing is copied and no ledger is added: "collected" is only ever what the
capture journal holds, so the totals equal the journal's sums by construction, and the
summary re-adds the journal on its own to prove it.

Exceptions are computed from those records, never stored. Staff with finance.decide can
review one (acknowledge or explain it). A review is an append-only row keyed by the
exception, the reservation and a digest of the evidence; it never touches money. If the
evidence changes (say the ride is captured later), the old review no longer applies.

Reports run in one REPEATABLE READ, READ ONLY transaction, so a journal written while a
report runs is either wholly in it or wholly out, and the database refuses any write.
Periods are Houston days of completion, inclusive, in integer US cents.
Synthetic test schemas only. The module refuses to run if Codex's tables are missing.
"""
import hashlib
import json
from uuid import uuid4

from .app import Problem
from .finance_reconcile import (CURRENCY, DISPOSITIONS, PERIOD_MAX_DAYS, POLICY_VERSION, REVIEW_REASONS,
                                REVIEWED, TZ, formula_safe, period)
from .postgres_reservations import ReservationError, bounded, identifier
from .postgres_staff_access import PostgresStaffAccess

SOURCE_TABLES = ("reservation", "offer", "test_payment_authorization", "trip_completion",
                 "capture_journal", "capture_journal_entry", "finance_exception_review", "trip_tip",
                 "tip_journal_entry")
ROW_MAX = 5000          # rows per report; more makes the report say it is incomplete
PAGE_MAX, OFFSET_MAX = 100, 5000
NOTE_MAX = 280

PAYMENT_STATES = ("CAPTURED", "CAPTURE_REQUIRED", "AUTHORIZATION_EXPIRED", "CAPTURE_EXCEPTION",
                  "NO_CAPTURE_OBLIGATION", "NO_PAYMENT_RECORD")
EXCEPTIONS = {
    # code: (severity, what it means). The #136 codes keep their meaning; the rest are PostgreSQL ones.
    "NO_PAYMENT_RECORD": ("HIGH", "A completed ride has no payment authorization."),
    "NOT_CAPTURED": ("MEDIUM", "A completed ride must be captured and isn't yet; the authorization is still valid."),
    "AUTHORIZATION_EXPIRED": ("HIGH", "The authorization ran out before the ride was captured. Nothing was collected."),
    "CAPTURE_EXCEPTION": ("HIGH", "Capturing this ride failed and is waiting for someone."),
    "CAPTURE_OBLIGATION_MISSING": ("HIGH", "The ride is completed but its payment isn't marked for capture."),
    "COMPLETION_MISSING": ("HIGH", "The reservation says completed but there is no completion record."),
    "CAPTURE_ENTRY_MISSING": ("HIGH", "The payment says captured but the journal has no capture entry."),
    "CAPTURE_ENTRY_MISMATCH": ("HIGH", "The capture entry's amount or reference doesn't match the authorization."),
    "UNBALANCED_ENTRY": ("HIGH", "The journal entry for this ride doesn't balance."),
    "QUOTE_CHANGED": ("HIGH", "The authorized or offered fare differs from the fare locked on the reservation."),
}
DEFINITIONS = {
    "fare_cents": "The fare locked on the reservation when the rider accepted the offer.",
    "authorized_cents": "What the test payment authorization covers.",
    "collected_cents": "What the capture journal debited to the processor receivable. Only journal entries count.",
    "receivable_cents": "Fare of completed rides with no capture entry yet, including ones whose authorization expired.",
    "unallocated_cents": "Captured money credited to unallocated ride funds; driver payouts aren't modelled yet.",
}
SUM_KEYS = ("fare_cents", "authorized_cents", "collected_cents", "receivable_cents", "unallocated_cents")
FILTERS = {"payment_state": PAYMENT_STATES}

_ROWS = """
SELECT r.id, r.ride_id, r.driver_id, rd.rider_id, r.fare_cents, r.status,
       COALESCE(c.completed_at, r.closed_at) AS completed_at,
       (COALESCE(c.completed_at, r.closed_at) AT TIME ZONE 'America/Chicago')::date AS day,
       c.reservation_id IS NOT NULL AS has_completion,
       o.fare_cents, a.fare_cents, a.status, a.valid_until, a.provider_reference,
       j.amount_cents, j.authorization_reference, j.captured_at,
       e.debit, e.credit, e.lines
FROM reservation r
JOIN ride rd ON rd.id = r.ride_id
LEFT JOIN offer o ON o.id = r.offer_id
LEFT JOIN test_payment_authorization a ON a.reservation_id = r.id
LEFT JOIN trip_completion c ON c.reservation_id = r.id
LEFT JOIN capture_journal j ON j.reservation_id = r.id
LEFT JOIN (SELECT reservation_id,
                  sum(cents) FILTER (WHERE side = 'DEBIT') AS debit,
                  sum(cents) FILTER (WHERE side = 'CREDIT') AS credit,
                  count(*) AS lines
           FROM capture_journal_entry GROUP BY reservation_id) e ON e.reservation_id = r.id
WHERE (r.status = 'COMPLETED_TEST' OR c.reservation_id IS NOT NULL)
  AND (COALESCE(c.completed_at, r.closed_at) AT TIME ZONE 'America/Chicago')::date BETWEEN %s AND %s
ORDER BY completed_at, r.id
LIMIT %s
"""
# The journal on its own, for the same completed days: the cross-check for the totals.
_JOURNAL = """
SELECT e.account, e.side, COALESCE(sum(e.cents), 0)
FROM capture_journal_entry e JOIN trip_completion c ON c.reservation_id = e.reservation_id
WHERE (c.completed_at AT TIME ZONE 'America/Chicago')::date BETWEEN %s AND %s
GROUP BY e.account, e.side
"""


# #246: synthetic tips, in their own balanced journal, by the completed day of their ride.
_TIP_JOURNAL = """
SELECT e.account, e.side, COALESCE(sum(e.cents), 0), count(DISTINCT e.reservation_id)
FROM tip_journal_entry e JOIN trip_completion c ON c.reservation_id = e.reservation_id
WHERE (c.completed_at AT TIME ZONE 'America/Chicago')::date BETWEEN %s AND %s
GROUP BY e.account, e.side
"""


def _iso(value):
    return value.isoformat() if value is not None else None


def evidence_digest(code, row):
    """What an exception was raised on. A review applies only while this is unchanged."""
    keys = ("reservation_id", "fare_cents", "offer_fare_cents", "authorized_cents", "authorization_status",
            "authorization_valid_until", "collected_cents", "journal_debit_cents", "journal_credit_cents",
            "has_completion", "payment_state")
    return hashlib.sha256(json.dumps([code] + [row[k] for k in keys], separators=(",", ":"),
                                     default=str).encode()).hexdigest()


def money_row(raw, now):
    (res, ride, driver, rider, fare, status, completed, day, has_completion, offer_fare, auth_fare, auth_status,
     valid_until, provider_ref, journal_amount, journal_ref, captured_at, debit, credit, lines) = raw
    collected = int(debit or 0)
    row = {"reservation_id": str(res), "ride_id": str(ride), "booking_ref": "RB-" + str(ride)[:8].upper(),
           "driver": str(driver), "rider": str(rider), "completed_at": _iso(completed), "day": day.isoformat(),
           "currency": CURRENCY, "source": "POSTGRES_JOURNAL", "fare_cents": fare, "offer_fare_cents": offer_fare,
           "authorized_cents": auth_fare or 0, "authorization_status": auth_status,
           "authorization_valid_until": _iso(valid_until), "collected_cents": collected,
           "journal_debit_cents": collected, "journal_credit_cents": int(credit or 0),
           "unallocated_cents": int(credit or 0), "receivable_cents": 0, "captured_at": _iso(captured_at),
           "has_completion": has_completion, "payout_state": "NOT_MODELLED", "exceptions": []}
    flag = row["exceptions"].append
    if not has_completion:
        flag("COMPLETION_MISSING")
    if journal_amount is not None:
        state = "CAPTURED"
        if auth_status != "CAPTURED_TEST":
            flag("CAPTURE_OBLIGATION_MISSING")
        if journal_amount != auth_fare or journal_ref != provider_ref:
            flag("CAPTURE_ENTRY_MISMATCH")
        if debit != credit or lines != 2:
            flag("UNBALANCED_ENTRY")
    else:
        # Not in the journal: nothing was collected, whatever the authorization says.
        row["receivable_cents"] = fare
        if auth_status is None:
            state = "NO_PAYMENT_RECORD"
            flag("NO_PAYMENT_RECORD")
        elif auth_status == "CAPTURED_TEST":
            state = "CAPTURE_REQUIRED"
            flag("CAPTURE_ENTRY_MISSING")
        elif auth_status == "CAPTURE_EXCEPTION":
            state = "CAPTURE_EXCEPTION"
            flag("CAPTURE_EXCEPTION")
        elif auth_status == "CAPTURE_REQUIRED":
            if valid_until <= now:
                state = "AUTHORIZATION_EXPIRED"
                flag("AUTHORIZATION_EXPIRED")
            else:
                state = "CAPTURE_REQUIRED"
                flag("NOT_CAPTURED")
        else:   # AUTHORIZED_TEST or VOID_REQUIRED on a completed ride
            state = "NO_CAPTURE_OBLIGATION"
            flag("CAPTURE_OBLIGATION_MISSING")
    if (auth_fare is not None and auth_fare != fare) or (offer_fare is not None and offer_fare != fare):
        flag("QUOTE_CHANGED")
    row["payment_state"] = state
    return row


def totals(rows):
    out = {k: sum(x[k] for x in rows) for k in SUM_KEYS}
    out["rides"] = len(rows)
    return out


class PostgresFinanceReconcile:
    def __init__(self, connect, schema):
        self._staff = PostgresStaffAccess(connect, schema)
        self._db = self._staff._db

    def migrate(self):
        self._db.migrate()

    # ---------- plumbing ----------
    def _snapshot(self, token, need="finance.read"):
        """A report transaction: one snapshot, read only after the caller check."""
        db = self._db

        class Snapshot:
            def __enter__(inner):
                inner._cm = db.transaction()
                cur = inner._cm.__enter__()
                try:
                    # Before any query: one snapshot for the caller check and every read after it.
                    cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
                    actor, _, caps, _ = self._staff._caller(cur, token)
                    if need not in caps:
                        raise ReservationError("FORBIDDEN")
                    # From here the database refuses writes, so a report can't change anything.
                    cur.execute("SET TRANSACTION READ ONLY")
                    self._require_sources(cur)
                    cur.execute("SELECT clock_timestamp()")
                    inner.now = cur.fetchone()[0]
                except BaseException as exc:
                    inner._cm.__exit__(type(exc), exc, exc.__traceback__)
                    raise
                inner.cur, inner.actor, inner.caps = cur, actor, caps
                return inner

            def __exit__(inner, *exc):
                return inner._cm.__exit__(*exc)

        return _Translate(Snapshot())

    @staticmethod
    def _require_sources(cur):
        cur.execute("SELECT " + ",".join("to_regclass(%s) IS NOT NULL" for _ in SOURCE_TABLES), SOURCE_TABLES)
        if not all(cur.fetchone()):
            # Never fabricate a report from part of the records.
            raise ReservationError("FINANCE_SOURCE_MISSING")

    @staticmethod
    def _period(query, now):
        try:
            return period(query, now)
        except Problem:
            raise ReservationError("INVALID_PERIOD") from None

    @staticmethod
    def _keys(query, allowed):
        if not isinstance(query, dict) or set(query) - allowed:
            raise ReservationError("UNKNOWN_FILTER")
        for name, values in FILTERS.items():
            if query.get(name) is not None and query[name] not in values:
                raise ReservationError("UNKNOWN_FILTER")

    @staticmethod
    def _page(query):
        try:
            limit, offset = int(query.get("limit", 25)), int(query.get("offset", 0))
        except (TypeError, ValueError):
            raise ReservationError("INVALID_PAGE") from None
        if not 1 <= limit <= PAGE_MAX or not 0 <= offset <= OFFSET_MAX:
            raise ReservationError("INVALID_PAGE")
        return limit, offset

    @staticmethod
    def _rows(s, start, end):
        s.cur.execute(_ROWS, (start, end, ROW_MAX + 1))
        raw = s.cur.fetchall()
        rows = [money_row(r, s.now) for r in raw[:ROW_MAX]]
        return rows, len(raw) <= ROW_MAX

    @staticmethod
    def _filter(rows, query):
        out = rows
        if query.get("payment_state"):
            out = [x for x in out if x["payment_state"] == query["payment_state"]]
        if query.get("driver"):
            driver = identifier(query["driver"])
            out = [x for x in out if x["driver"] == driver]
        return out

    @staticmethod
    def _reviews(cur, rows):
        """The latest review per (exception, reservation, evidence) for these rows."""
        ids = [x["reservation_id"] for x in rows if x["exceptions"]]
        if not ids:
            return {}
        cur.execute("""SELECT DISTINCT ON (reservation_id, exception_code, evidence_sha256)
                              reservation_id, exception_code, evidence_sha256, seq, disposition, reason_code, note,
                              reviewed_by, reviewed_at
                       FROM finance_exception_review WHERE reservation_id = ANY(%s::uuid[])
                       ORDER BY reservation_id, exception_code, evidence_sha256, seq DESC""", (ids,))
        return {(str(r[0]), r[1], r[2]): {"version": r[3], "disposition": r[4], "reason": r[5], "note": r[6],
                                          "by": str(r[7]), "at": _iso(r[8])} for r in cur.fetchall()}

    def _exceptions(self, cur, rows):
        reviews = self._reviews(cur, rows)
        out = []
        for x in rows:
            for code in x["exceptions"]:
                digest = evidence_digest(code, x)
                review = reviews.get((x["reservation_id"], code, digest))
                out.append({"key": f"{code}:{x['reservation_id']}", "code": code, "severity": EXCEPTIONS[code][0],
                            "about": EXCEPTIONS[code][1], "reservation_id": x["reservation_id"],
                            "ride_id": x["ride_id"], "booking_ref": x["booking_ref"], "driver": x["driver"],
                            "day": x["day"], "payment_state": x["payment_state"], "fare_cents": x["fare_cents"],
                            "evidence_sha256": digest,
                            "status": REVIEWED[review["disposition"]] if review else "OPEN",
                            "review": review, "version": review["version"] if review else 0})
        out.sort(key=lambda e: (e["status"] == "EXPLAINED", e["severity"] != "HIGH", e["day"], e["key"]))
        return out

    @staticmethod
    def _journal(cur, start, end):
        cur.execute(_JOURNAL, (start, end))
        sums = {(a, s): int(c) for a, s, c in cur.fetchall()}
        debit = sum(v for (_, s), v in sums.items() if s == "DEBIT")
        credit = sum(v for (_, s), v in sums.items() if s == "CREDIT")
        return {"processor_receivable_debit_cents": sums.get(("PROCESSOR_RECEIVABLE", "DEBIT"), 0),
                "unallocated_ride_funds_credit_cents": sums.get(("UNALLOCATED_RIDE_FUNDS", "CREDIT"), 0),
                "debit_cents": debit, "credit_cents": credit, "balanced": debit == credit}

    # ---------- reports (GET; finance.read) ----------
    def summary(self, token, query=None):
        query = query or {}
        self._keys(query, {"from", "to"})
        with self._snapshot(token) as s:
            start, end = self._period(query, s.now)
            rows, complete = self._rows(s, start, end)
            journal = self._journal(s.cur, start, end)
            s.cur.execute(_TIP_JOURNAL, (start, end))
            tip_rows = {(a, sd): (int(c), n) for a, sd, c, n in s.cur.fetchall()}
            exceptions = self._exceptions(s.cur, rows)
        t = totals(rows)
        by_state = {}
        for x in rows:
            b = by_state.setdefault(x["payment_state"], {"rides": 0, "fare_cents": 0})
            b["rides"] += 1
            b["fare_cents"] += x["fare_cents"]
        return {"currency": CURRENCY, "tz": TZ, "from": start.isoformat(), "to": end.isoformat(),
                "basis": "COMPLETED_DAY", "source": "POSTGRES_JOURNAL", "totals": t, "by_payment_state": by_state,
                "journal": journal,
                "tips": {"tip_cents": tip_rows.get(("PROCESSOR_RECEIVABLE", "DEBIT"), (0, 0))[0],
                         "tipped_rides": tip_rows.get(("PROCESSOR_RECEIVABLE", "DEBIT"), (0, 0))[1],
                         "driver_tips_payable_credit_cents": tip_rows.get(("DRIVER_TIPS_PAYABLE_TEST", "CREDIT"), (0, 0))[0],
                         "balanced": tip_rows.get(("PROCESSOR_RECEIVABLE", "DEBIT"), (0, 0))[0]
                         == tip_rows.get(("DRIVER_TIPS_PAYABLE_TEST", "CREDIT"), (0, 0))[0],
                         "label": "Test tips, no real payment; separate from fares"},
                # Only provable when every row of the period is in the report.
                "agrees_with_journal": complete and t["collected_cents"] == journal["processor_receivable_debit_cents"]
                and t["unallocated_cents"] == journal["unallocated_ride_funds_credit_cents"],
                "exceptions_open": sum(1 for e in exceptions if e["status"] != "EXPLAINED"),
                "complete": complete, "definitions": DEFINITIONS, "as_of": _iso(s.now),
                "policy_version": POLICY_VERSION, "synthetic": True}

    def rides(self, token, query=None):
        query = query or {}
        self._keys(query, {"from", "to", "payment_state", "driver", "limit", "offset"})
        limit, offset = self._page(query)
        with self._snapshot(token) as s:
            start, end = self._period(query, s.now)
            rows, complete = self._rows(s, start, end)
        rows = self._filter(rows, query)
        return {"items": rows[offset:offset + limit], "total": len(rows), "totals": totals(rows), "offset": offset,
                "limit": limit, "from": start.isoformat(), "to": end.isoformat(), "currency": CURRENCY,
                "complete": complete, "as_of": _iso(s.now)}

    def drivers(self, token, query=None):
        query = query or {}
        self._keys(query, {"from", "to"})
        with self._snapshot(token) as s:
            start, end = self._period(query, s.now)
            rows, complete = self._rows(s, start, end)
        per = {}
        for x in rows:
            per.setdefault(x["driver"], []).append(x)
        items = [{"driver": d, **totals(rs), "uncollected_rides": sum(1 for x in rs if x["receivable_cents"])}
                 for d, rs in sorted(per.items())]
        return {"items": items, "from": start.isoformat(), "to": end.isoformat(), "currency": CURRENCY,
                "complete": complete, "as_of": _iso(s.now)}

    def exceptions(self, token, query=None):
        query = query or {}
        self._keys(query, {"from", "to", "code", "status", "limit", "offset"})
        if query.get("code") is not None and query["code"] not in EXCEPTIONS:
            raise ReservationError("UNKNOWN_FILTER")
        if query.get("status") is not None and query["status"] not in ("OPEN", "ACKNOWLEDGED", "EXPLAINED"):
            raise ReservationError("UNKNOWN_FILTER")
        limit, offset = self._page(query)
        with self._snapshot(token) as s:
            start, end = self._period(query, s.now)
            rows, complete = self._rows(s, start, end)
            every = self._exceptions(s.cur, rows)
            can_review = "finance.decide" in s.caps
        items = [e for e in every if (not query.get("code") or e["code"] == query["code"])
                 and (not query.get("status") or e["status"] == query["status"])]
        counts = {}
        for e in every:
            counts[e["status"]] = counts.get(e["status"], 0) + 1
        return {"items": items[offset:offset + limit], "total": len(items), "counts": counts, "offset": offset,
                "limit": limit, "from": start.isoformat(), "to": end.isoformat(), "complete": complete,
                "can_review": can_review, "as_of": _iso(s.now)}

    def export(self, token, query=None):
        query = query or {}
        self._keys(query, {"from", "to", "payment_state", "driver"})
        with self._snapshot(token) as s:
            start, end = self._period(query, s.now)
            rows, complete = self._rows(s, start, end)
        rows = self._filter(rows, query)
        cols = ("booking_ref", "day", "payment_state", "currency", "fare_cents", "authorized_cents",
                "collected_cents", "receivable_cents", "unallocated_cents", "payout_state", "driver", "exceptions")
        # References, days, states, cents and staff-visible ids only. No rider id, names or places.
        lines = [",".join(cols)] + [",".join(formula_safe(" ".join(x[c]) if c == "exceptions" else x[c])
                                             for c in cols) for x in rows]
        return {"filename": f"rideguru-finance-{start.isoformat()}-to-{end.isoformat()}-test-data.csv",
                "rows": len(rows), "complete": complete, "csv": "\n".join(lines) + "\n"}

    # ---------- review (finance.decide) ----------
    def review(self, token, key, code, reservation, expected_version, disposition, reason, note=None):
        """Record what finance staff found. It never changes an amount, a state or the journal."""
        if code not in EXCEPTIONS:
            raise ReservationError("NOT_FOUND")
        reservation = identifier(reservation)
        expected = bounded(expected_version, 0, 999)
        if disposition not in DISPOSITIONS or reason not in REVIEW_REASONS:
            raise ReservationError("INVALID_CHOICE")
        if disposition == "EXPLAIN" and reason == "LOOKING_INTO_IT":
            raise ReservationError("EXPLAIN_NEEDS_FINDING")
        if note is not None:
            if not isinstance(note, str) or not 1 <= len(note.strip()) <= NOTE_MAX:
                raise ReservationError("INVALID_NOTE")
            from .case_queue import redact
            note = redact(note.strip())
        payload = [code, reservation, expected, disposition, reason, note]

        def action(cur, actor):
            cur.execute(_ROWS.replace("WHERE (r.status", "WHERE r.id = %s AND (r.status"),
                        (reservation, "-infinity", "infinity", 1))
            raw = cur.fetchone()
            cur.execute("SELECT clock_timestamp()")
            now = cur.fetchone()[0]
            row = money_row(raw, now) if raw else None
            if row is None or code not in row["exceptions"]:
                raise ReservationError("EXCEPTION_CLEARED")
            digest = evidence_digest(code, row)
            cur.execute("""SELECT COALESCE(max(seq), 0) FROM finance_exception_review
                           WHERE exception_code=%s AND reservation_id=%s AND evidence_sha256=%s""",
                        (code, reservation, digest))
            if cur.fetchone()[0] != expected:
                raise ReservationError("STALE_VERSION")
            review_id = str(uuid4())
            # A concurrent reviewer at the same version waits, then writes nothing.
            cur.execute("""INSERT INTO finance_exception_review (id, exception_code, reservation_id, evidence_sha256,
                               seq, disposition, reason_code, note, reviewed_by)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING reviewed_at""",
                        (review_id, code, reservation, digest, expected + 1, disposition, reason, note, actor))
            done = cur.fetchone()
            if done is None:
                raise ReservationError("STALE_VERSION")
            self._staff._audit(cur, actor, "staff.finance_review", reservation,
                               {"code": code, "version": expected},
                               {"code": code, "version": expected + 1, "disposition": disposition}, reason)
            return {"review_id": review_id, "code": code, "reservation_id": reservation, "version": expected + 1,
                    "status": REVIEWED[disposition], "disposition": disposition, "reason": reason, "note": note,
                    "evidence_sha256": digest, "by": actor, "at": _iso(done[0]), "synthetic": True}

        return self._staff._command(token, "finance_review", key, payload, action, need="finance.decide")


class _Translate:
    """Database failures during a report become the same codes the commands use."""

    def __init__(self, inner):
        self._inner = inner

    def __enter__(self):
        try:
            return self._inner.__enter__()
        except Exception as exc:
            _raise(exc)

    def __exit__(self, kind, exc, tb):
        try:
            suppressed = self._inner.__exit__(kind, exc, tb)
        except Exception as error:
            _raise(error)
        if exc is not None and not suppressed and isinstance(exc, Exception):
            _raise(exc)
        return suppressed


def _raise(exc):
    if isinstance(exc, ReservationError):
        raise exc
    code = getattr(exc, "sqlstate", None)
    if code in ("40001", "40P01", "55P03", "57014"):
        raise ReservationError("RETRY") from None
    if code == "25006":     # a write in the read-only report transaction
        raise ReservationError("READ_ONLY") from None
    raise exc


__all__ = ["PostgresFinanceReconcile", "EXCEPTIONS", "PAYMENT_STATES", "PERIOD_MAX_DAYS", "money_row",
           "evidence_digest"]
