# SPDX-License-Identifier: AGPL-3.0-only
"""#136 finance reconciliation: one money row per completed ride, the same on every staff view and in line with
the driver's statement and wallet; states never fabricated; periods by Houston day; exceptions reviewed without
changing money; CSV safe for spreadsheets. Synthetic data only."""
import unittest
from datetime import timedelta

from backend.app import Problem
from backend.community_market import DEMO_ACTORS
from backend.finance_reconcile import formula_safe, money_row
from tests import test_community_pilot as _base
from tests.test_payment_choice import PaymentChoice

A = DEMO_ACTORS.__getitem__


class DemoReconcile(PaymentChoice):
    def staff(self, path, who="staff-treasurer"):
        return self.market.dispatch("GET", path, A(who), {})[1]

    def done_ride(self, **kw):
        rid = self.book(**kw)
        self.assign(rid)
        self.start(rid)
        self.complete(rid)
        return rid

    def row(self, rid):
        return next(x for x in self.staff("/admin/finance/rides?limit=100")["items"] if x["ride_id"] == rid)

    def test_completed_unpaid_is_receivable_then_collected_exactly_once(self):
        rid = self.done_ride()
        r = self.row(rid)
        self.assertEqual((r["payment_state"], r["payout_state"]), ("DUE", "NOT_DUE"))
        self.assertEqual((r["collected_in_app_cents"], r["driver_earned_cents"], r["driver_paid_out_cents"]), (0, 0, 0))
        self.assertEqual(r["receivable_cents"], r["rider_total_cents"])
        statement = self.call("driver-a", "/driver/statement/week")
        self.assertEqual((statement["paid_trips"], statement["net_before_car_costs_cents"]), (0, 0))
        self.assertEqual(r["driver_receivable_cents"], statement["receivable_cents"], "admin and driver agree on what's owed")
        money = self.staff("/admin/overview")["money"]
        self.assertEqual((money["in_app_paid_cents"], money["unpaid_in_app_rides"], money["receivable_cents"]), (0, 1, r["rider_total_cents"]))
        self.assertNotIn("payout_cents", self.staff("/admin/people")["drivers"][0], "no unlabeled 'payout' for unpaid work")

        body = {"request_id": "pay-once-0001"}
        self.call("rider-a", f"/requests/{rid}/pay", dict(body))
        self.call("rider-a", f"/requests/{rid}/pay", dict(body))          # a replay
        r = self.row(rid)
        self.assertEqual((r["payment_state"], r["payout_state"]), ("COLLECTED", "NOT_TRACKED"))
        self.assertEqual((r["collected_in_app_cents"], r["receivable_cents"]), (r["rider_total_cents"], 0))
        self.assertEqual(r["driver_earned_cents"], self.call("driver-a", "/driver/statement/week")["fares_cents"] - r["card_fee_cents"])
        self.assertIsNone(r["driver_paid_out_cents"], "the demo has no payout step: unknown, not zero and not paid")
        t = self.staff("/admin/finance/summary")["totals"]
        self.assertEqual((t["collected_in_app_cents"], t["rides"], t["driver_paid_out_cents"]), (r["rider_total_cents"], 1, None))
        self.assertEqual(self.staff("/admin/overview")["money"]["in_app_paid_cents"], r["rider_total_cents"])

    def test_direct_pay_unconfirmed_then_confirmed_owes_the_coop(self):
        self.settle("driver-a", "DIRECT")
        rid = self.book()
        self.assign(rid)
        self.start(rid)
        self.complete(rid)
        r = self.row(rid)
        self.assertEqual((r["collection"], r["payment_state"], r["payout_state"]), ("DIRECT", "DIRECT_UNCONFIRMED", "DIRECT"))
        self.assertEqual((r["collected_direct_cents"], r["receivable_cents"]), (0, r["rider_total_cents"]))
        self.call("driver-a", f"/requests/{rid}/collected", {"method": "CASH", "moment": "DROPOFF"})
        r = self.row(rid)
        self.assertEqual((r["payment_state"], r["collected_direct_cents"], r["receivable_cents"]), ("DIRECT_CONFIRMED", r["rider_total_cents"], 0))
        self.assertGreater(r["owed_to_coop_cents"], 0)
        self.assertEqual(self.staff("/admin/overview")["money"]["owed_to_coop_cents"], r["owed_to_coop_cents"])

    def test_houston_day_decides_the_period(self):
        rid = self.book(hours=10)          # pickup 22:00 UTC Dec 19; done 23:00 UTC = 17:00 Houston Dec 19
        self.assign(rid)
        self.start(rid)
        self.now += timedelta(hours=5, minutes=30)    # done 04:30 UTC Dec 20 = 22:30 Houston Dec 19
        self.call("driver-a", f"/requests/{rid}/complete", {"expected_version": self.ride(rid)["version"]})
        self.assertEqual(self.row(rid)["day"], "2026-12-19")
        self.assertEqual(self.staff("/admin/finance/summary?from=2026-12-19&to=2026-12-19")["totals"]["rides"], 1)
        self.assertEqual(self.staff("/admin/finance/summary?from=2026-12-20&to=2026-12-20")["totals"]["rides"], 0)

    def test_bad_periods_and_filters_are_refused(self):
        for q in ("from=2026-12-10&to=2026-12-01", "from=2025-01-01&to=2026-12-01", "from=12/01/2026", "colour=red",
                  "payment_state=LOST", "limit=500", "q=hello"):
            with self.assertRaises(Problem) as err:
                self.staff("/admin/finance/rides?" + q)
            self.assertEqual(err.exception.status, 400, q)

    def test_only_finance_roles_see_money_and_only_decide_roles_review(self):
        for who in ("staff-support", "staff-safety", "staff-ops", "staff-membership", "staff-new", "rider-a", "driver-a"):
            with self.assertRaises(Problem) as err:
                self.staff("/admin/finance/summary", who)
            self.assertIn(err.exception.status, (403, 404), who)
        self.staff("/admin/finance/summary", "staff-auditor")
        self.staff("/admin/finance/summary", "staff-admin")

    def test_late_unpaid_fare_is_an_exception_reviewed_without_changing_money(self):
        rid = self.done_ride()
        self.assertEqual(self.staff("/admin/finance/exceptions")["total"], 0, "not late yet")
        self.now += timedelta(hours=25)
        ex = self.staff("/admin/finance/exceptions")
        [e] = ex["items"]
        self.assertEqual((e["code"], e["status"], e["ride_id"], ex["can_review"]), ("UNPAID_AFTER_24H", "OPEN", rid, True))
        before = self.staff("/admin/finance/summary")["totals"]
        path = f"/admin/finance/exceptions/UNPAID_AFTER_24H/{rid}/review"
        body = {"request_id": "fin-review-0001", "expected_version": 0, "disposition": "ACKNOWLEDGE", "reason": "FOLLOW_UP_RIDER",
                "note": "Rider asked, phone 713 555 0100"}
        with self.assertRaises(Problem) as err:
            self.market.dispatch("POST", path, A("staff-auditor"), dict(body))
        self.assertEqual(err.exception.status, 403)
        first = self.market.dispatch("POST", path, A("staff-treasurer"), dict(body))[1]
        again = self.market.dispatch("POST", path, A("staff-treasurer"), dict(body))[1]
        self.assertEqual((first, first["note"]), (again, "Rider asked, phone [removed]"))
        for bad in ({**body, "request_id": "fin-review-0002"},                                              # stale version
                    {**body, "request_id": "fin-review-0003", "expected_version": 1, "disposition": "EXPLAIN", "reason": "LOOKING_INTO_IT"},
                    {**body, "request_id": "fin-review-0004", "expected_version": 1, "disposition": "DELETE"}):
            with self.assertRaises(Problem):
                self.market.dispatch("POST", path, A("staff-treasurer"), bad)
        self.assertEqual(self.staff("/admin/finance/exceptions")["items"][0]["status"], "ACKNOWLEDGED")
        self.assertEqual(self.staff("/admin/finance/summary")["totals"], before, "a review never changes an amount")
        log = self.staff("/admin/audit-log?action=finance.review", "staff-auditor")
        self.assertEqual((log["total"], log["items"][0]["reason"], log["items"][0]["after"]), (1, "FOLLOW_UP_RIDER", "ACKNOWLEDGE"))
        self.call("rider-a", f"/requests/{rid}/pay", {})
        self.assertEqual(self.staff("/admin/finance/exceptions")["total"], 0, "paid: the exception clears")
        with self.assertRaises(Problem) as err:
            self.market.dispatch("POST", path, A("staff-treasurer"), {**body, "request_id": "fin-review-0005", "expected_version": 1})
        self.assertEqual(err.exception.status, 409)

    def test_reports_change_nothing(self):
        self.done_ride()
        self.now += timedelta(hours=25)
        events, audit = len(self.market._events), len(self.market._staff_audit)
        for path in ("summary", "rides", "drivers", "exceptions", "export"):
            self.staff("/admin/finance/" + path)
        self.assertEqual((len(self.market._events), len(self.market._staff_audit), self.market._finance_reviews), (events, audit, {}))

    def test_csv_is_scoped_and_formula_safe(self):
        rid = self.done_ride()
        out = self.staff("/admin/finance/export")
        lines = out["csv"].strip().split("\n")
        self.assertEqual((out["rows"], len(lines)), (1, 2))
        self.assertTrue(lines[0].startswith("booking_ref,day,collection,payment_state"))
        self.assertIn("RB-" + rid[:8].upper(), lines[1])
        label = (self.ride(rid).get("pickup_point") or {}).get("label") or "@@none"
        self.assertNotIn(label, out["csv"])
        self.assertTrue(out["filename"].endswith("-test-data.csv"))
        for value, safe in (("=1+1", "'=1+1"), ("+44", "'+44"), ("-3", "'-3"), ("@SUM(A1)", "'@SUM(A1)"), ('a,"b"', '"a,""b"""'),
                            (-3, "-3"), (None, ""), ("plain", "plain")):
            self.assertEqual(formula_safe(value), safe, value)

    def test_unknown_states_are_never_fabricated(self):
        r = {"id": "0" * 8 + "-0000-4000-8000-000000000000", "driver": "driver-a", "passenger": "rider-a", "status": "COMPLETED",
             "completed_at": "2026-12-19T18:00:00+00:00", "locked_pricing": {"driver_fare_cents": 7000, "driver_payout_cents": 7000, "total_cents": 7600}}
        row = money_row(r, None, None, {}, signed_in=True)
        self.assertEqual((row["payment_state"], row["exceptions"], row["collected_in_app_cents"]), ("NO_PAYMENT_RECORD", ["NO_PAYMENT_RECORD"], 0))


