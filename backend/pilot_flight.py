# SPDX-License-Identifier: AGPL-3.0-only
"""Synthetic flight adapter and private, current-action inbox.

Observations are reviewer-entered test scenarios, never airline data. No
notification is a promise of capacity, dispatch, payment, or external delivery.
"""
from copy import deepcopy
from datetime import timedelta
from hashlib import sha256
import re

from .app import Problem, dt, integer
from .community_market import fields, get_enum
from .community_recovery import OPEN, conflicts

PRETRIP = OPEN | {"ASSIGNED"}
FRESH = timedelta(minutes=30)
STATES = ("SCHEDULED", "DELAYED", "LANDED", "DEPARTED", "CANCELLED", "DIVERTED", "UNKNOWN")


class FlightContinuity:
    def _flight_hold(self, rid):
        p = self._flight_plans.get(rid)
        return bool(p and p["review_required"])

    def _flight_context(self, uid, role, rid):
        r = self._requests.get(rid)
        if not r or role not in ("passenger", "reviewer") or (role == "passenger" and r["passenger"] != uid):
            raise Problem(404, "Ride not found")
        return r

    def _flight_active(self, r):
        if r["direction"] == "CITY":
            raise Problem(400, "Flight plans require an airport ride")
        if r["status"] not in PRETRIP:
            raise Problem(409, "Only unstarted rides support flight changes")

    def _flight_summary(self, r):
        p = self._flight_plans.get(r["id"])
        if not p or r["status"] not in PRETRIP:
            return None
        o = p.get("observation")
        stale = not o or self.clock() - dt(o["observed_at"]) > FRESH
        candidate = p.get("proposed_pickup_at")
        # A suggestion that is past or no later than the current pickup is superseded:
        # the rider already moved the pickup, so don't offer an action that must fail (#48).
        if candidate and (dt(candidate) <= self.clock() or dt(candidate) <= dt(r["pickup_at"])):
            candidate = None
        feasible = None
        if candidate and not stale and dt(candidate) > self.clock() and r.get("driver"):
            test = {**r, "pickup_at": candidate}
            feasible = ("FEASIBLE_ESTIMATE" if self._eligible(r["driver"], test)
                        and not conflicts(self._itinerary(r["driver"], r["id"]) + [test], self.clock())
                        else "CONFLICT_OR_ELIGIBILITY")
        return {"status": o["status"] if o else "AWAITING_OBSERVATION",
                "stale": stale, "review_required": p["review_required"],
                "reason": p.get("reason"), "proposed_pickup_at": candidate if not stale else None,
                "driver_feasibility": feasible, "synthetic": True}

    def flight_plans(self, uid, role):
        if role not in ("passenger", "reviewer"):
            raise Problem(404, "Endpoint unavailable")
        return [{**deepcopy(p), "summary": self._flight_summary(r), "ride_id": rid}
                for rid, p in self._flight_plans.items()
                if (r := self._requests[rid])["status"] in PRETRIP
                and (role == "reviewer" or r["passenger"] == uid)]

    def link_flight(self, uid, rid, body):
        self._flight_context(uid, "passenger", rid)
        def operation(r):
            self._flight_active(r)
            ref = body["flight_ref"]
            if not isinstance(ref, str) or not re.fullmatch(r"TEST-[0-9]{1,6}", ref):
                raise Problem(400, "Use a synthetic flight reference TEST-1234")
            scheduled = dt(body["scheduled_at"])
            if abs(scheduled - dt(r["pickup_at"])) > timedelta(days=3):
                raise Problem(400, "Flight schedule must be within three days of pickup")
            lo, hi = (15, 180) if r["direction"] == "FROM_AIRPORT" else (90, 240)
            buffer = integer(body["buffer_minutes"], lo, hi, "buffer_minutes")
            old = self._flight_plans.get(rid, {})
            # Replacing a plan is explicit consent to review a new test itinerary,
            # not an escape from an unresolved disruption / no-show hold.
            self._flight_plans[rid] = {"flight_ref": ref, "scheduled_at": scheduled.isoformat(),
                "airport": r["airport"], "direction": r["direction"], "buffer_minutes": buffer,
                "generation": r["version"] + 1, "observation": None,
                "review_required": bool(old.get("review_required")), "reason": old.get("reason") if old.get("review_required") else None,
                "synthetic": True}
            r["version"] += 1
            self._event("TEST_FLIGHT_LINKED", rid, uid)
            return self._receipt(r)
        return self._mutate(uid, rid, "flight-plan", body, ("flight_ref", "scheduled_at", "buffer_minutes"), operation)

    def observe_flight(self, uid, rid, body):
        self._flight_context(uid, "reviewer", rid)
        def operation(r):
            self._flight_active(r)
            p = self._flight_plans.get(rid)
            if not p:
                raise Problem(409, "Passenger has not linked a test flight")
            if (body["flight_ref"] != p["flight_ref"] or body["airport"] != p["airport"]
                or dt(body["scheduled_at"]) != dt(p["scheduled_at"])
                or integer(body["generation"], 1, 1000000, "generation") != p["generation"]):
                raise Problem(409, "Observation identity does not match linked flight")
            now = self.clock()
            observed = dt(body["observed_at"])
            if observed > now or now - observed > FRESH or (p.get("observation") and observed <= dt(p["observation"]["observed_at"])):
                raise Problem(409, "Stale, future or out-of-order flight observation")
            status = get_enum(body["status"], STATES, "flight status")
            inbound = r["direction"] == "FROM_AIRPORT"
            if (status == "LANDED" and not inbound) or (status == "DEPARTED" and inbound):
                raise Problem(400, "Flight status incompatible with travel direction")
            timed = status in ("SCHEDULED", "DELAYED", "LANDED", "DEPARTED")
            if timed != (body["estimated_at"] is not None):
                raise Problem(400, "Only timed flight statuses require a flight time")
            when = dt(body["estimated_at"]) if timed else None
            if when and (abs(when - dt(p["scheduled_at"])) > timedelta(days=3)
                         or (status in ("LANDED", "DEPARTED") and when > observed)):
                raise Problem(400, "Invalid estimated or actual flight time")
            p["observation"] = {"status": status, "observed_at": observed.isoformat(),
                                "estimated_at": when.isoformat() if when else None}
            candidate, reason = None, None
            if status in ("CANCELLED", "DIVERTED", "DEPARTED", "UNKNOWN"):
                reason = "FLIGHT_" + status
            elif inbound and when:
                ready = when + timedelta(minutes=p["buffer_minutes"])
                if ready > dt(r["pickup_at"]):
                    reason, candidate = "LATER_ARRIVAL", ready.isoformat()
            elif not inbound and when:
                # No later pickup from a delayed departure. Use the more conservative
                # original schedule or earlier estimate and the full ride duration.
                latest = min(when, dt(p["scheduled_at"])) - timedelta(minutes=r["duration_min"] + p["buffer_minutes"])
                if latest < dt(r["pickup_at"]):
                    reason = "CHECKIN_TIME_RISK"
            p["proposed_pickup_at"] = candidate
            if reason:
                p.update(review_required=True, reason=reason)
            elif p["review_required"]:
                # UNKNOWN, stale data or apparent recovery cannot clear a previous
                # disruption without the passenger explicitly confirming.
                p["reason"] = "CONFIRM_CURRENT_PLAN"
            else:
                p["reason"] = "FEED_UNKNOWN" if status == "UNKNOWN" else None
            r["version"] += 1
            self._event("TEST_FLIGHT_OBSERVED", rid, uid)
            return self._receipt(r)
        return self._mutate(uid, rid, "flight-observation", body,
                            ("flight_ref", "airport", "scheduled_at", "generation", "observed_at", "status", "estimated_at"), operation)

    def decide_flight(self, uid, rid, body):
        self._flight_context(uid, "passenger", rid)
        def operation(r):
            self._flight_active(r)
            p = self._flight_plans.get(rid)
            if not p:
                raise Problem(409, "No linked test flight")
            decision = get_enum(body["decision"], ("KEEP_PICKUP", "APPLY_LATER_PICKUP", "UNLINK"), "flight decision")
            if decision == "APPLY_LATER_PICKUP":
                o = p.get("observation")
                target = p.get("proposed_pickup_at")
                now = self.clock()
                if not p["review_required"] or not o or now - dt(o["observed_at"]) > FRESH or not target or dt(target) <= now or dt(target) <= dt(r["pickup_at"]):
                    raise Problem(409, "No fresh later pickup recommendation; use manual pickup update")
                # Reuse normal optimistic change/recheck workflow; the nested request
                # key is distinct from the flight decision action key.
                observed = now
                if r.get("flight_observed_at") and observed <= dt(r["flight_observed_at"]):
                    raise Problem(409, "Pickup already updated at this time; refresh and retry")
                self.change_pickup(uid, rid, {"request_id": body["request_id"], "expected_version": r["version"],
                                             "observed_at": observed.isoformat(), "ready_at": target})
            else:
                r["version"] += 1
            if decision == "UNLINK":
                del self._flight_plans[rid]
            else:
                p.update(review_required=False, reason=None, proposed_pickup_at=None)
            self._event("TEST_FLIGHT_" + decision, rid, uid)
            return self._receipt(r)
        return self._mutate(uid, rid, "flight-decision", body, ("decision",), operation)

    def _request_view(self, ride, share_readiness=True):
        view = super()._request_view(ride, share_readiness)
        summary = self._flight_summary(ride)
        if summary is not None:
            view["flight_advisory"] = summary
        return view

    def reconcile_notices(self):
        """Bounded current-action projection; invalidated messages disappear.
        Stable keys preserve read status during restart and repeated scheduler ticks.
        No itinerary or flight identifier in invitation notices.
        """
        self._refresh_return_offers()
        now = self.clock()
        old, current = self._inbox, {}
        reviewers = [uid for uid, a in self._accounts.items() if a["role"] == "reviewer"]
        def put(uid, kind, subject, revision, **details):
            ident = sha256(f"{uid}|{kind}|{subject}|{revision}".encode()).hexdigest()
            current[ident] = old.get(ident) or {"id": ident, "recipient": uid, "kind": kind,
                "created_at": now.isoformat(), "read_at": None, **details}
        for rid, r in self._requests.items():
            if r["status"] not in PRETRIP:
                continue
            rider, driver = r["passenger"], r.get("driver")
            pickup = r["pickup_at"]
            participants = [rider] + ([driver] if driver else [])
            revision = (pickup, driver, r["status"])
            def alert(kind, recipients, rev=revision):
                for uid in recipients:
                    put(uid, kind, rid, rev, ride_id=rid)
            if r["status"] == "ASSIGNED":
                alert("BOOKING_CONFIRMED", participants, (pickup, driver, r.get("confirmed_pickup_at"), r.get("pickup_change_pending", False)))
                if r.get("pickup_change_pending"):
                    # A pending pickup is not confirmed; replace the confirmation notice.
                    for key in [k for k, n in current.items() if n.get("ride_id") == rid and n["kind"] == "BOOKING_CONFIRMED"]:
                        del current[key]
                    alert("PICKUP_CHANGE_PENDING", participants + reviewers)
                if r.get("schedule_status") == "CONFLICT":
                    alert("SCHEDULE_CONFLICT", participants + reviewers)
                if not self._eligible(driver, r):
                    alert("ELIGIBILITY_REVIEW", participants + reviewers)
                remain = dt(pickup) - now
                if not r.get("pickup_change_pending") and timedelta(0) < remain <= timedelta(hours=24):
                    alert("PICKUP_WITHIN_HOUR" if remain <= timedelta(hours=1) else "PICKUP_WITHIN_DAY", participants)
                if remain <= timedelta(0):
                    alert("PICKUP_DUE", participants + reviewers)
            elif r["status"] == "RECOVERY_PENDING":
                alert("BACKUP_SEARCH", [rider] + reviewers)
            else:
                state = self._dispatch_state.get(rid, {})
                active = any(i["request"] == rid and i["active"] and i["expires_at"] > now for i in self._invites.values())
                if not active and (state.get("rounds", 0) >= 3 or dt(pickup) <= now):
                    alert("DISPATCH_SUPPORT_REQUIRED", [rider] + reviewers)
            p = self._flight_plans.get(rid)
            if p:
                o = p.get("observation")
                rev = (p["generation"], o["observed_at"] if o else None, driver)
                if p["review_required"]:
                    alert("FLIGHT_REVIEW_REQUIRED", participants + reviewers, rev)
                if not o or now - dt(o["observed_at"]) > FRESH or o["status"] == "UNKNOWN":
                    alert("FLIGHT_DATA_UNAVAILABLE", [rider] + reviewers, rev)
                elif o["status"] == "DELAYED" and not p["review_required"]:
                    alert("FLIGHT_DELAY_ADVISORY", participants, rev)
        for iid, i in self._invites.items():
            if i["active"] and i["expires_at"] > now:
                put(i["driver"], "RIDE_INVITATION", iid, 1, invitation_id=iid)
        for uid, iid, revision in self.return_watch_notifications():
            put(uid, "RETURN_MATCH_AVAILABLE", iid, revision, invitation_id=iid)
        for uid, subject, revision, details in self.case_notices():      # #135: a reply or closure on your case
            put(uid, "CASE_UPDATE", subject, revision, **details)
        self._inbox = current

    def notices(self, uid):
        self.reconcile_notices()
        return sorted([{k: v for k, v in n.items() if k != "recipient"}
                       for n in [v for _, v in self._archived().entities("_inbox", person=uid)] + list(self._inbox.values())
                       if n["recipient"] == uid],
                      key=lambda n: (n["read_at"] is not None, n["created_at"], n["id"]))

    def read_notice(self, uid, ident, body):
        fields(body, ())
        self.reconcile_notices()
        n = self._inbox.get(ident)
        if not n or n["recipient"] != uid:
            raise Problem(404, "Notification not found")
        if n["read_at"] is None:
            n["read_at"] = self.clock().isoformat()
        return {k: v for k, v in n.items() if k != "recipient"}
