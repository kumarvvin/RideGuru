# SPDX-License-Identifier: AGPL-3.0-only
"""Versioned service rules for the operations team (#140).

What riders can book is set by rules spread across the code: which airports and areas are served, the car
types and what fits in them, how far ahead a ride can be booked, how many rides a rider can have open, the
free wait and the waiting charge, what happens after a no-show. This module shows all of them in one place,
with where each comes from, and lets the team change a few of them through a reviewed, versioned process:

- **What can change:** turn an airport, an area or a car type off or on for new bookings, and tighten two
  limits (days ahead a ride can be booked, open rides per rider) within the code's own maximums. Prices,
  fees, the rate card, driver bids and cancellation money are not here and can't be changed here.
- **How:** someone with policy.propose writes a draft and previews who it affects. They submit it with an
  effective time. Someone else with policy.publish approves or rejects it. The author can never approve their
  own draft. An approved version takes effect at its time, for new quotes and new ride requests only.
- **Existing rides are protected:** a ride keeps the rules it was booked under (its `service_policy_version`).
  Nothing here cancels, moves or re-prices a ride, and dispatch keeps working for rides already booked.
- **History:** versions are never edited after review or deleted. Each step is kept on the version, and the
  staff audit log records it.

Synthetic data only. These are sandbox operating rules, not a published tariff, insurance or legal policy.
"""
from copy import deepcopy
from datetime import timedelta

from .app import Problem, dt, integer
from .city_routes import ZONES
from .community_experience import CAPACITY
from .pricing import ROUTES, VEHICLES

BASE_VERSION = "houston-service-v1"
BASE_EFFECTIVE = "2026-12-01T06:00:00+00:00"
TZ = "America/Chicago"

# The code's own maximums. A version can tighten these but never loosen them.
MAX_DAYS_AHEAD = 30          # community_market: "Pickup must be within the next 30 days"
MAX_OPEN = 20                # community_market.MAX_OPEN_PER_RIDER
LIMITS = {"booking_days_ahead": (1, MAX_DAYS_AHEAD), "max_open_per_rider": (1, MAX_OPEN)}
BASE_SETTINGS = {"disabled": [], "limits": {"booking_days_ahead": MAX_DAYS_AHEAD, "max_open_per_rider": MAX_OPEN}}

CLASS_NAMES = {"SEDAN": "Standard", "COMFORT": "Comfort", "XL": "XL", "SUV": "SUV", "PREMIUM": "Premium"}

PROPOSE_REASONS = ("DRIVER_SHORTAGE", "AIRPORT_DISRUPTION", "WEATHER", "ROAD_CLOSURE", "SAFETY_REVIEW",
                   "RESTORE_SERVICE", "TEST_SCENARIO")
APPROVE_REASONS = ("CHECKED_IMPACT",)
REJECT_REASONS = ("TOO_MANY_RIDES_AFFECTED", "WRONG_TIME", "NOT_NEEDED", "NEEDS_CHANGES")
WITHDRAW_REASONS = ("NO_LONGER_NEEDED", "MISTAKE", "REPLACED")
NOTE_MAX = 280
VERSIONS_MAX = 500
MAX_LEAD = timedelta(days=30)   # an approved version takes effect within 30 days


def services():
    """Every service a version can turn off: airports, areas and car types, with a label."""
    out = {"AIRPORT:" + a: a + " airport" for a in sorted(ROUTES)}
    areas = sorted(set(ZONES) | {z for a in ROUTES for z in ROUTES[a]})
    out.update({"AREA:" + z: z for z in areas})
    out.update({"CLASS:" + v: CLASS_NAMES.get(v, v) + " cars" for v in VEHICLES})
    return out


