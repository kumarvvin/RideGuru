# SPDX-License-Identifier: AGPL-3.0-only
"""Tips: the rider thanks the driver, and the driver gets all of it (issue #88).

Same rules as Namma Yatri (SharedLogic/RiderPayment/Purpose/Tip.hs at 87bcfd5),
written for RideGuru:

- While the ride is assigned or under way the rider can add, change or remove
  (amount 0) a tip. Nothing is collected yet.
- After the ride the rider can add a tip once, within TIP_WINDOW of the drop-off.
  It can't be changed after that.
- No co-op fee and no commission on a tip: the driver gets the whole amount.
  When the tip is paid in the app, the card cost is shown and added to what the
  rider pays, so the driver isn't short. On direct-pay rides (cash, Zelle...) the
  tip is recorded and the driver collects it, with no card cost.
- Quick demo: an in-app tip is paid with the fare (or at once if the fare is
  already paid). Signed-in pilot: the tip gets its own balanced journal entry
  after the fare is captured, shows on the receipt and wallet, and is paid out
  with the driver's next payout. A fare refund doesn't refund the tip; the rider
  asks support for that.

Money is simulated: nothing is charged.
"""
from copy import deepcopy
from datetime import timedelta

from .app import Problem, dt
from .community_market import APP_FEE_PERCENT, integer

TIP_POLICY = "rideguru-tips-v1"
MAX_TIP_CENTS = 20_000             # $200 per ride
TIP_WINDOW = timedelta(hours=24)   # after drop-off
EDITABLE = ("ASSIGNED", "IN_PROGRESS")


class Tips:
    def _tip_card_cost(self, cents, ride):
        """Card cost added for the rider on an in-app tip (quick demo: the app's in-app fee)."""
        if (ride.get("locked_pricing") or {}).get("collection") == "DIRECT":
            return 0
        return (cents * APP_FEE_PERCENT + 99) // 100

    def _tip_method(self, ride):
        return "DIRECT" if (ride.get("locked_pricing") or {}).get("collection") == "DIRECT" else "IN_APP"

    def add_tip(self, uid, rid, body):
        """POST /requests/{id}/tip {request_id, expected_version, amount_cents}."""
        def operation(r):
            if r["passenger"] != uid:
                raise Problem(404, "Ride not found")
            amount = integer(body["amount_cents"], 0, MAX_TIP_CENTS, "amount_cents")
            now = self.clock()
            current = r.get("tip")
            if r["status"] in EDITABLE:
                if amount == 0 and not current:
                    raise Problem(400, "Choose a tip amount")
            elif r["status"] == "COMPLETED":
                if current and current["status"] != "PLANNED":
                    raise Problem(409, "You've already tipped for this ride")
                if not r.get("completed_at") or now - dt(r["completed_at"]) > TIP_WINDOW:
                    raise Problem(409, "Tips can be added up to 24 hours after the ride")
                if amount == 0:
                    raise Problem(400, "Choose a tip amount")
            else:
                raise Problem(409, "You can tip once your driver is on the way")
            if amount == 0:
                r.pop("tip", None)
                kind = "TIP_REMOVED"
            else:
                cost = self._tip_card_cost(amount, r)
                r["tip"] = {"amount_cents": amount, "card_cost_cents": cost, "total_cents": amount + cost,
                            "method": self._tip_method(r), "status": "PLANNED",
                            "added_at": (current or {}).get("added_at", now.isoformat()), "changed_at": now.isoformat(),
                            "policy_version": TIP_POLICY, "synthetic": True}
                kind = "TIP_CHANGED" if current else "TIP_ADDED"
                self._settle_tip(r)
            r["version"] += 1
            self._event(kind, rid, uid)
            return {**self._receipt(r), "tip": deepcopy(r.get("tip"))}
        return self._mutate(uid, rid, "tip", body, ("amount_cents",), operation)

    def _settle_tip(self, r):
        """Once the ride is done: direct tips are the driver's to collect; in-app tips are paid
        with the fare, or at once if the fare is already paid."""
        tip = r.get("tip")
        if not tip or r["status"] != "COMPLETED" or tip["status"] in ("PAID", "DIRECT"):
            return
        if tip["method"] == "DIRECT":
            tip["status"] = "DIRECT"
        elif r.get("collection_status") == "PAID":
            tip.update(status="PAID", paid_at=self.clock().isoformat())
        else:
            tip["status"] = "DUE"

    def _tips_for(self, rides):
        paid = [r["tip"] for r in rides if (r.get("tip") or {}).get("status") == "PAID"]
        direct = [r["tip"] for r in rides if (r.get("tip") or {}).get("status") == "DIRECT"]
        return {"tips_in_app_cents": sum(t["amount_cents"] for t in paid),
                "tips_direct_cents": sum(t["amount_cents"] for t in direct),
                "tipped_rides": len(paid) + len(direct)}
