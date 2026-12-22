# SPDX-License-Identifier: AGPL-3.0-only
"""A driver's day at a glance (#128): GET /driver/today.

Built only from what the server knows: earnings are the statement's paid figures for today
(same rules as /driver/statement, so they reconcile), rides and offers are the driver's own,
and a "leave by" time is given only when it can be worked out from the driver's previous ride.
Nothing here is a forecast of demand or a promise of earnings.
"""
from datetime import timedelta

from .app import Problem, dt
from .community_recovery import reposition_minutes, travel_end
from .driver_statement import build, ends, payment_status
from .subscriptions import HOUSTON

SCHEDULE_HOURS = 24
BOOKED = ("ASSIGNED", "IN_PROGRESS")


class DriverToday:
    """Mixed into the market."""

    def _ride_card(self, r):
        start, end = ends(r)
        p = r.get("locked_pricing") or {}
        card = {"ride_id": r["id"], "pickup_at": r["pickup_at"], "from_area": start, "to_area": end,
                "direction": r.get("direction"), "status": r["status"], "driver_stage": r.get("driver_stage"),
                "distance_miles10": r.get("distance_miles10"), "duration_min": r.get("duration_min")}
        if p:
            card["driver_take_cents"] = p.get("driver_payout_cents")
            card["collection"] = p.get("collection") or "IN_APP"
        if r.get("schedule_status") not in (None, "FEASIBLE"):
            card["conflict"] = r["schedule_status"]
        return card

    def _leave_by(self, driver, ride, booked):
        """Latest sensible time to set off for this pickup, from the drop-off of the ride before it.
        None when there is no ride before it today or the drive between them isn't known."""
        start = dt(ride["pickup_at"])
        before = [r for r in booked if r["id"] != ride["id"] and dt(r["pickup_at"]) < start]
        if not before:
            return None, "UNKNOWN"
        prev = max(before, key=lambda r: dt(r["pickup_at"]))
        drive = reposition_minutes(prev, ride)
        if drive is None:
            return None, "UNKNOWN"
        free_at = dt(prev["completed_at"]) if prev.get("completed_at") else travel_end(prev, self.clock())
        leave = max(free_at, start - timedelta(minutes=drive))
        return leave, "AFTER_PREVIOUS_RIDE"

    def _today_earnings(self, driver):
        rides = [r for r in self._archived().rides(driver=driver, status="COMPLETED") + list(self._requests.values())
                 if r.get("driver") == driver and r["status"] == "COMPLETED"]
        unique = {}
        for r in rides:
            unique.setdefault(r["id"], self._requests.get(r["id"], r))
        payments = getattr(self, "_payments", None)
        status_of = lambda r: payment_status(r, payments[r["id"]]["state"]) if payments and r["id"] in payments else payment_status(r)
        s = build(list(unique.values()), "today", self.clock().astimezone(HOUSTON).date(), status_of)
        return {"net_cents": s["net_before_car_costs_cents"], "fares_cents": s["fares_cents"], "tips_cents": s["tips_cents"],
                "card_fees_cents": s["card_fees_cents"], "dues_cents": s["dues_cents"], "paid_trips": s["paid_trips"],
                "pending_trips": s["pending_trips"], "receivable_cents": s["receivable_cents"]}

    def _online(self, driver):
        a = self._availability.get(driver, {})
        declared = bool(a.get("available") and a.get("until") and dt(a["until"]) > self.clock())
        reasons = []
        if not self._verified(driver):
            reasons.append("Your driver checks aren't current")
        if hasattr(self, "_car_now") and self._car_now(driver) is None:
            reasons.append("Choose the car you're driving")
        if not declared:
            reasons.append("You're offline")
        return {"declared": declared, "effective": declared and not reasons, "until": a.get("until") if declared else None,
                "reasons": reasons}

    def driver_today(self, driver):
        if self._role(driver) != "driver":
            raise Problem(404, "Endpoint unavailable")
        now = self.clock()
        today = now.astimezone(HOUSTON).date()
        mine = [r for r in self._requests.values() if r.get("driver") == driver]
        booked = sorted((r for r in mine if r["status"] in BOOKED), key=lambda r: r["pickup_at"])
        on_day = lambda r: dt(r["pickup_at"]).astimezone(HOUSTON).date() == today
        done_today = [r for r in mine if r["status"] == "COMPLETED" and r.get("completed_at")
                      and dt(r["completed_at"]).astimezone(HOUSTON).date() == today]
        current = next((r for r in booked if r["status"] == "IN_PROGRESS" or r.get("driver_stage") in ("EN_ROUTE", "ARRIVED")), None)
        upcoming = [r for r in booked if r is not current and r["status"] == "ASSIGNED"]
        result = {"date": today.isoformat(), "online": self._online(driver), "earnings": self._today_earnings(driver),
                  "rides": {"done": len(done_today), "booked": len(done_today) + sum(1 for r in booked if on_day(r))},
                  "current": self._ride_card(current) if current else None, "next_pickup": None, "schedule": [], "synthetic": True}
        if driver in self._businesses:
            result["rides"]["max"] = self._rules(driver)["max_rides_per_day"]
        if upcoming:
            nxt = upcoming[0]
            card = self._ride_card(nxt)
            earlier = booked + [r for r in done_today]   # the drop-off before it may already be done
            leave, basis = self._leave_by(driver, nxt, earlier)
            card.update(leave_at=leave.isoformat() if leave else None, leave_basis=basis)
            result["next_pickup"] = card
        horizon = now + timedelta(hours=SCHEDULE_HOURS)
        items = [{**self._ride_card(r), "state": "CONFIRMED"} for r in booked if dt(r["pickup_at"]) <= horizon]
        for o in self._offers.values():
            r = self._requests.get(o["request"])
            if o["driver"] == driver and o["status"] == "OFFERED" and o["expires_at"] > now and r and r["status"] == "REQUESTED" \
                    and dt(r["pickup_at"]) <= horizon:
                items.append({**self._ride_card(r), "state": "OFFER_SENT", "offer_expires_at": o["expires_at"].isoformat(),
                              "driver_take_cents": o["pricing"]["driver_payout_cents"]})
        result["schedule"] = sorted(items, key=lambda x: x["pickup_at"])
        return result