class PilotReconcile(_base.PilotTests):
    def rows(self):
        return {x["ride_id"]: x for x in self.get("review-test", "/admin/finance/rides?limit=100")["items"]}

    def test_capture_payout_and_tip_match_the_wallet_and_journal(self):
        r = self.assigned()
        self.post("rider-test", f"/requests/{r['id']}/tip", {"request_id": self.token(), "expected_version": self.current(r)["version"], "amount_cents": 1000})
        self.complete(r)
        x = self.rows()[r["id"]]
        pay = self.payinfo(r)
        self.assertEqual((x["source"], x["payment_state"], x["payout_state"]), ("PAYMENT_RECORD", "CAPTURED", "PAYABLE"))
        self.assertEqual((x["collected_in_app_cents"], x["tip_cents"], x["exceptions"]), (pay["amount_cents"], 1000, []))
        w = self.get("driver-test", "/wallet")
        self.assertEqual(x["driver_payable_cents"], w["available_cents"])
        self.post("review-test", f"/finance/{r['id']}/payout", {"request_id": self.token(), "decision": "PAY_TEST"})
        x = self.rows()[r["id"]]
        w = self.get("driver-test", "/wallet")
        self.assertEqual((x["payout_state"], x["driver_payable_cents"], x["driver_paid_out_cents"], x["tip_state"]),
                         ("PAID_OUT", 0, w["simulated_paid_cents"], "PAID_OUT"))
        self.assertEqual(self.get("review-test", "/admin/overview")["money"]["driver_paid_out_cents"], w["simulated_paid_cents"])

    def test_refund_request_holds_then_refund_reverses(self):
        r = self.assigned()
        self.complete(r)
        self.post("rider-test", f"/requests/{r['id']}/refund-request", {"request_id": self.token(), "reason": "FARE_DISPUTE"}, 201)
        x = self.rows()[r["id"]]
        self.assertEqual((x["payout_state"], x["exceptions"]), ("HELD", ["REFUND_REVIEW_PENDING"]))
        self.post("review-test", f"/finance/{r['id']}/refund", {"request_id": self.token(), "decision": "REFUND_TEST"})
        x = self.rows()[r["id"]]
        self.assertEqual((x["payment_state"], x["payout_state"], x["refunded_cents"], x["driver_payable_cents"], x["exceptions"]),
                         ("REFUNDED", "REVERSED", x["collected_in_app_cents"], 0, []))

    def test_missing_or_changed_journal_entries_are_exceptions(self):
        r = self.assigned()
        self.complete(r)
        entry = self.market._cache.m._journal["capture:" + r["id"]] if getattr(self.market, "_cache", None) else None
        self.assertIsNotNone(entry)
        entry["lines"][0]["debit_cents"] += 1               # simulated corruption: no longer matches or balances
        codes = self.rows()[r["id"]]["exceptions"]
        self.assertIn("CAPTURE_ENTRY_MISMATCH", codes)
        self.assertIn("UNBALANCED_ENTRY", codes)
        del self.market._cache.m._journal["capture:" + r["id"]]
        self.assertIn("CAPTURE_ENTRY_MISSING", self.rows()[r["id"]]["exceptions"])

    def test_archive_and_restart_count_each_ride_once(self):
        r = self.assigned()
        self.complete(r)
        self.post("review-test", f"/finance/{r['id']}/payout", {"request_id": self.token(), "decision": "PAY_TEST"})
        day = self.rows()[r["id"]]["day"]
        q = f"/admin/finance/summary?from={day}&to={day}"
        before = self.get("review-test", q)["totals"]
        self.now += timedelta(hours=60)
        self.assertGreaterEqual(self.market.archive_now(), 1)
        self.market = self.reopen()
        self.login("review-test")
        after = self.get("review-test", q)
        self.assertEqual((after["totals"], after["complete"]), (before, True))
        log = self.get("review-test", "/admin/audit-log?target=" + r["id"])
        self.assertGreaterEqual(log["total"], 1, "the staff audit log stays live; it no longer pins the ride")
        self.get("review-test", f"/admin/rides/{r['id']}")     # opening it brings it back to the working set
        self.assertEqual(self.get("review-test", q)["totals"], before, "live and history never both counted")
        self.assertEqual(self.rows()[r["id"]]["exceptions"], [], "the journal moved with the ride")


for _name in [n for n in dir(_base.PilotTests) if n.startswith("test_")]:
    setattr(PilotReconcile, _name, None)


if __name__ == "__main__":
    unittest.main()
