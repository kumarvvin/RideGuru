# SPDX-License-Identifier: AGPL-3.0-only
"""#95: waiting charge and tolls, itemised and passed to the driver at cost."""
import unittest
from datetime import timedelta

from tests import test_community_pilot as _base


class RideExtrasTests(_base.PilotTests):
    def drive(self, r, wait_min=0, tolls=None, approve=None):
        self.now += timedelta(hours=1)                       # past the booked pickup time
        self.action(r, "driver-test", "driver-stage", stage="EN_ROUTE")
        self.action(r, "driver-test", "driver-stage", stage="ARRIVED")
        self.now += timedelta(minutes=wait_min)
        pin = self.action(r, "rider-test", "issue-pin", identity_matched=True)["pin"]
        self.action(r, "driver-test", "start", pin=pin)
        if tolls is not None:
            self.action(r, "driver-test", "tolls", amount_cents=tolls)
            if approve is not None:
                self.action(r, "rider-test", "tolls/answer", accept=approve)
        self.now += timedelta(minutes=10)
        self.action(r, "driver-test", "complete")
        return self.current(r)

    def test_rules_are_published(self):
        rules = self.get("rider-test", "/ride-extras")
        self.assertEqual((rules["free_wait_min"], rules["wait_cents_per_min"], rules["tolls_need_rider_approval"]), (5, 35, True))

    def test_no_wait_no_tolls_changes_nothing(self):
        r = self.assigned()
        done = self.drive(r)
        self.assertNotIn("extras", done)
        self.assertNotIn("extras_cents", self.payinfo(r))

    def test_waiting_past_free_minutes_and_approved_tolls_are_charged_and_paid_to_driver(self):
        r = self.assigned()
        done = self.drive(r, wait_min=9, tolls=725, approve=True)
        x = done["extras"]
        self.assertEqual((x["waiting"]["minutes"], x["waiting"]["charged_minutes"], x["waiting"]["cents"]), (9, 4, 140))
        self.assertEqual((x["tolls"]["status"], x["tolls"]["cents"]), ("APPROVED", 725))
        self.assertEqual(x["amount_cents"], 865)
        self.assertEqual(x["status"], "PAID")
        pay = self.payinfo(r)
        self.assertEqual(pay["extras_cents"], 865)
        self.assertEqual(pay["receipt"]["extras_cents"], 865)
        self.assertEqual(pay["receipt"]["paid_cents"], pay["amount_cents"] + 865 + x["card_cost_cents"])
        wallet = self.get("driver-test", "/wallet")
        ride = next(w for w in wallet["rides"] if w["ride_id"] == r["id"])
        self.assertEqual(ride["driver_earnings_cents"], pay["quote"]["driver_payout_cents"] + 865)

    def test_declined_or_unanswered_tolls_are_never_charged(self):
        r = self.assigned()
        done = self.drive(r, wait_min=2, tolls=500, approve=False)
        self.assertEqual(done["extras"]["tolls"]["status"], "DECLINED")
        self.assertEqual(done["extras"]["amount_cents"], 0)                # 2 minutes: inside the free wait

    def test_unanswered_tolls_are_not_charged(self):
        done2 = self.drive(self.assigned(), tolls=500)
        self.assertEqual(done2["extras"]["tolls"]["status"], "NOT_ANSWERED")
        self.assertEqual(done2["extras"]["amount_cents"], 0)

    def test_refusals(self):
        r = self.assigned()
        self.bad(409, lambda: self.action(r, "driver-test", "tolls", amount_cents=500))   # not started
        self.now += timedelta(hours=1)
        self.action(r, "driver-test", "driver-stage", stage="EN_ROUTE")
        self.action(r, "driver-test", "driver-stage", stage="ARRIVED")
        pin = self.action(r, "rider-test", "issue-pin", identity_matched=True)["pin"]
        self.action(r, "driver-test", "start", pin=pin)
        self.bad(400, lambda: self.action(r, "driver-test", "tolls", amount_cents=999999))
        self.bad(404, lambda: self.action(r, "rider-test", "tolls", amount_cents=500))     # riders don't report
        self.bad(409, lambda: self.action(r, "rider-test", "tolls/answer", accept=True))   # nothing waiting
        self.action(r, "driver-test", "tolls", amount_cents=300)
        self.bad(404, lambda: self.action(r, "driver-test", "tolls/answer", accept=True))  # drivers don't approve

    def test_full_refund_gives_back_extras(self):
        r = self.assigned()
        self.drive(r, wait_min=10)
        pay = self.payinfo(r)
        self.post("rider-test", f"/requests/{r['id']}/refund-request", {"request_id": self.token(), "reason": "SERVICE_ISSUE"}, 201)
        self.post("review-test", f"/finance/{r['id']}/refund", {"request_id": self.token(), "decision": "REFUND_TEST"})
        after = self.payinfo(r)
        self.assertEqual(after["state"], "REFUNDED")
        self.assertEqual(after["refunded_cents"], pay["amount_cents"] + pay["extras_cents"] + pay["extras_card_cost_cents"])



for _name in [n for n in dir(_base.PilotTests) if n.startswith("test_")]:
    setattr(RideExtrasTests, _name, None)

if __name__ == "__main__":
    unittest.main()
