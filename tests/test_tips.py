# SPDX-License-Identifier: AGPL-3.0-only
"""Tipping the driver (issue #88): during the ride or once afterwards, all of it to the driver."""
import unittest
from datetime import timedelta

from backend.app import Problem
from tests.test_community_pilot import PilotTests
from tests.test_payment_choice import PaymentChoice


class DemoTips(PaymentChoice):
    def tip(self, rid, cents, rider="rider-a"):
        return self.call(rider, f"/requests/{rid}/tip", {"amount_cents": cents, "expected_version": self.ride(rid, rider)["version"]})

    def bad(self, status, fn):
        with self.assertRaises(Problem) as err:
            fn()
        self.assertEqual(err.exception.status, status, err.exception)

    def test_no_tip_before_driver_assigned(self):
        rid = self.book()
        self.bad(409, lambda: self.tip(rid, 500))

    def test_change_and_remove_during_ride_then_paid_in_app(self):
        rid = self.book()
        self.assign(rid)
        self.bad(400, lambda: self.tip(rid, 0))  # nothing to remove yet
        self.assertEqual(self.tip(rid, 500)["tip"]["amount_cents"], 500)
        self.start(rid)
        tip = self.tip(rid, 900)["tip"]
        self.assertEqual((tip["amount_cents"], tip["card_cost_cents"], tip["total_cents"], tip["status"]), (900, 45, 945, "PLANNED"))
        self.assertIsNone(self.tip(rid, 0).get("tip"))
        self.tip(rid, 1000)
        self.complete(rid)
        self.assertEqual(self.ride(rid)["tip"]["status"], "DUE")
        self.call("driver-a", f"/requests/{rid}/request-payment", {})
        self.call("rider-a", f"/requests/{rid}/pay", {})
        self.assertEqual(self.ride(rid)["tip"]["status"], "PAID")
        c = self.call("driver-a", "/collections")
        self.assertEqual((c["tips_in_app_cents"], c["tips_direct_cents"], c["tipped_rides"]), (1000, 0, 1))

    def test_once_after_completion_and_within_a_day(self):
        rid = self.book()
        self.assign(rid)
        self.start(rid)
        self.complete(rid)
        self.bad(400, lambda: self.tip(rid, 0))
        self.bad(400, lambda: self.tip(rid, -5))
        self.bad(400, lambda: self.tip(rid, 20_001))
        self.assertEqual(self.tip(rid, 700)["tip"]["amount_cents"], 700)
        self.bad(409, lambda: self.tip(rid, 800))
        other = self.book(hours=5)
        self.assign(other)
        self.start(other)
        self.complete(other)
        self.now += timedelta(hours=25)
        self.bad(409, lambda: self.tip(other, 500))

    def test_only_the_rider_tips(self):
        rid = self.book()
        self.assign(rid)
        body = {"amount_cents": 500, "expected_version": self.ride(rid)["version"]}
        with self.assertRaises(Problem):
            self.call("rider-b", f"/requests/{rid}/tip", dict(body))
        with self.assertRaises(Problem):
            self.call("driver-a", f"/requests/{rid}/tip", dict(body))

    def test_direct_rides_tip_the_driver_directly_no_card_cost(self):
        self.settle("driver-a", "DIRECT")
        rid = self.book()
        self.assign(rid)
        tip = self.tip(rid, 600)["tip"]
        self.assertEqual((tip["method"], tip["card_cost_cents"], tip["total_cents"]), ("DIRECT", 0, 600))
        self.start(rid)
        self.complete(rid)
        self.assertEqual(self.ride(rid)["tip"]["status"], "DIRECT")
        c = self.call("driver-a", "/collections")
        self.assertEqual((c["tips_direct_cents"], c["tips_in_app_cents"], c["tipped_rides"]), (600, 0, 1))

    def test_same_request_id_is_replayed_not_doubled(self):
        rid = self.book()
        self.assign(rid)
        body = {"request_id": "tip-replay-1", "amount_cents": 500, "expected_version": self.ride(rid)["version"]}
        first = self.call("rider-a", f"/requests/{rid}/tip", dict(body))
        self.assertEqual(self.call("rider-a", f"/requests/{rid}/tip", dict(body)), first)
        self.assertEqual(sum(1 for e in self.market._events if e["type"] == "TIP_ADDED"), 1)


