# SPDX-License-Identifier: AGPL-3.0-only
"""Waiting charge and tolls (#95), itemised and passed to the driver at cost.

- Waiting: the first FREE_WAIT_MIN minutes after the driver arrives (or after the booked pickup
  time, whichever is later) are free; then WAIT_CENTS_PER_MIN per minute until the ride starts,
  at most WAIT_MAX_CHARGED_MIN minutes. Airport pickups (FROM_AIRPORT) never pay waiting: their
  wait follows the flight (flight-aware waiting stays as it is).
- Tolls: no toll estimate is shown, because the local routing doesn't know toll roads; the
  quote says tolls may apply. During the ride the driver reports the tolls actually paid (up to
  TOLL_MAX_CENTS); the rider approves or declines. Only approved tolls are charged. A toll still
  waiting for an answer at drop-off is not charged (fail closed); support can help after.
- Both are settled once, at completion, as their own itemised line, with the same card cost as a
  tip on top in the signed-in pilot. The driver gets the whole amount. The locked fare is never
  changed, so its checks and receipt stay as they were.

Cross-lane: pricing (Codex, #54). Illustrative sandbox values, not a rate decision.
"""
from copy import deepcopy
from datetime import timedelta

from .app import Problem, dt, integer

FREE_WAIT_MIN = 5
WAIT_CENTS_PER_MIN = 35
WAIT_MAX_CHARGED_MIN = 20
TOLL_MAX_CENTS = 5000
POLICY = "rideguru-ride-extras-v1"


def rules():
    return {"free_wait_min": FREE_WAIT_MIN, "wait_cents_per_min": WAIT_CENTS_PER_MIN,
            "wait_max_charged_min": WAIT_MAX_CHARGED_MIN, "airport_pickup_waiting": "FLIGHT_AWARE_NO_CHARGE",
            "toll_max_cents": TOLL_MAX_CENTS, "toll_estimate": "NOT_AVAILABLE", "tolls_need_rider_approval": True,
            "passed_to_driver": "AT_COST", "policy_version": POLICY, "synthetic": True}


class RideExtras:
    """Mixed into CommunityMarket. State lives on the ride as r["extras"]."""

    def ride_extra_rules(self):
        return rules()

    def _waiting(self, r):
        if r.get("direction") == "FROM_AIRPORT" or not r.get("started_at"):
            return None
        arrived = (self._journeys.get(r["id"]) or {}).get("arrived_at")
        if not arrived:
            return None
        start = max(dt(arrived), dt(r["pickup_at"]))
        minutes = max(0, int((dt(r["started_at"]) - start) / timedelta(minutes=1)))
        charged = min(WAIT_MAX_CHARGED_MIN, max(0, minutes - FREE_WAIT_MIN))
        return {"minutes": minutes, "free_minutes": FREE_WAIT_MIN, "charged_minutes": charged,
                "cents_per_min": WAIT_CENTS_PER_MIN, "cents": charged * WAIT_CENTS_PER_MIN}

    def report_tolls(self, uid, rid, body):
        """POST /requests/{id}/tolls {request_id, expected_version, amount_cents} (assigned driver, during the ride)."""
        def operation(r):
            if r["status"] != "IN_PROGRESS":
                raise Problem(409, "Report tolls during the ride")
            amount = integer(body["amount_cents"], 1, TOLL_MAX_CENTS, "amount_cents")
            tolls = (r.get("extras") or {}).get("tolls")
            if tolls and tolls["status"] == "APPROVED":
                raise Problem(409, "The rider already approved the tolls")
            r.setdefault("extras", {})["tolls"] = {"status": "PROPOSED", "cents": amount, "reported_at": self.clock().isoformat()}
            r["version"] += 1
            self._event("TOLLS_REPORTED", rid, uid)
            return {**self._receipt(r), "extras": deepcopy(r["extras"])}
        return self._mutate(uid, rid, "tolls", body, ("amount_cents",), operation)

    def answer_tolls(self, uid, rid, body):
        """POST /requests/{id}/tolls/answer {request_id, expected_version, accept} (rider)."""
        def operation(r):
            if not isinstance(body["accept"], bool):
                raise Problem(400, "accept must be true or false")
            tolls = (r.get("extras") or {}).get("tolls")
            if r["status"] != "IN_PROGRESS" or not tolls or tolls["status"] != "PROPOSED":
                raise Problem(409, "No tolls are waiting for your answer")
            tolls.update(status="APPROVED" if body["accept"] else "DECLINED", answered_at=self.clock().isoformat())
            r["version"] += 1
            self._event("TOLLS_APPROVED" if body["accept"] else "TOLLS_DECLINED", rid, uid)
            return {**self._receipt(r), "extras": deepcopy(r["extras"])}
        return self._mutate(uid, rid, "tolls-answer", body, ("accept",), operation)

    def _settle_extras(self, r):
        """At completion, once: work out the waiting charge, close unanswered tolls, price the total."""
        if r["status"] != "COMPLETED":
            return
        extras = r.setdefault("extras", {})
        if extras.get("settled"):
            self._collect_extras(r)
            return
        wait = self._waiting(r)
        if wait:
            extras["waiting"] = wait
        tolls = extras.get("tolls")
        if tolls and tolls["status"] == "PROPOSED":
            tolls["status"] = "NOT_ANSWERED"     # never charged without the rider's yes
        amount = (wait or {}).get("cents", 0) + (tolls["cents"] if tolls and tolls["status"] == "APPROVED" else 0)
        cost = self._tip_card_cost(amount, r) if amount else 0
        extras.update(settled=True, amount_cents=amount, card_cost_cents=cost, total_cents=amount + cost,
                      method=self._tip_method(r), status="NONE" if not amount else "DUE", policy_version=POLICY)
        if not amount and not tolls:
            r.pop("extras")
            return
        self._collect_extras(r)

    def _collect_extras(self, r):
        """Quick demo: direct-pay rides pay the driver; in-app ones are paid with the fare."""
        x = r.get("extras")
        if not x or x.get("status") != "DUE":
            return
        if x["method"] == "DIRECT":
            x["status"] = "DIRECT"
        elif r.get("collection_status") == "PAID":
            x.update(status="PAID", paid_at=self.clock().isoformat())