def catalog():
    """The rules in effect in the code, with where each one lives. Read only."""
    from . import ride_extras
    from .quotes import NOW_PICKUP_MIN
    from .eligibility import CLASS_RULES, POLICY_VERSION
    airports = [{"airport": a, "areas": sorted(ROUTES[a]), "source": "backend/pricing.py ROUTES"} for a in sorted(ROUTES)]
    classes = [{"vehicle": v, "name": CLASS_NAMES.get(v, v), "seats": len(CAPACITY[v]), "bags_by_riders": list(CAPACITY[v]),
                "max_car_age_years": CLASS_RULES[v][0] if v in CLASS_RULES else None,
                "source": "backend/community_experience.py CAPACITY; backend/eligibility.py CLASS_RULES"} for v in VEHICLES]
    rules = [
        {"key": "booking_days_ahead", "label": "Furthest ahead a ride can be booked", "value": MAX_DAYS_AHEAD,
         "unit": "days", "adjustable": True, "source": "backend/community_market.py request()"},
        {"key": "max_open_per_rider", "label": "Open rides one rider can have", "value": MAX_OPEN, "unit": "rides",
         "adjustable": True, "source": "backend/community_market.py MAX_OPEN_PER_RIDER"},
        {"key": "ride_now_pickup", "label": "A ride-now pickup is booked this far out", "value": NOW_PICKUP_MIN,
         "unit": "minutes", "adjustable": False, "source": "backend/quotes.py NOW_PICKUP_MIN"},
        {"key": "free_wait", "label": "Free wait at pickup", "value": ride_extras.FREE_WAIT_MIN, "unit": "minutes",
         "adjustable": False, "source": "backend/ride_extras.py FREE_WAIT_MIN"},
        {"key": "waiting_charge", "label": "Waiting charge after the free wait", "value": ride_extras.WAIT_CENTS_PER_MIN,
         "unit": "cents per minute", "adjustable": False, "source": "backend/ride_extras.py WAIT_CENTS_PER_MIN (pricing scope #95)"},
        {"key": "waiting_cap", "label": "Most waiting minutes charged", "value": ride_extras.WAIT_MAX_CHARGED_MIN,
         "unit": "minutes", "adjustable": False, "source": "backend/ride_extras.py WAIT_MAX_CHARGED_MIN"},
        {"key": "no_show", "label": "After a no-show", "value": "Reported for support review; no automatic cancellation or fee",
         "unit": None, "adjustable": False, "source": "backend/community_market.py no_show_reported"},
        {"key": "driver_rules", "label": "Driver and car checks", "value": POLICY_VERSION, "unit": None,
         "adjustable": False, "source": "backend/eligibility.py (verification is never overridden here)"},
        {"key": "prices", "label": "Prices and fees", "value": "Public rate card, unchanged by service rules",
         "unit": None, "adjustable": False, "source": "backend/rate_cards.py (/public/rates)"},
    ]
    return {"airports": airports, "city_areas": sorted(ZONES), "classes": classes, "rules": rules}


def check_settings(settings):
    """A valid, bounded version. Raises Problem with what is wrong."""
    if not isinstance(settings, dict) or set(settings) != {"disabled", "limits"}:
        raise Problem(400, "settings need disabled and limits")
    disabled, limits = settings["disabled"], settings["limits"]
    known = services()
    if not isinstance(disabled, list) or len(disabled) > len(known) or any(not isinstance(k, str) or k not in known for k in disabled):
        raise Problem(400, "Unknown service in disabled")
    if len(set(disabled)) != len(disabled):
        raise Problem(400, "A service is listed twice")
    if all("CLASS:" + v in disabled for v in VEHICLES):
        raise Problem(400, "At least one car type must stay on")
    if all("AIRPORT:" + a in disabled for a in ROUTES) and all("AREA:" + z in disabled for z in ZONES):
        raise Problem(400, "At least one airport or city area must stay on")
    if not isinstance(limits, dict) or set(limits) != set(LIMITS):
        raise Problem(400, "limits need " + " and ".join(sorted(LIMITS)))
    for key, (low, high) in LIMITS.items():
        integer(limits[key], low, high, key)
    return {"disabled": sorted(disabled), "limits": {k: limits[k] for k in sorted(LIMITS)}}


