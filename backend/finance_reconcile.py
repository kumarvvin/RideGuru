# SPDX-License-Identifier: AGPL-3.0-only
"""Finance reconciliation for staff (#136). Read only: it reports money the payment code recorded and moves none.

One function turns a completed ride, plus its payment record and journal entries when signed in, into one money row.
Every staff money view reads from these rows: the overview tiles, the Money section's totals, its by-driver table,
its rides list, its exceptions and its CSV. The rows keep separate what was charged, collected, refunded, owed to
the driver, paid out to the driver and owed to the co-op, so they don't disagree with each other, and the driver's
statement (#110) agrees with them for the same days.

Two payment models feed it:
- Quick demo (payment_choice): the ride carries `collection` (IN_APP or DIRECT) and `collection_status`. There is
  no payout step, so the payout of an in-app fare is NOT_TRACKED (shown as unknown, never as paid).
- Signed in (pilot_finance): a payment record AUTHORIZED -> CAPTURED -> REFUNDED or VOIDED, a payout status, and
  a balanced journal. Payouts are simulated; "paid out" means the simulated payout entry was posted.

Exceptions are computed from the records, not stored. Staff with finance.decide can review one (acknowledge or
explain it, with a reason and an optional note). A review never edits an amount or moves money. The existing
simulated payout and refund decisions stay where they were (/finance/{id}/payout|refund).

Amounts are integer US cents. Periods are by the day the ride was completed, in Houston time (America/Chicago).
Synthetic data only.
"""
import re
from copy import deepcopy
from datetime import date, timedelta

from .app import Problem, dt, integer
from .subscriptions import HOUSTON, local_day

CURRENCY = "USD"
TZ = "America/Chicago"
POLICY_VERSION = "rideguru-finance-reconciliation-v1"
PERIOD_MAX_DAYS = 366
DEFAULT_DAYS = 30
PAGE_MAX, OFFSET_MAX = 100, 5000
AGING = timedelta(hours=24)

# Where the rider's money is.
PAYMENT_STATES = ("DUE", "REQUESTED", "COLLECTED", "DIRECT_CONFIRMED", "DIRECT_UNCONFIRMED",
                  "AUTHORIZED", "REFUNDED", "VOIDED", "NO_PAYMENT_RECORD")
# Where the driver's share is.
PAYOUT_STATES = ("NOT_DUE", "PAYABLE", "HELD", "PAID_OUT", "REVERSED", "NOT_TRACKED", "DIRECT")
EXCEPTIONS = {
    # code: (severity, what it means)
    "NO_PAYMENT_RECORD": ("HIGH", "A completed signed-in ride has no payment record."),
    "NOT_CAPTURED": ("HIGH", "A completed ride's payment is still only authorized."),
    "CAPTURE_ENTRY_MISSING": ("HIGH", "The payment says captured but the journal has no capture entry."),
    "CAPTURE_ENTRY_MISMATCH": ("HIGH", "The capture entry's amounts don't match the payment record."),
    "PAYOUT_ENTRY_MISSING": ("HIGH", "The payout is marked paid but the journal has no payout entry."),
    "REFUND_ENTRY_MISSING": ("HIGH", "The payment says refunded but the journal has no refund entry."),
    "UNBALANCED_ENTRY": ("HIGH", "A journal entry for this ride doesn't balance."),
    "QUOTE_CHANGED": ("HIGH", "The payment's fare differs from the fare locked on the ride."),
    "REFUND_REVIEW_PENDING": ("MEDIUM", "The rider asked for a refund; the driver's payout is on hold."),
    "UNPAID_AFTER_24H": ("MEDIUM", "An in-app fare is still not paid a day after the ride."),
    "DIRECT_UNCONFIRMED_AFTER_24H": ("MEDIUM", "The driver hasn't confirmed a direct payment a day after the ride."),
}
DISPOSITIONS = ("ACKNOWLEDGE", "EXPLAIN")
REVIEWED = {"ACKNOWLEDGE": "ACKNOWLEDGED", "EXPLAIN": "EXPLAINED"}
REVIEW_REASONS = ("LOOKING_INTO_IT", "TIMING_DIFFERENCE", "SIMULATOR_LIMIT", "TEST_DATA", "FOLLOW_UP_RIDER",
                  "FOLLOW_UP_DRIVER", "DUPLICATE_OF_ANOTHER")
