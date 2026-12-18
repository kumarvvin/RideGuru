# SPDX-License-Identifier: AGPL-3.0-only
"""Private, consented return search over actual synthetic request inventory.

A watch does not reserve work, predict demand, send bids, set prices, or waive
any safety checks. Its economics are modeled comparisons, not measured savings.
"""
from copy import deepcopy

from .app import Problem, dt, integer
from .community_market import fields, request_id, REVIEW_UNDER


class ReturnWatch:
    def _return_candidate_blocked(self, ride):
        return self._flight_hold(ride["id"]) or self._safety_block(ride["id"])

    def _watch_plan(self, uid, w):
        if not w or not w["enabled"] or dt(w["plan"]["deadline"]) <= self.clock():
            return None
        if not self.availability(uid)["effective"]:
            return None
        try:
            # Background watch deliberately uses model only, not network I/O.
            return self.return_plan(uid, w["plan"])
        except Problem:
            return None

    def _watch_options(self, uid, w, plan=None):
        plan = self._watch_plan(uid, w) if plan is None else plan
        if not plan or plan["decision"] != "CONSIDER_RETURN_OFFER":
            return []
        return [o for o in plan["options"]
                if o.get("invitation_id") and o["certainty"] in ("HYPOTHETICAL_FARE", "OWN_OFFER_PENDING")
                and o["feasible"] and o["incremental_value_cents"] > 0
                and o["incremental_value_cents"] >= w["plan"]["min_incremental_value_cents"]
                and o["projected_driver_payout_cents"] == w["plan"]["hypothetical_driver_fare_cents"]]

    def watch_view(self, uid):
        w = self._return_watches.get(uid)
        if not w:
            return {"version": 0, "enabled": False, "status": "STOPPED", "plan": None, "matches": [], "synthetic": True}
        p = self._watch_plan(uid, w)
        status = ("STOPPED" if not w["enabled"] else "EXPIRED" if dt(w["plan"]["deadline"]) <= self.clock()
                  else "SUSPENDED" if not p or p["decision"] in ("COMMITMENT_REVIEW", "DEADLINE_UNREACHABLE", "ROUTE_UNAVAILABLE") else "WATCHING")
        options = self._watch_options(uid, w, p) if p else []
        return {**deepcopy(w), "status": status, "matches": [o for o in options if o["certainty"] == "HYPOTHETICAL_FARE"],
                "routing_source": "MODELED_CORRIDOR", "synthetic": True}

    def save_watch(self, uid, body):
        fields(body, ("request_id", "expected_version", "enabled", "plan"))
        def operation():
            old = self._return_watches.get(uid, {"version": 0})
            if integer(body["expected_version"], 0, 1000000, "expected_version") != old["version"]:
                raise Problem(409, "Return watch changed; refresh")
            if type(body["enabled"]) is not bool:
                raise Problem(400, "Boolean watch consent required")
            plan = body["plan"]
            if body["enabled"]:
                if not isinstance(plan, dict):
                    raise Problem(400, "Return plan required")
                if not self.availability(uid)["effective"]:
                    raise Problem(409, "Set current driver availability first")
                result = self.return_plan(uid, plan)
                # Preserve existing anomaly-review rules; ordinary independent
                # offers below this illustrative threshold remain reviewable.
                if plan["hypothetical_driver_fare_cents"] < REVIEW_UNDER:
                    raise Problem(409, "Use ordinary offer review for this fare")
                if result["decision"] in ("DEADLINE_UNREACHABLE", "COMMITMENT_REVIEW", "ROUTE_UNAVAILABLE"):
                    raise Problem(409, "Return plan needs review before saving")
                if plan["at_airport_if_completed"] and self._requests[plan["anchor_id"]]["status"] != "COMPLETED":
                    raise Problem(409, "Declare airport presence only after completing the outbound ride")
                stored = deepcopy(plan)
                stored["deadline"] = dt(stored["deadline"]).isoformat()
            else:
                if plan is not None:
                    raise Problem(400, "Stopping watch requires null plan")
                stored = None
            self._return_watches[uid] = {"version": old["version"]+1, "enabled": body["enabled"], "plan": stored,
                                         "updated_at": self.clock().isoformat()}
            # Changing/stopping a watch retires its non-accepted quotes only.
            self._refresh_return_offers()
            self._event("RETURN_WATCH_ENABLED" if body["enabled"] else "RETURN_WATCH_STOPPED", uid, uid)
            return 200, self.watch_view(uid)
        return self._once(uid, uid, "return-watch", body, operation)

    def return_watch_notifications(self):
        for uid, w in self._return_watches.items():
            for o in self._watch_options(uid, w):
                if o["certainty"] == "HYPOTHETICAL_FARE":
                    yield uid, o["invitation_id"], w["version"]

    def submit_return_offer(self, uid, iid, body):
        fields(body, ("request_id", "expected_version"))
        def operation():
            w = self._return_watches.get(uid)
            if not w or integer(body["expected_version"], 1, 1000000, "expected_version") != w["version"]:
                raise Problem(409, "Return watch changed; refresh")
            _, ride = self._active_invite(uid, iid)
            option = next((o for o in self._watch_options(uid, w) if o["invitation_id"] == iid and o["certainty"] == "HYPOTHETICAL_FARE"), None)
            if ride["status"] != "REQUESTED" or not option:
                raise Problem(409, "Return opportunity no longer fits; refresh")
            if (uid, request_id(body["request_id"])) in self._bid_keys:
                raise Problem(409, "Request ID already used for a different offer")
            submitted = self.bid(uid, iid, {"request_id": body["request_id"],
                                             "driver_fare_cents": w["plan"]["hypothetical_driver_fare_cents"]})
            o = self._offers[submitted["offer_id"]]
            o["return_evidence"] = {"watch_version": w["version"], "anchor_id": w["plan"]["anchor_id"],
                "empty_miles_converted10": option["empty_miles_converted10"],
                "additional_physical_miles10": option["additional_physical_miles10"],
                "incremental_net_cents": option["incremental_net_cents"],
                "incremental_value_cents": option["incremental_value_cents"],
                "kind": option["kind"], "source": "MODELED_CORRIDOR"}
            self._event("DRIVER_CHOSEN_RETURN_OFFER", o["id"], uid)
            return 201, self._offer_view(o)
        return self._once(uid, iid, "return-offer", body, operation)

    def _return_offer_valid(self, o, options=None):
        evidence = o.get("return_evidence")
        if not evidence:
            return True
        uid = o["driver"]
        w = self._return_watches.get(uid)
        if not w or not w["enabled"] or w["version"] != evidence["watch_version"]:
            return False
        if options is None:
            options = self._watch_options(uid, w)
        return any(x["invitation_id"] == o["invitation"] and x["certainty"] == "OWN_OFFER_PENDING"
                   and x["projected_driver_payout_cents"] == o["pricing"]["driver_payout_cents"] for x in options)

    def _return_offer_retired(self, o):
        """Permanent reasons: the watch was stopped, changed or ran past its deadline."""
        w = self._return_watches.get(o["driver"])
        return (not w or not w["enabled"] or w["version"] != o["return_evidence"]["watch_version"]
                or dt(w["plan"]["deadline"]) <= self.clock())

    def _refresh_return_offers(self):
        # A return offer that stops fitting for a moment (for example while the
        # outbound pickup is due) is paused and hidden from the rider, not closed.
        # It comes back if it fits again; checkout rechecks it either way (#46).
        pending = [o for o in self._offers.values() if o["status"] == "OFFERED" and o.get("return_evidence")]
        by_driver = {}
        for o in pending:
            uid = o["driver"]
            if self._return_offer_retired(o):
                o["status"] = "CLOSED"
                o.pop("return_paused", None)
                self._event("RETURN_OFFER_RETIRED", o["id"], uid)
                continue
            if uid not in by_driver:
                by_driver[uid] = self._watch_options(uid, self._return_watches.get(uid))
            fits = self._return_offer_valid(o, by_driver[uid])
            if fits and o.pop("return_paused", None):
                self._event("RETURN_OFFER_RESUMED", o["id"], uid)
            elif not fits and not o.get("return_paused"):
                o["return_paused"] = True
                self._event("RETURN_OFFER_PAUSED", o["id"], uid)

    def passenger_offers(self, rid, uid):
        return [v for v in super().passenger_offers(rid, uid)
                if not self._offers[v["offer_id"]].get("return_paused")]

    def _refresh(self):
        super()._refresh()
        self._refresh_return_offers()

    def _offer_view(self, o):
        view = super()._offer_view(o)
        if "return_evidence" in o:
            # Never reveal anchor, cost, target payout, private watch or other booking.
            view["offer_kind"] = "DRIVER_CHOSEN_RETURN"
        return view

    def return_impact(self):
        """Reviewer-only attribution; no estimated savings for failed cycles."""
        offers = [o for o in self._offers.values() if o.get("return_evidence")]
        result = {"synthetic": True, "source": "OFFER_TIME_MODELED_CORRIDOR",
                  "return_offers_created": len(offers), "currently_open_offers": 0,
                  "confirmed_or_completed_return_rides": 0, "completed_paired_cycles": 0,
                  "modeled_empty_miles_converted10": 0, "modeled_additional_physical_miles10": 0,
                  "modeled_incremental_net_cents": 0, "modeled_incremental_value_cents": 0}
        counted = set()
        for o in offers:
            if o["status"] == "OFFERED" and o["expires_at"] > self.clock():
                result["currently_open_offers"] += 1
            r = self._requests.get(o["request"], {})
            e = o["return_evidence"]
            a = self._requests.get(e["anchor_id"], {})
            if r.get("accepted_offer_id") != o["id"] or r.get("driver") != o["driver"] or r.get("status") not in ("ASSIGNED", "IN_PROGRESS", "COMPLETED"):
                continue
            result["confirmed_or_completed_return_rides"] += 1
            # Only attribute completed, same-driver, chronological pairs once.
            if (r["status"] != "COMPLETED" or a.get("status") != "COMPLETED"
                or a.get("driver") != o["driver"] or dt(a["completed_at"]) > dt(r["started_at"])
                or a["id"] in counted):
                continue
            counted.add(a["id"])
            result["completed_paired_cycles"] += 1
            for key in ("empty_miles_converted10", "additional_physical_miles10", "incremental_net_cents", "incremental_value_cents"):
                result["modeled_"+key] += e[key]
        return result
