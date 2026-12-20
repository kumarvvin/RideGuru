# SPDX-License-Identifier: AGPL-3.0-only
"""Driver subscription (Requirements v5, DRV-15): how RideGuru is funded without commission.

One rule covers both the "daily pass" and the "per-trip" options: a small fee per
completed trip, never more than the daily pass in one Houston day, nothing on days
the driver does not drive, and the first FREE_DAYS free from the first completed
trip. Dues are computed from completed rides, so there is nothing to keep in sync.
Sandbox prices; the co-op sets real prices from pilot data.
"""
from collections import Counter
from datetime import timedelta
from zoneinfo import ZoneInfo

from .app import Problem, dt

POLICY_VERSION = "rideguru-subscription-v1"
PER_TRIP_CENTS = 150
DAILY_CAP_CENTS = 1000
FREE_DAYS = 30
HOUSTON = ZoneInfo("America/Chicago")


def local_day(stamp):
    return dt(stamp).astimezone(HOUSTON).date()


def dues_for(trips):
    return min(trips * PER_TRIP_CENTS, DAILY_CAP_CENTS)


def statement(completed_at, today):
    """Dues by Houston day for one driver, from completed trip timestamps."""
    per_day = Counter(local_day(s) for s in completed_at)
    since = min(per_day) if per_day else None
    free_until = since + timedelta(days=FREE_DAYS - 1) if since else None

    def day(d):
        trips = per_day.get(d, 0)
        free = since is not None and d <= free_until
        return {"date": d.isoformat(), "trips": trips, "free": free, "dues_cents": 0 if free else dues_for(trips)}

    window = [today - timedelta(days=n) for n in range(30)]
    last30 = [day(d) for d in window]
    return {
        "policy_version": POLICY_VERSION,
        "per_trip_cents": PER_TRIP_CENTS, "daily_cap_cents": DAILY_CAP_CENTS, "free_days": FREE_DAYS,
        "member_since": since.isoformat() if since else None,
        "free_until": free_until.isoformat() if free_until else None,
        "today": day(today),
        "last_30_days": {"trips": sum(d["trips"] for d in last30), "days_driven": sum(1 for d in last30 if d["trips"]),
                         "dues_cents": sum(d["dues_cents"] for d in last30)},
        "recent_days": [d for d in last30 if d["trips"]][:14],
        "total_dues_cents": sum(0 if since and d <= free_until else dues_for(n) for d, n in per_day.items()),
        "synthetic": True,
    }


class DriverSubscriptions:
    """Mixed into the market: GET /subscription for drivers."""

    def subscription(self, uid):
        if self._role(uid) != "driver":
            raise Problem(404, "Endpoint unavailable")
        stamps = [r["completed_at"] for r in self._archived().rides(driver=uid, status="COMPLETED") + list(self._requests.values())
                  if r.get("driver") == uid and r["status"] == "COMPLETED" and r.get("completed_at")]
        return statement(stamps, self.clock().astimezone(HOUSTON).date())
