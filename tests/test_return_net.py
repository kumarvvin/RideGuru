# SPDX-License-Identifier: AGPL-3.0-only
"""#115: a return plan counts what the driver nets, priced exactly as the real bid."""
import unittest

from backend.community_market import breakdown
from tests import test_community_return as _base


class ReturnNet(_base.ReturnTests):
    def option(self, **changes):
        a = self.anchor()
        self.create("rider-b", "FROM_AIRPORT", 190)
        return a, self.plan(a, **changes)

    def test_55_in_app_at_iah_nets_51_95_and_matches_the_bid(self):
        a, p = self.option(hypothetical_driver_fare_cents=5500)
        x = next(o for o in p["options"] if o["certainty"] == "HYPOTHETICAL_FARE")
        self.assertEqual((x["projected_driver_fare_cents"], x["app_fee_cents"], x["projected_driver_payout_cents"], x["collection"]),
                         (5500, 305, 5195, "IN_APP"))
        bid = self.bid("driver-a", {"invitation_id": x["invitation_id"]}, x["projected_driver_fare_cents"])
        self.assertEqual(bid["pricing"]["driver_payout_cents"], x["projected_driver_payout_cents"])   # preview == actual
        after = next(o for o in self.plan(a)["options"] if o.get("invitation_id") == x["invitation_id"])
        self.assertEqual((after["certainty"], after["projected_driver_payout_cents"]), ("OWN_OFFER_PENDING", 5195))

    def test_direct_pay_keeps_the_whole_fare(self):
        self.market._driver_collect = lambda driver: "DIRECT"
        _, p = self.option(hypothetical_driver_fare_cents=5500)
        x = next(o for o in p["options"] if o["certainty"] == "HYPOTHETICAL_FARE")
        self.assertEqual((x["projected_driver_payout_cents"], x["app_fee_cents"], x["collection"]), (5500, 0, "DIRECT"))

    def test_the_fee_can_tip_a_wait_below_the_drivers_minimum(self):
        a, p = self.option(hypothetical_driver_fare_cents=5500)
        x = next(o for o in p["options"] if o["certainty"] == "HYPOTHETICAL_FARE")
        self.assertEqual(p["decision"], "CONSIDER_RETURN_OFFER")
        # Ask for exactly what the fare would add before the fee: with the fee taken it falls short.
        gross_gain = x["incremental_value_cents"] + x["app_fee_cents"]
        self.assertEqual(self.plan(a, hypothetical_driver_fare_cents=5500, min_incremental_value_cents=gross_gain)["decision"], "LEAVE_IF_NO_MATCH")
        self.assertEqual(self.plan(a, hypothetical_driver_fare_cents=5500, min_incremental_value_cents=x["incremental_value_cents"])["decision"],
                         "CONSIDER_RETURN_OFFER")

    def test_preview_uses_the_bid_formula(self):
        _, p = self.option(hypothetical_driver_fare_cents=9000)
        x = next(o for o in p["options"] if o["certainty"] == "HYPOTHETICAL_FARE")
        self.assertEqual(x["projected_driver_payout_cents"], breakdown(9000, "IAH", None, "IN_APP")["driver_payout_cents"])


for _name in [n for n in dir(_base.ReturnTests) if n.startswith("test_")]:
    setattr(ReturnNet, _name, None)   # those run in test_community_return


if __name__ == "__main__":
    unittest.main()
