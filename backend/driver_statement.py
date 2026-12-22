# SPDX-License-Identifier: AGPL-3.0-only
"""Driver earnings statement (upgrade brief, Phase C): where the money went, by period.

GET /driver/statement/<period> gives a driver their completed trips in one period with
fares, tips, card fees, subscription dues, trip miles and weekly totals, plus one row per
trip for a tax export. Car costs depend on the driver's own per-mile setting, which stays
on their device, so the statement returns miles and the app works out costs and true net.

Read only: it reports money the payment code already recorded and moves none.
Synthetic data in this sandbox; RideGuru gives no tax advice.
"""
from datetime import date, timedelta

from .app import Problem
from .subscriptions import FREE_DAYS, HOUSTON, dues_for, local_day

POLICY_VERSION = "rideguru-driver-statement-v1"
PERIODS = ("week", "month", "quarter", "year", "last-year")
APP_FEE_PERCENT = 5  # payment_choice.APP_FEE_PERCENT: what direct pay saved


def period_range(period, today):
    if period == "week":
        return today - timedelta(days=6), today
    if period == "month":
        return today - timedelta(days=29), today
    if period == "quarter":
        return today - timedelta(days=89), today
    if period == "year":
        return date(today.year, 1, 1), today
    if period == "last-year":
        return date(today.year - 1, 1, 1), date(today.year - 1, 12, 31)
    raise Problem(404, "Unknown statement period")


def _tip_cents(r):
    tip = r.get("tip") or {}
    return tip["amount_cents"] if tip.get("status") in ("PAID", "DIRECT") else 0


def ends(r):
    """Areas only: a statement never carries a rider's exact pickup or drop-off."""
    if r.get("direction") == "CITY":
        return r.get("zone") or "", r.get("destination_zone") or ""
    if r.get("direction") == "TO_AIRPORT":
        return r.get("zone") or "", r.get("airport") or ""
    return r.get("airport") or "", r.get("zone") or ""


def trip_row(r):
    p = r.get("locked_pricing") or {}
    collection = p.get("collection") or "IN_APP"
    fare = p.get("driver_fare_cents", p.get("driver_payout_cents", 0))
    card_fee = p.get("app_fee_cents", 0)
    start, end = ends(r)
    return {"ride_id": r["id"], "date": local_day(r["completed_at"]).isoformat(), "completed_at": r["completed_at"],
            "from_area": start, "to_area": end,
            "collection": collection, "fare_cents": fare, "tip_cents": _tip_cents(r), "card_fee_cents": card_fee,
            "direct_pay_saved_cents": (p.get("total_cents", fare) * APP_FEE_PERCENT + 99) // 100 if collection == "DIRECT" else 0,
            "owed_to_coop_cents": p.get("owed_to_coop_cents", 0),
            "miles10": r.get("distance_miles10") or 0, "minutes": r.get("duration_min") or 0}


def build(rides, period, today):
    """rides: every completed ride of one driver (any time); dues need the first one."""
    start, end = period_range(period, today)
    done = sorted((r for r in rides if r.get("completed_at")), key=lambda r: r["completed_at"])
    first_day = local_day(done[0]["completed_at"]) if done else None
    free_until = first_day + timedelta(days=FREE_DAYS - 1) if first_day else None
    rows = [trip_row(r) for r in done if start <= local_day(r["completed_at"]) <= end]
    per_day = {}
    for row in rows:
        per_day[row["date"]] = per_day.get(row["date"], 0) + 1
    dues = {d: 0 if date.fromisoformat(d) <= free_until else dues_for(n) for d, n in per_day.items()}
    total = lambda key: sum(row[key] for row in rows)
    weeks = {}
    for row in rows:
        day = date.fromisoformat(row["date"])
        monday = (day - timedelta(days=day.weekday())).isoformat()
        w = weeks.setdefault(monday, {"week_of": monday, "trips": 0, "fares_cents": 0, "tips_cents": 0, "fees_cents": 0, "miles10": 0})
        w["trips"] += 1
        w["fares_cents"] += row["fare_cents"]
        w["tips_cents"] += row["tip_cents"]
        w["fees_cents"] += row["card_fee_cents"]
        w["miles10"] += row["miles10"]
    for d, cents in dues.items():
        day = date.fromisoformat(d)
        weeks[(day - timedelta(days=day.weekday())).isoformat()]["fees_cents"] += cents
    gross = total("fare_cents") + total("tip_cents")
    return {"period": period, "from": start.isoformat(), "to": end.isoformat(),
            "trips": len(rows), "miles10": total("miles10"), "trip_minutes": total("minutes"),
            "fares_cents": total("fare_cents"), "tips_cents": total("tip_cents"), "gross_cents": gross,
            "card_fees_cents": total("card_fee_cents"), "dues_cents": sum(dues.values()),
            "net_before_car_costs_cents": gross - total("card_fee_cents") - sum(dues.values()),
            "direct_rides": sum(1 for row in rows if row["collection"] == "DIRECT"),
            "direct_pay_saved_cents": total("direct_pay_saved_cents"),
            "owed_to_coop_cents": total("owed_to_coop_cents"),
            "weeks": sorted(weeks.values(), key=lambda w: w["week_of"], reverse=True),
            "rows": list(reversed(rows)),
            "policy_version": POLICY_VERSION, "synthetic": True}


class DriverStatement:
    """Mixed into the market: GET /driver/statement/<period> for drivers."""

    def driver_statement(self, uid, period):
        if self._role(uid) != "driver":
            raise Problem(404, "Endpoint unavailable")
        if period not in PERIODS:
            raise Problem(404, "Unknown statement period")
        rides = [r for r in self._archived().rides(driver=uid, status="COMPLETED") + list(self._requests.values())
                 if r.get("driver") == uid and r["status"] == "COMPLETED"]
        seen, unique = set(), []
        for r in rides:
            if r["id"] not in seen:
                seen.add(r["id"])
                unique.append(self._requests.get(r["id"], r))
        return build(unique, period, self.clock().astimezone(HOUSTON).date())
