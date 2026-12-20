# SPDX-License-Identifier: AGPL-3.0-only
"""Public cost ledger: what running RideGuru costs and what drivers' dues bring in.

Anyone can read it, signed in or not (GET /public/ledger). It holds no names,
trips or per-driver amounts: only totals.

The budget lines and bounties below are EXAMPLES for the test version, to be
replaced by the owner with real quotes and paid invoices. Income is computed
from the test rides on this server with the driver subscription policy.
"""
from datetime import date, timedelta

from .subscriptions import DAILY_CAP_CENTS, FREE_DAYS, HOUSTON, PER_TRIP_CENTS, dues_for, local_day

POLICY = "rideguru-public-ledger-v1"

# Monthly operating budget (example figures, cents). "kind" says how it's paid.
BUDGET = (
    {"area": "Technology", "item": "Cloud hosting and database (with a spending cap)", "cents": 40000, "kind": "SERVICE"},
    {"area": "Technology", "item": "Maps and routing (open data, self-hosted)", "cents": 15000, "kind": "SERVICE"},
    {"area": "Technology", "item": "Text messages and masked calls", "cents": 30000, "kind": "SERVICE"},
    {"area": "Technology", "item": "App store accounts", "cents": 1000, "kind": "SERVICE"},
    {"area": "Compliance", "item": "Accounting and tax filing (freelance)", "cents": 60000, "kind": "BOUNTY"},
    {"area": "Compliance", "item": "City and state permits, legal review (monthly share)", "cents": 50000, "kind": "BOUNTY"},
    {"area": "Safety", "item": "Insurance program administration", "cents": 50000, "kind": "SERVICE"},
    {"area": "Safety", "item": "Security review", "cents": 40000, "kind": "BOUNTY"},
    {"area": "People", "item": "Rider and driver support shifts", "cents": 80000, "kind": "BOUNTY"},
)

# Open tasks anyone can pick up, paid on completion (examples).
BOUNTIES = (
    {"id": "B-101", "title": "Review the Spanish text in both apps", "cents": 15000, "skill": "Spanish, UX writing", "status": "OPEN"},
    {"id": "B-102", "title": "List Houston and Texas permits a driver cooperative needs", "cents": 40000, "skill": "Legal research", "status": "OPEN"},
    {"id": "B-103", "title": "Accessibility audit of the rider app", "cents": 30000, "skill": "Accessibility", "status": "OPEN"},
    {"id": "B-104", "title": "Prepare the quarterly sales and franchise tax filing", "cents": 50000, "skill": "Accounting (CPA)", "status": "OPEN"},
    {"id": "B-105", "title": "Weekend support shift (8 hours)", "cents": 16000, "skill": "Customer support", "status": "OPEN"},
)

# Proposed rule (owner to confirm): the service keeps running while dues cover costs.
HEALTHY = 100  # percent of monthly costs covered
WARNING = 50


class PublicLedger:
    """Mixed into the market."""

    def public_ledger(self):
        now = self.clock()
        today = now.astimezone(HOUSTON).date()
        since = today - timedelta(days=29)
        per_driver = {}
        archive = self._archived()
        for driver, day, n in archive.completed_counts(since.isoformat()):
            day = date.fromisoformat(day)
            if day <= today:
                per_driver.setdefault(driver, {}).setdefault(day, 0)
                per_driver[driver][day] += n
        for r in self._requests.values():
            if r["status"] == "COMPLETED" and r.get("driver") and r.get("completed_at"):
                day = local_day(r["completed_at"])
                if since <= day <= today:
                    per_driver.setdefault(r["driver"], {}).setdefault(day, 0)
                    per_driver[r["driver"]][day] += 1
        # The first 30 days after a driver's first trip are free.
        firsts = {d: date.fromisoformat(day) for d, day in archive.first_days().items()}
        for r in self._requests.values():
            if r["status"] == "COMPLETED" and r.get("driver") and r.get("completed_at"):
                day = local_day(r["completed_at"])
                firsts[r["driver"]] = min(firsts.get(r["driver"], day), day)
        income = 0
        free_trips = 0
        trips = 0
        for driver, days in per_driver.items():
            for day, n in days.items():
                trips += n
                if day < firsts[driver] + timedelta(days=FREE_DAYS):
                    free_trips += n
                else:
                    income += dues_for(n)
        costs = sum(b["cents"] for b in BUDGET)
        coverage = round(income * 100 / costs) if costs else 0
        status = "FUNDED" if coverage >= HEALTHY else "AT_RISK" if coverage >= WARNING else "UNDERFUNDED"
        areas = {}
        for b in BUDGET:
            areas[b["area"]] = areas.get(b["area"], 0) + b["cents"]
        return {
            "policy_version": POLICY, "synthetic": True, "as_of": now.isoformat(), "example_budget": True,
            "monthly_costs_cents": costs, "budget": [dict(b) for b in BUDGET],
            "by_area": [{"area": a, "cents": c} for a, c in areas.items()],
            "last_30_days": {"income_cents": income, "trips": trips, "free_trips": free_trips,
                             "drivers": len(per_driver)},
            "coverage_percent": coverage, "status": status,
            "rule": {"healthy_percent": HEALTHY, "warning_percent": WARNING, "proposed": True},
            "dues": {"per_trip_cents": PER_TRIP_CENTS, "daily_cap_cents": DAILY_CAP_CENTS},
            "trips_needed_per_month": -(-costs // PER_TRIP_CENTS),
            "bounties": [dict(b) for b in BOUNTIES],
        }