def blocked(settings, trip, vehicle=None):
    """Why this new booking isn't offered under these settings, or None. No alternatives are invented."""
    off = set(settings["disabled"])
    if trip.get("airport") and "AIRPORT:" + trip["airport"] in off:
        return f"Rides to and from {trip['airport']} aren't offered right now."
    for area in (trip.get("zone"), trip.get("destination_zone")):
        if area and "AREA:" + area in off:
            return f"Rides in {area} aren't offered right now."
    if vehicle and "CLASS:" + vehicle in off:
        return f"{CLASS_NAMES.get(vehicle, vehicle)} cars aren't offered right now."
    return None


class ServicePolicy:
    """Mixed into the market. State: self._service_policies (id -> version record)."""

    # ---------- what is in effect ----------
    def _policy_versions(self):
        return getattr(self, "_service_policies", {})

    def service_rules(self, at=None):
        """The version in effect at `at` (now by default): the latest approved one whose time has come."""
        at = at or self.clock()
        live = [p for p in self._policy_versions().values()
                if p["status"] == "APPROVED" and dt(p["effective_from"]) <= at]
        if not live:
            return {"version": BASE_VERSION, "effective_from": BASE_EFFECTIVE, "settings": deepcopy(BASE_SETTINGS)}
        p = max(live, key=lambda p: (dt(p["effective_from"]), p["number"]))
        return {"version": p["label"], "effective_from": p["effective_from"], "settings": deepcopy(p["settings"])}

    def check_new_booking(self, trip, vehicle, pickup, rider=None):
        """Every new quote or ride request goes through this. Returns the version label to keep on the ride."""
        rules = self.service_rules()
        why = blocked(rules["settings"], trip, vehicle)
        if why:
            raise Problem(409, why)
        days = rules["settings"]["limits"]["booking_days_ahead"]
        if pickup is not None and pickup > self.clock() + timedelta(days=days):
            raise Problem(400, f"Pickup must be within the next {days} days")
        if rider is not None:
            from .community_recovery import ACTIVE, OPEN
            cap = rules["settings"]["limits"]["max_open_per_rider"]
            if sum(r["passenger"] == rider and r["status"] in OPEN | ACTIVE for r in self._requests.values()) >= cap:
                raise Problem(409, f"You have {cap} rides open; cancel or finish one first")
        return rules["version"]

    # ---------- staff views ----------
    def _policy_view(self, p, now):
        out = deepcopy(p)
        if p["status"] == "APPROVED":
            current = self.service_rules(now)["version"]
            out["state"] = ("IN_EFFECT" if p["label"] == current else
                            "SCHEDULED" if dt(p["effective_from"]) > now else "SUPERSEDED")
        else:
            out["state"] = p["status"]
        # What it changes: an applied version against the rules just before it; anything else against the rules now.
        before = (self.service_rules(dt(p["effective_from"]) - timedelta(microseconds=1))
                  if out["state"] in ("IN_EFFECT", "SUPERSEDED") else None)
        out["changes"] = self._policy_diff(p["settings"], before and before["settings"])
        out["compared_with"] = before["version"] if before else self.service_rules(now)["version"]
        return out

    def _policy_diff(self, settings, against=None):
        """Plain changes against `against`, or the rules in effect now."""
        now = against or self.service_rules()["settings"]
        names = services()
        out = [{"what": names[k], "change": "OFF"} for k in settings["disabled"] if k not in now["disabled"]]
        out += [{"what": names[k], "change": "ON"} for k in now["disabled"] if k not in settings["disabled"]]
        for k in sorted(LIMITS):
            if settings["limits"][k] != now["limits"][k]:
                out.append({"what": k, "change": f"{now['limits'][k]} -> {settings['limits'][k]}"})
        return out

    def service_policy(self, uid, query):
        if query:
            raise Problem(400, "Unknown filter: " + ", ".join(sorted(query)))
        now = self.clock()
        caps = self.staff_caps(uid)
        versions = sorted(self._policy_versions().values(), key=lambda p: p["number"], reverse=True)
        scheduled = sorted((p for p in versions if p["status"] == "APPROVED" and dt(p["effective_from"]) > now),
                           key=lambda p: dt(p["effective_from"]))
        return {"current": self.service_rules(now), "next": self._policy_view(scheduled[0], now) if scheduled else None,
                "versions": [self._policy_view(p, now) for p in versions], "catalog": catalog(),
                "services": [{"key": k, "label": v} for k, v in services().items()],
                "limits": {k: {"min": lo, "max": hi} for k, (lo, hi) in LIMITS.items()},
                "reasons": {"propose": list(PROPOSE_REASONS), "approve": list(APPROVE_REASONS),
                            "reject": list(REJECT_REASONS), "withdraw": list(WITHDRAW_REASONS)},
                "can_propose": "policy.propose" in caps, "can_publish": "policy.publish" in caps,
                "timezone": TZ, "base_version": BASE_VERSION,
                "rule": "A version changes new quotes and new ride requests from its effective time. Rides already "
                        "booked keep the rules they were booked under. Prices are not set here.",
                "synthetic": True}

    def service_policy_impact(self, settings, effective_from):
        """Upcoming rides a version would touch. They all keep their booking; this is what staff should know."""
        from .community_recovery import ACTIVE, OPEN
        upcoming = [r for r in self._requests.values() if r["status"] in OPEN | ACTIVE and dt(r["pickup_at"]) >= effective_from]
        hit = [r for r in upcoming if blocked(settings, r, r.get("vehicle"))]
        days = settings["limits"]["booking_days_ahead"]
        beyond = [r for r in upcoming if dt(r["pickup_at"]) > effective_from + timedelta(days=days)]
        per_rider = {}
        for r in self._requests.values():
            if r["status"] in OPEN | ACTIVE:
                per_rider[r["passenger"]] = per_rider.get(r["passenger"], 0) + 1
        over = sum(1 for n in per_rider.values() if n > settings["limits"]["max_open_per_rider"])
        return {"rides_in_turned_off_services": {"confirmed": sum(r["status"] in ACTIVE for r in hit),
                                                 "waiting_for_driver": sum(r["status"] in OPEN for r in hit)},
                "rides_beyond_new_booking_window": len(beyond),
                "riders_over_new_open_limit": over,
                "protected": "All of these rides keep their booking, driver and price. Only new bookings change.",
                "rollback": "To undo, submit a new version that turns the services back on (Restore service). "
                            "Rides booked in between keep the rules they were booked under."}

    def preview_service_policy(self, uid, pid, query):
        p = self._policy_get(pid)
        when = self._policy_when(query.get("effective_from")) if query.get("effective_from") else (
            dt(p["effective_from"]) if p.get("effective_from") else self.clock())
        extra = sorted(set(query) - {"effective_from"})
        if extra:
            raise Problem(400, "Unknown filter: " + ", ".join(extra))
        return {"id": pid, "label": p["label"], "effective_from": when.isoformat(), "changes": self._policy_diff(p["settings"]),
                "impact": self.service_policy_impact(p["settings"], when)}

    # ---------- the workflow ----------
    def _policy_get(self, pid):
        p = self._policy_versions().get(pid)
        if p is None:
            raise Problem(404, "Version not found")
        return p

    def _policy_when(self, value):
        try:
            when = dt(value)
        except (Problem, TypeError, ValueError):
            raise Problem(400, "effective_from must be a time with a time zone") from None
        if when.tzinfo is None:
            raise Problem(400, "effective_from must be a time with a time zone")
        now = self.clock()
        if when < now:
            raise Problem(409, "That time has passed; choose a new effective time")
        if when > now + MAX_LEAD:
            raise Problem(400, "Choose an effective time within 30 days")
        return when

    @staticmethod
    def _policy_note(body):
        from .case_queue import redact
        note = body.get("note")
        if note is None:
            return None
        if not isinstance(note, str) or len(note.strip()) > NOTE_MAX:
            raise Problem(400, f"A note is at most {NOTE_MAX} characters")
        return redact(note.strip()) or None

    def _policy_step(self, uid, p, action, reason, note=None, **extra):
        p["history"].append({"at": self.clock().isoformat(), "by": uid, "action": action, "reason": reason, "note": note, **extra})
        p["version"] += 1
        self._audit(uid, "service-policy." + action.lower(), p["id"], before=None, after=p["status"], reason=reason)

    def _policy_expect(self, p, body):
        if integer(body["expected_version"], 1, 1000000, "expected_version") != p["version"]:
            raise Problem(409, "This version changed; refresh")

    def draft_service_policy(self, uid, body):
        from .community_market import fields, new_id
        fields(body, ("request_id", "start_from", "settings", "reason", "note"))
        self._need(uid, "policy.propose")
        k, prior = self._once_staff(uid, "service-policy", "draft", body)
        if prior:
            return prior
        if body["reason"] not in PROPOSE_REASONS:
            raise Problem(400, "Invalid reason")
        if body["start_from"] not in ("CURRENT", "BASE"):
            raise Problem(400, "start_from is CURRENT or BASE")
        if body["settings"] is None:
            settings = self.service_rules()["settings"] if body["start_from"] == "CURRENT" else deepcopy(BASE_SETTINGS)
        else:
            settings = check_settings(body["settings"])
        versions = self._policy_versions()
        if len(versions) >= VERSIONS_MAX:
            raise Problem(409, "Version history is full in this sandbox")
        number = max((p["number"] for p in versions.values()), default=0) + 1
        p = {"id": new_id(), "number": number, "label": f"{BASE_VERSION}.{number}", "status": "DRAFT",
             "settings": settings, "effective_from": None, "author": uid, "reviewer": None,
             "created_at": self.clock().isoformat(), "version": 0, "history": [], "impact_at_submit": None, "synthetic": True}
        self._service_policies[p["id"]] = p
        self._policy_step(uid, p, "DRAFTED", body["reason"], self._policy_note(body), start_from=body["start_from"])
        return self._done(k, body, self._policy_view(p, self.clock()))

    def edit_service_policy(self, uid, pid, body):
        from .community_market import fields
        fields(body, ("request_id", "expected_version", "settings", "reason", "note"))
        self._need(uid, "policy.propose")
        k, prior = self._once_staff(uid, pid, "service-policy-edit", body)
        if prior:
            return prior
        p = self._policy_get(pid)
        self._policy_expect(p, body)
        if p["status"] != "DRAFT" or p["author"] != uid:
            raise Problem(409, "Only the author can edit a draft")
        if body["reason"] not in PROPOSE_REASONS:
            raise Problem(400, "Invalid reason")
        p["settings"] = check_settings(body["settings"])
        self._policy_step(uid, p, "EDITED", body["reason"], self._policy_note(body))
        return self._done(k, body, self._policy_view(p, self.clock()))

    def submit_service_policy(self, uid, pid, body):
        from .community_market import fields
        fields(body, ("request_id", "expected_version", "effective_from", "reason", "note"))
        self._need(uid, "policy.propose")
        k, prior = self._once_staff(uid, pid, "service-policy-submit", body)
        if prior:
            return prior
        p = self._policy_get(pid)
        self._policy_expect(p, body)
        if p["status"] != "DRAFT" or p["author"] != uid:
            raise Problem(409, "Only the author can submit a draft")
        if body["reason"] not in PROPOSE_REASONS:
            raise Problem(400, "Invalid reason")
        when = self._policy_when(body["effective_from"])
        if not self._policy_diff(p["settings"]):
            raise Problem(409, "This version changes nothing from the rules in effect")
        p.update(status="IN_REVIEW", effective_from=when.isoformat(),
                 impact_at_submit=self.service_policy_impact(p["settings"], when))
        self._policy_step(uid, p, "SUBMITTED", body["reason"], self._policy_note(body), effective_from=when.isoformat())
        return self._done(k, body, self._policy_view(p, self.clock()))

    def review_service_policy(self, uid, pid, body):
        from .community_market import fields
        fields(body, ("request_id", "expected_version", "decision", "reason", "note"))
        self._need(uid, "policy.publish")
        k, prior = self._once_staff(uid, pid, "service-policy-review", body)
        if prior:
            return prior
        p = self._policy_get(pid)
        self._policy_expect(p, body)
        if p["status"] != "IN_REVIEW":
            raise Problem(409, "Only a submitted version can be reviewed")
        if p["author"] == uid:
            raise Problem(403, "Someone else has to review your version")
        decision = body["decision"]
        if decision not in ("APPROVE", "REJECT"):
            raise Problem(400, "decision is APPROVE or REJECT")
        if body["reason"] not in (APPROVE_REASONS if decision == "APPROVE" else REJECT_REASONS):
            raise Problem(400, "Invalid reason")
        if decision == "APPROVE":
            self._policy_when(p["effective_from"])     # its time must still be ahead; else submit again
            check_settings(p["settings"])
            p["status"] = "APPROVED"
        else:
            p["status"] = "REJECTED"
        p["reviewer"] = uid
        self._policy_step(uid, p, decision + "D", body["reason"], self._policy_note(body))
        return self._done(k, body, self._policy_view(p, self.clock()))

    def withdraw_service_policy(self, uid, pid, body):
        """The author withdraws a draft or a submitted version; a publisher cancels an approved one before its time."""
        from .community_market import fields
        fields(body, ("request_id", "expected_version", "reason", "note"))
        k, prior = self._once_staff(uid, pid, "service-policy-withdraw", body)
        if prior:
            return prior
        p = self._policy_get(pid)
        self._policy_expect(p, body)
        if body["reason"] not in WITHDRAW_REASONS:
            raise Problem(400, "Invalid reason")
        caps = self.staff_caps(uid)
        if p["status"] in ("DRAFT", "IN_REVIEW"):
            if p["author"] != uid or "policy.propose" not in caps:
                raise Problem(403, "Only the author can withdraw this version")
        elif p["status"] == "APPROVED":
            if "policy.publish" not in caps:
                raise Problem(403, "Your team role can't do this. Ask a co-op admin.")
            if dt(p["effective_from"]) <= self.clock():
                raise Problem(409, "This version is already in effect; submit a new version to change it")
        else:
            raise Problem(409, "This version is closed")
        p["status"] = "WITHDRAWN"
        self._policy_step(uid, p, "WITHDRAWN", body["reason"], self._policy_note(body))
        return self._done(k, body, self._policy_view(p, self.clock()))

    # ---------- public ----------
    def public_service_policy(self):
        """What riders and drivers can see: what is off now and what changes next. No staff details."""
        now = self.clock()
        rules = self.service_rules(now)
        names = services()
        upcoming = sorted((p for p in self._policy_versions().values() if p["status"] == "APPROVED" and dt(p["effective_from"]) > now),
                          key=lambda p: dt(p["effective_from"]))
        return {"version": rules["version"], "effective_from": rules["effective_from"],
                "not_offered": [names[k] for k in rules["settings"]["disabled"]],
                "limits": rules["settings"]["limits"],
                "upcoming": [{"version": p["label"], "effective_from": p["effective_from"],
                              "not_offered": [names[k] for k in p["settings"]["disabled"]],
                              "limits": p["settings"]["limits"]} for p in upcoming[:3]],
                "policy": "Rides already booked keep the rules they were booked under.", "synthetic": True}