class PilotTipTests(PilotTests):
    def tip(self, r, cents, expected=200):
        return self.post("rider-test", f"/requests/{r['id']}/tip",
                         {"request_id": self.token(), "expected_version": self.current(r)["version"], "amount_cents": cents}, expected)

    def test_tip_during_ride_captured_with_fare_and_paid_out(self):
        r = self.assigned()
        tip = self.tip(r, 1000)["tip"]
        self.assertEqual((tip["card_cost_cents"], tip["total_cents"]), (29, 1029))
        self.complete(r)
        p = self.payinfo(r)
        self.assertEqual((p["tip_cents"], p["receipt"]["tip_cents"], p["receipt"]["total_with_tip_cents"]),
                         (1000, 1000, p["receipt"]["paid_cents"] + 1029))
        self.assertEqual(self.current(r)["tip"]["status"], "PAID")
        w = self.get("driver-test", "/wallet")
        self.assertEqual((w["available_cents"], w["tips_available_cents"]), (7500, 1000))
        self.post("review-test", f"/finance/{r['id']}/payout", {"request_id": self.token(), "decision": "PAY_TEST"})
        w = self.get("driver-test", "/wallet")
        self.assertEqual((w["simulated_paid_cents"], w["tips_paid_cents"], w["tips_available_cents"]), (7500, 1000, 0))
        journal = self.get("review-test", "/finance-journal")
        self.assertEqual([j["kind"] for j in journal], ["CAPTURE", "TIP_CAPTURE", "PAYOUT", "TIP_PAYOUT"])
        self.assert_balanced(journal)

    def test_tip_after_payout_is_paid_out_on_its_own_and_survives_restart(self):
        r = self.assigned()
        self.complete(r)
        self.post("review-test", f"/finance/{r['id']}/payout", {"request_id": self.token(), "decision": "PAY_TEST"})
        self.tip(r, 500)
        self.market = self.reopen()
        self.bad(409, lambda: self.tip(r, 500))  # once after the ride
        self.assertEqual(self.current(r)["tip"]["status"], "PAID")
        self.post("review-test", f"/finance/{r['id']}/payout", {"request_id": self.token(), "decision": "PAY_TEST"})
        self.bad(409, lambda: self.post("review-test", f"/finance/{r['id']}/payout", {"request_id": self.token(), "decision": "PAY_TEST"}))
        journal = self.get("review-test", "/finance-journal")
        self.assertEqual([j["kind"] for j in journal], ["CAPTURE", "PAYOUT", "TIP_CAPTURE", "TIP_PAYOUT"])
        self.assert_balanced(journal)

    def test_fare_refund_keeps_the_tip(self):
        r = self.assigned()
        self.tip(r, 800)
        self.complete(r)
        self.post("rider-test", f"/requests/{r['id']}/refund-request", {"request_id": self.token(), "reason": "SERVICE_ISSUE"}, 201)
        self.post("review-test", f"/finance/{r['id']}/refund", {"request_id": self.token(), "decision": "REFUND_TEST"})
        w = self.get("driver-test", "/wallet")
        self.assertEqual((w["available_cents"], w["tips_available_cents"]), (0, 800))
        self.post("review-test", f"/finance/{r['id']}/payout", {"request_id": self.token(), "decision": "PAY_TEST"})
        self.assertEqual(self.get("driver-test", "/wallet")["tips_paid_cents"], 800)
        self.assert_balanced(self.get("review-test", "/finance-journal"))

    def test_driver_cannot_tip(self):
        r = self.assigned()
        with self.assertRaises(Problem):
            self.result("driver-test", "POST", f"/requests/{r['id']}/tip",
                        {"request_id": self.token(), "expected_version": self.current(r)["version"], "amount_cents": 500})


# The base classes run their own tests already; only the tip tests run here.
for cls in (DemoTips, PilotTipTests):
    for name in [n for n in dir(cls) if n.startswith("test_") and n not in cls.__dict__]:
        setattr(cls, name, None)
del PaymentChoice, PilotTests, cls, name

if __name__ == "__main__":
    unittest.main()