DEFINITIONS = {
    "fare_cents": "The driver's fare for the trip, before anything is added or kept.",
    "charges_cents": "What the rider pays on top of the fare: trip insurance, airport and card costs, tax.",
    "rider_total_cents": "Fare plus charges plus waiting and approved tolls: what the rider owes for the trip.",
    "tips_cents": "Tips collected (in the app or confirmed paid directly). All of a tip is the driver's.",
    "collected_in_app_cents": "Money actually collected in the app (simulated). Not counted until it is paid.",
    "collected_direct_cents": "Money the driver confirmed the rider paid them directly.",
    "receivable_cents": "Owed for completed trips but not collected yet, or a direct payment not confirmed yet.",
    "refunded_cents": "Money given back to riders (simulated).",
    "card_fees_cents": "The 5% card cost kept from in-app fares that were collected.",
    "driver_earned_cents": "The driver's share of collected trips (fare less any card fee, plus waiting and tolls).",
    "driver_payable_cents": "Earned and collected, not paid out to the driver yet. Held while a refund is reviewed.",
    "driver_paid_out_cents": "Paid out to the driver (simulated payout entries). Unknown on the quick demo server.",
    "owed_to_coop_cents": "What drivers paid directly owe the co-op for insurance and airport fees.",
}


def formula_safe(value):
    """A CSV cell a spreadsheet won't run: text starting with = + - @ or a tab/CR gets a leading apostrophe."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    text = str(value)
    if text[:1] in ("=", "+", "-", "@", "\t", "\r"):
        text = "'" + text
    return '"' + text.replace('"', '""') + '"' if re.search(r'[",\n\r]', text) else text


def period(query, now):
    """from/to as Houston days, inclusive; default the last 30 days; at most 366 days."""
    today = now.astimezone(HOUSTON).date()
    try:
        end = date.fromisoformat(query["to"]) if query.get("to") else today
        start = date.fromisoformat(query["from"]) if query.get("from") else end - timedelta(days=DEFAULT_DAYS - 1)
    except ValueError:
        raise Problem(400, "from and to are dates like 2026-12-01")
    if start > end:
        raise Problem(400, "from must be on or before to")
    if (end - start).days + 1 > PERIOD_MAX_DAYS:
        raise Problem(400, f"A period is at most {PERIOD_MAX_DAYS} days")
    return start, end


def page_args(query):
    try:
        limit, offset = int(query.get("limit", 25)), int(query.get("offset", 0))
    except ValueError:
        raise Problem(400, "limit and offset must be whole numbers")
    if not 1 <= limit <= PAGE_MAX or not 0 <= offset <= OFFSET_MAX:
        raise Problem(400, f"limit is 1 to {PAGE_MAX}; offset 0 to {OFFSET_MAX}")
    return limit, offset


def _balanced(entry):
    return sum(x["debit_cents"] for x in entry["lines"]) == sum(x["credit_cents"] for x in entry["lines"])


def _line(entry, account, side):
    return sum(x[side] for x in entry["lines"] if x["account"] == account)


def money_row(r, pay=None, refund_req=None, journal=None, signed_in=False, now=None):
    """The one money row for a completed ride. pay/refund_req/journal: the signed-in records, if any."""
    p = r.get("locked_pricing") or {}
    fare = p.get("driver_fare_cents", p.get("driver_payout_cents", 0))
    total = p.get("total_cents", 0)
    share = p.get("driver_payout_cents", fare)
    row = {"ride_id": r["id"], "booking_ref": "RB-" + r["id"][:8].upper(), "driver": r.get("driver"), "rider": r.get("passenger"),
           "completed_at": r.get("completed_at"), "day": local_day(r["completed_at"]).isoformat() if r.get("completed_at") else None,
           "currency": CURRENCY, "fare_cents": fare, "charges_cents": total - fare, "extras_cents": 0, "extras_card_cost_cents": 0,
           "tip_cents": 0, "tip_state": None, "card_fee_cents": 0, "collected_in_app_cents": 0, "collected_direct_cents": 0,
           "receivable_cents": 0, "refunded_cents": 0, "driver_earned_cents": 0, "driver_receivable_cents": 0,
           "driver_payable_cents": 0, "driver_paid_out_cents": 0, "owed_to_coop_cents": 0, "exceptions": []}
    flag = row["exceptions"].append
    if signed_in:
        row["source"] = "PAYMENT_RECORD"
        row["collection"] = "IN_APP"
        journal = journal or {}
        if not pay:
            row.update(payment_state="NO_PAYMENT_RECORD", payout_state="NOT_DUE", rider_total_cents=total, receivable_cents=total,
                       driver_receivable_cents=share)
            flag("NO_PAYMENT_RECORD")
            return row
        extras, extras_cost = pay.get("extras_cents", 0), pay.get("extras_card_cost_cents", 0)
        earnings = pay["quote"]["driver_payout_cents"] + extras
        rider_total = pay["amount_cents"] + extras + extras_cost
        row.update(extras_cents=extras, extras_card_cost_cents=extras_cost, rider_total_cents=rider_total)
        if pay.get("tip_cents"):
            row.update(tip_cents=pay["tip_cents"], tip_state="PAID_OUT" if pay.get("tip_payout_status") == "SIMULATED_PAID" else "PAYABLE")
        state = pay["state"]
        if state == "AUTHORIZED":
            row.update(payment_state="AUTHORIZED", payout_state="NOT_DUE", receivable_cents=rider_total, driver_receivable_cents=earnings)
            flag("NOT_CAPTURED")
        elif state == "VOIDED":
            row.update(payment_state="VOIDED", payout_state="NOT_DUE")
        elif state in ("CAPTURED", "REFUNDED"):
            row.update(payment_state=state, collected_in_app_cents=rider_total)
            if state == "REFUNDED":
                row.update(refunded_cents=pay.get("refunded_cents", rider_total), payout_state="REVERSED")
            else:
                row["driver_earned_cents"] = earnings
                if pay["payout_status"] == "SIMULATED_PAID":
                    row.update(payout_state="PAID_OUT", driver_paid_out_cents=earnings)
                else:
                    held = (refund_req or {}).get("status") == "REQUESTED"
                    row.update(payout_state="HELD" if held else "PAYABLE", driver_payable_cents=earnings)
                    if held:
                        flag("REFUND_REVIEW_PENDING")
            rid = r["id"]
            cap = journal.get("capture:" + rid)
            if not cap:
                flag("CAPTURE_ENTRY_MISSING")
            elif (_line(cap, "processor_clearing", "debit_cents") != pay["amount_cents"]
                  or _line(cap, "driver_payable:" + str(pay.get("driver")), "credit_cents") != pay["quote"]["driver_payout_cents"]):
                flag("CAPTURE_ENTRY_MISMATCH")
            if row["payout_state"] == "PAID_OUT" and earnings and "payout:" + rid not in journal:
                flag("PAYOUT_ENTRY_MISSING")
            if state == "REFUNDED" and "refund:" + rid not in journal:
                flag("REFUND_ENTRY_MISSING")
        else:
            row.update(payment_state="NO_PAYMENT_RECORD", payout_state="NOT_DUE")
        if pay.get("quote") != p and p:
            flag("QUOTE_CHANGED")
        if any(not _balanced(e) for k, e in journal.items() if e.get("ride_id") == r["id"]):
            flag("UNBALANCED_ENTRY")
        return row

    # Quick demo: collection on the ride, no payout step.
    row["source"] = "DEMO_COLLECTION"
    collection = p.get("collection") or "IN_APP"
    row["collection"] = collection
    x = r.get("extras") or {}
    extras = x.get("amount_cents", 0) if x.get("status") in ("DUE", "PAID", "DIRECT") else 0
    extras_cost = x.get("card_cost_cents", 0) if extras else 0
    rider_total = total + extras + extras_cost
    earnings = share + extras
    row.update(extras_cents=extras, extras_card_cost_cents=extras_cost, rider_total_cents=rider_total)
    tip = r.get("tip") or {}
    if tip.get("status") in ("PAID", "DIRECT"):
        row.update(tip_cents=tip.get("amount_cents", 0), tip_state="COLLECTED" if tip["status"] == "PAID" else "DIRECT")
    elif tip.get("status") == "DUE":
        row["tip_state"] = "DUE"
    status = r.get("collection_status")
    late = now is not None and r.get("completed_at") and now - dt(r["completed_at"]) > AGING
    if collection == "DIRECT":
        row["owed_to_coop_cents"] = p.get("owed_to_coop_cents", 0)
        row["payout_state"] = "DIRECT"
        if status == "COLLECTED":
            row.update(payment_state="DIRECT_CONFIRMED", collected_direct_cents=rider_total, driver_earned_cents=earnings)
        else:
            row.update(payment_state="DIRECT_UNCONFIRMED", receivable_cents=rider_total, driver_receivable_cents=earnings)
            if late:
                flag("DIRECT_UNCONFIRMED_AFTER_24H")
        return row
    if status == "PAID":
        row.update(payment_state="COLLECTED", collected_in_app_cents=rider_total, card_fee_cents=p.get("app_fee_cents", 0),
                   driver_earned_cents=earnings, payout_state="NOT_TRACKED", driver_paid_out_cents=None, driver_payable_cents=None)
    else:
        row.update(payment_state="REQUESTED" if status == "REQUESTED" else "DUE", receivable_cents=rider_total,
                   driver_receivable_cents=earnings, payout_state="NOT_DUE")
        if late:
            flag("UNPAID_AFTER_24H")
    return row


SUM_KEYS = ("fare_cents", "charges_cents", "extras_cents", "extras_card_cost_cents", "rider_total_cents", "tip_cents",
            "card_fee_cents", "collected_in_app_cents", "collected_direct_cents", "receivable_cents", "refunded_cents",
            "driver_earned_cents", "driver_receivable_cents", "driver_payable_cents", "driver_paid_out_cents", "owed_to_coop_cents")


def totals(rows):
    out = {}
    for k in SUM_KEYS:
        values = [row[k] for row in rows]
        # None means "not tracked" (demo payouts): the total is unknown if any row is, never a made-up zero.
        out[k] = None if any(v is None for v in values) else sum(values)
    out["rides"] = len(rows)
    return out


class FinanceReconcile:

    # ---------- the rows for a period ----------
    def _finance_rows(self, start, end):
        """Every completed ride with a completion day in [start, end], live first, then history; no ride twice."""
        signed_in = hasattr(self, "_payments")
        live = [r for r in self._requests.values() if r["status"] == "COMPLETED" and r.get("completed_at")
                and start <= local_day(r["completed_at"]) <= end]
        seen = {r["id"] for r in live}
        archive = self._archived()
        try:
            past = [r for r in archive.completed_between(start.isoformat(), end.isoformat()) if r["id"] not in seen]
            complete = True
        except Exception:      # history unreadable: say so; never a silent zero
            past, complete = [], False
        records = {}
        if signed_in:
            ids = [r["id"] for r in past]
            records = {b: dict(archive.entities_for(b, ids)) for b in ("_payments", "_refund_requests", "_journal")} if ids else {}
        payments = {**records.get("_payments", {}), **getattr(self, "_payments", {})}
        refunds = {**records.get("_refund_requests", {}), **getattr(self, "_refund_requests", {})}
        journal = {**records.get("_journal", {}), **getattr(self, "_journal", {})}
        now = self.clock()
        by_ride = {}
        if signed_in:
            for key, e in journal.items():
                by_ride.setdefault(e.get("ride_id"), {})[key] = e
        rows = [money_row(r, payments.get(r["id"]), refunds.get(r["id"]), by_ride.get(r["id"], {}), signed_in, now)
                for r in live + past]
        rows.sort(key=lambda x: (x["completed_at"], x["ride_id"]), reverse=True)
        return rows, complete

    def _finance_filter(self, rows, query):
        allowed = {"payment_state": PAYMENT_STATES, "payout_state": PAYOUT_STATES, "collection": ("IN_APP", "DIRECT")}
        for name, values in allowed.items():
            if query.get(name) and query[name] not in values:
                raise Problem(400, "Invalid " + name)
        q = (query.get("q") or "").strip().upper()
        if q and not re.fullmatch(r"RB-[0-9A-F]{8}", q):
            raise Problem(400, "Search by booking reference (RB-…)")
        driver = query.get("driver") or ""
        return [x for x in rows if all(not query.get(k) or x[k] == query[k] for k in allowed)
                and (not q or x["booking_ref"] == q) and (not driver or x["driver"] == driver)]

    # ---------- reports ----------
    def finance_summary(self, uid, query):
        self._finance_keys(query, {"from", "to"})
        start, end = period(query, self.clock())
        rows, complete = self._finance_rows(start, end)
        by_state = {}
        for x in rows:
            s = by_state.setdefault(x["payment_state"], {"rides": 0, "rider_total_cents": 0})
            s["rides"] += 1
            s["rider_total_cents"] += x["rider_total_cents"]
        payout = {}
        for x in rows:
            s = payout.setdefault(x["payout_state"], {"rides": 0})
            s["rides"] += 1
        open_ex = sum(1 for e in self._exceptions(rows) if e["status"] != "EXPLAINED")
        return {"currency": CURRENCY, "tz": TZ, "from": start.isoformat(), "to": end.isoformat(), "basis": "COMPLETED_DAY",
                "totals": totals(rows), "by_payment_state": by_state, "by_payout_state": payout,
                "source": "PAYMENT_RECORD" if hasattr(self, "_payments") else "DEMO_COLLECTION",
                "exceptions_open": open_ex, "finance_cases_open": self._finance_cases_open(),
                "complete": complete, "definitions": DEFINITIONS, "as_of": self.clock().isoformat(),
                "policy_version": POLICY_VERSION, "synthetic": True}

    def finance_rides(self, uid, query):
        self._finance_keys(query, {"from", "to", "payment_state", "payout_state", "collection", "driver", "q", "limit", "offset"})
        start, end = period(query, self.clock())
        limit, offset = page_args(query)
        rows, complete = self._finance_rows(start, end)
        rows = self._finance_filter(rows, query)
        return {"items": rows[offset:offset + limit], "total": len(rows), "totals": totals(rows), "offset": offset, "limit": limit,
                "from": start.isoformat(), "to": end.isoformat(), "currency": CURRENCY, "complete": complete, "as_of": self.clock().isoformat()}

    def finance_drivers(self, uid, query):
        self._finance_keys(query, {"from", "to"})
        start, end = period(query, self.clock())
        rows, complete = self._finance_rows(start, end)
        per = {}
        for x in rows:
            if x["driver"]:
                per.setdefault(x["driver"], []).append(x)
        items = [{"driver": d, **totals(rs), "unpaid_rides": sum(1 for x in rs if x["receivable_cents"])} for d, rs in sorted(per.items())]
        return {"items": items, "from": start.isoformat(), "to": end.isoformat(), "currency": CURRENCY, "complete": complete,
                "as_of": self.clock().isoformat()}

    def finance_export(self, uid, query):
        self._finance_keys(query, {"from", "to", "payment_state", "payout_state", "collection", "driver", "q"})
        start, end = period(query, self.clock())
        rows, complete = self._finance_rows(start, end)
        rows = self._finance_filter(rows, query)
        cols = ("booking_ref", "day", "collection", "payment_state", "payout_state", "currency", "fare_cents", "charges_cents",
                "extras_cents", "rider_total_cents", "tip_cents", "card_fee_cents", "collected_in_app_cents", "collected_direct_cents",
                "receivable_cents", "refunded_cents", "driver_earned_cents", "driver_payable_cents", "driver_paid_out_cents",
                "owed_to_coop_cents", "driver", "exceptions")
        # Scoped: references, days, states, cents and staff-visible ids only. No addresses, names or contact details.
        lines = [",".join(cols)] + [",".join(formula_safe(" ".join(x[c]) if c == "exceptions" else x[c]) for c in cols) for x in rows]
        return {"filename": f"rideguru-finance-{start.isoformat()}-to-{end.isoformat()}-test-data.csv", "rows": len(rows),
                "complete": complete, "csv": "\n".join(lines) + "\n"}

    # ---------- exceptions ----------
    def _exceptions(self, rows):
        out = []
        for x in rows:
            for code in x["exceptions"]:
                key = code + ":" + x["ride_id"]
                review = self._finance_reviews.get(key)
                out.append({"key": key, "code": code, "severity": EXCEPTIONS[code][0], "about": EXCEPTIONS[code][1],
                            "ride_id": x["ride_id"], "booking_ref": x["booking_ref"], "driver": x["driver"], "day": x["day"],
                            "payment_state": x["payment_state"], "payout_state": x["payout_state"],
                            "rider_total_cents": x["rider_total_cents"],
                            "status": REVIEWED[review["disposition"]] if review else "OPEN",
                            "review": deepcopy(review), "version": review["version"] if review else 0})
        out.sort(key=lambda e: (e["status"] == "EXPLAINED", e["severity"] != "HIGH", e["day"] or "", e["key"]))
        return out

    def finance_exceptions(self, uid, query):
        self._finance_keys(query, {"from", "to", "code", "status", "limit", "offset"})
        start, end = period(query, self.clock())
        limit, offset = page_args(query)
        if query.get("code") and query["code"] not in EXCEPTIONS:
            raise Problem(400, "Invalid code")
        if query.get("status") and query["status"] not in ("OPEN", "ACKNOWLEDGED", "EXPLAINED"):
            raise Problem(400, "Invalid status")
        rows, complete = self._finance_rows(start, end)
        items = [e for e in self._exceptions(rows) if (not query.get("code") or e["code"] == query["code"])
                 and (not query.get("status") or e["status"] == query["status"])]
        counts = {}
        for e in self._exceptions(rows):
            counts[e["status"]] = counts.get(e["status"], 0) + 1
        return {"items": items[offset:offset + limit], "total": len(items), "counts": counts, "offset": offset, "limit": limit,
                "from": start.isoformat(), "to": end.isoformat(), "complete": complete,
                "can_review": "finance.decide" in self.staff_caps(uid), "as_of": self.clock().isoformat()}

    def review_finance_exception(self, uid, code, rid, body):
        """Record what finance staff found. It never changes an amount, a state or the journal."""
        from .community_market import fields
        fields(body, ("request_id", "expected_version", "disposition", "reason", "note"))
        key = code + ":" + rid
        k, prior = self._once_staff(uid, key, "finance-review", body)
        if prior:
            return prior
        if code not in EXCEPTIONS:
            raise Problem(404, "Exception not found")
        r = self._requests.get(rid)
        if r is None or not r.get("completed_at"):
            raise Problem(404, "Exception not found")
        day = local_day(r["completed_at"])
        rows, _ = self._finance_rows(day, day)
        row = next((x for x in rows if x["ride_id"] == rid), None)
        if not row or code not in row["exceptions"]:
            raise Problem(409, "This exception has cleared; refresh")
        current = self._finance_reviews.get(key)
        if integer(body["expected_version"], 0, 1000000, "expected_version") != (current or {}).get("version", 0):
            raise Problem(409, "Exception changed; refresh")
        disposition = body["disposition"]
        if disposition not in DISPOSITIONS:
            raise Problem(400, "disposition is ACKNOWLEDGE or EXPLAIN")
        reason = body["reason"]
        if reason not in REVIEW_REASONS:
            raise Problem(400, "Invalid reason")
        note = body["note"]
        if note is not None and (not isinstance(note, str) or len(note.strip()) > 280):
            raise Problem(400, "A note is at most 280 characters")
        if disposition == "EXPLAIN" and reason == "LOOKING_INTO_IT":
            raise Problem(400, "Explain with what you found")
        from .case_queue import redact
        review = {"key": key, "code": code, "ride_id": rid, "disposition": disposition, "reason": reason,
                  "note": redact(note.strip()) if note else None, "by": uid, "at": self.clock().isoformat(),
                  "version": (current or {}).get("version", 0) + 1,
                  "evidence": {k: row[k] for k in ("payment_state", "payout_state", "rider_total_cents", "collected_in_app_cents",
                                                    "driver_payable_cents", "driver_paid_out_cents", "refunded_cents")}}
        self._finance_reviews[key] = review
        self._audit(uid, "finance.review", rid, before=(current or {}).get("disposition"), after=disposition, reason=reason)
        return self._done(k, body, deepcopy(review))

    # ---------- helpers ----------
    @staticmethod
    def _finance_keys(query, allowed):
        extra = sorted(set(query) - allowed)
        if extra:
            raise Problem(400, "Unknown filter: " + ", ".join(extra))

    def _finance_cases_open(self):
        return sum(1 for key, w in self._case_work.items() if w.get("escalation") == "FINANCE"
                   and (lambda c: c is not None and c["status"] not in ("RESOLVED", "WITHDRAWN"))(
                       getattr(self, "_support_cases", {}).get(key.split(":", 1)[1])))

    def money_overview(self):
        """The overview tiles: the last 30 Houston days, with the same rows as the Money section."""
        end = self.clock().astimezone(HOUSTON).date()
        start = end - timedelta(days=DEFAULT_DAYS - 1)
        rows, complete = self._finance_rows(start, end)
        t = totals(rows)
        in_app = [x for x in rows if x["collection"] == "IN_APP"]
        direct = [x for x in rows if x["collection"] == "DIRECT"]
        return {"from": start.isoformat(), "to": end.isoformat(), "tz": TZ, "currency": CURRENCY, "complete": complete,
                # Older keys, same meaning as before, now from the authoritative rows on both servers.
                "in_app_paid_cents": t["collected_in_app_cents"], "app_fees_cents": t["card_fee_cents"],
                "unpaid_in_app_rides": sum(1 for x in in_app if x["receivable_cents"]),
                "direct_collected_cents": t["collected_direct_cents"],
                "unconfirmed_direct_rides": sum(1 for x in direct if x["receivable_cents"]),
                "owed_to_coop_cents": t["owed_to_coop_cents"],
                "receivable_cents": t["receivable_cents"], "refunded_cents": t["refunded_cents"],
                "driver_payable_cents": t["driver_payable_cents"], "driver_paid_out_cents": t["driver_paid_out_cents"],
                "exceptions_open": sum(1 for e in self._exceptions(rows) if e["status"] != "EXPLAINED")}
