# SPDX-License-Identifier: AGPL-3.0-only
"""Personal and Business travel for riders.

- Two profiles. Personal is always there. Business has a company name, an optional
  expense code, how the rider prefers to pay for work rides (their own business
  card, or company billing once the company has an account), and whether work
  rides are the default when booking.
- Every ride can be tagged Personal or Business (with a short purpose) before or
  after it happens, until 30 days after drop-off. The tag shows on the invoice.
- A business statement for any period lists the completed business rides, with
  invoice numbers, totals, tips, purposes and expense codes, for an expense report.
- Rewards: one RideGuru point per whole dollar of completed rides. A preview:
  there is nothing to redeem yet, and points never change a fare.

Test mode only: the payment preference is a label on the ride. It doesn't move
money or change how the ride is paid (payments are their own lane, issue #54).
Company names and codes are what the rider types; no real company accounts.
"""
import re
from datetime import timedelta

from .app import Problem, dt
from .driver_statement import PERIODS, _tip_cents, payment_status, period_range
from .subscriptions import HOUSTON
from .trip_live import invoice_number

POLICY_VERSION = "rideguru-travel-profiles-v1"
PROFILES = ("PERSONAL", "BUSINESS")
BUSINESS_PAY = ("BUSINESS_CARD", "COMPANY_BILLING")
TAG_WINDOW = timedelta(days=30)
TEXT = re.compile(r"[^\x00-\x1f\x7f]{1,60}")
CODE = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._/-]{0,23}")
POINTS_PER_DOLLAR = 1


def _text(value, name, pattern=TEXT, optional=False):
    if optional and value in (None, ""):
        return None
    if not isinstance(value, str) or not pattern.fullmatch(value.strip()):
        raise Problem(400, f"{name} is not valid")
    return value.strip()


class TravelProfiles:
    """Mixed into the market."""

    def _rider_rides(self, uid):
        rides = [r for r in self._requests.values() if r["passenger"] == uid]
        seen = {r["id"] for r in rides}
        rides += [r for r in self._archived().rides(passenger=uid) if r["id"] not in seen]
        return rides

    def travel_profiles(self, uid):
        saved = self._travel_profiles.get(uid) or {}
        done = [r for r in self._rider_rides(uid) if r["status"] == "COMPLETED" and r.get("locked_pricing")]
        cents = sum(r["locked_pricing"]["total_cents"] for r in done)
        return {"profiles": [{"kind": "PERSONAL", "label": "Personal"},
                             *([{"kind": "BUSINESS", "label": "Business", **saved["business"]}] if saved.get("business") else [])],
                "default": saved.get("default", "PERSONAL"),
                "rewards": {"points": cents // 100 * POINTS_PER_DOLLAR, "completed_rides": len(done),
                            "note": "Preview: one point per dollar of completed rides. Nothing to redeem yet."},
                "policy_version": POLICY_VERSION}

    def save_business_profile(self, uid, body):
        from .community_market import fields
        fields(body, ("request_id", "company", "expense_code", "pay_with", "default"))
        company = _text(body["company"], "Company")
        code = _text(body["expense_code"], "Expense code", CODE, optional=True)
        if body["pay_with"] not in BUSINESS_PAY:
            raise Problem(400, "pay_with must be BUSINESS_CARD or COMPANY_BILLING")
        if body["default"] not in PROFILES:
            raise Problem(400, "default must be PERSONAL or BUSINESS")

        def operation():
            self._travel_profiles[uid] = {"passenger": uid, "default": body["default"],
                                          "business": {"company": company, "expense_code": code, "pay_with": body["pay_with"]},
                                          "updated_at": self.clock().isoformat()}
            return 200, self.travel_profiles(uid)
        return self._once(uid, "travel-profile", "travel-profile-save", body, operation)

    def remove_business_profile(self, uid, body):
        from .community_market import fields
        fields(body, ("request_id",))

        def operation():
            self._travel_profiles.pop(uid, None)
            return 200, self.travel_profiles(uid)
        return self._once(uid, "travel-profile", "travel-profile-remove", body, operation)

    def _booking_profile(self, uid, value):
        """The Personal/Business snapshot for a new booking, or a 400/409 before anything is booked.
        Company details are copied, so later profile edits never change this trip (#112)."""
        if not isinstance(value, dict) or set(value) != {"profile", "purpose"} or value["profile"] not in PROFILES:
            raise Problem(400, "trip_profile needs profile (PERSONAL or BUSINESS) and purpose")
        if value["profile"] == "PERSONAL":
            return {"profile": "PERSONAL", "purpose": None}
        business = (self._travel_profiles.get(uid) or {}).get("business")
        if not business:
            raise Problem(409, "Add a business profile first, or book as Personal")
        return {"profile": "BUSINESS", "purpose": _text(value["purpose"], "Purpose", optional=True),
                "company": business["company"], "expense_code": business["expense_code"], "pay_with": business["pay_with"]}

    def tag_ride(self, uid, rid, body):
        from .community_market import fields
        fields(body, ("request_id", "profile", "purpose"))
        r = self._requests.get(rid)
        if not r or r["passenger"] != uid:
            raise Problem(404, "Ride not found")
        if body["profile"] not in PROFILES:
            raise Problem(400, "profile must be PERSONAL or BUSINESS")
        business = (self._travel_profiles.get(uid) or {}).get("business")
        if body["profile"] == "BUSINESS" and not business:
            raise Problem(409, "Add a business profile first")
        purpose = _text(body["purpose"], "Purpose", optional=True) if body["profile"] == "BUSINESS" else None
        if r["status"] in ("CANCELLED", "EXPIRED"):
            raise Problem(409, "This ride was cancelled")
        if r.get("completed_at") and self.clock() - dt(r["completed_at"]) > TAG_WINDOW:
            raise Problem(409, "Rides can be tagged until 30 days after drop-off")

        def operation():
            r["trip_profile"] = {"profile": body["profile"], "purpose": purpose,
                                 **({"company": business["company"], "expense_code": business["expense_code"],
                                     "pay_with": business["pay_with"]} if body["profile"] == "BUSINESS" else {})}
            # A label only: the fare, the payer and anything already paid stay as they are. Kept on record.
            self._event("TRIP_PROFILE_" + body["profile"], rid, uid)
            return 200, {"ride_id": rid, **r["trip_profile"]}
        return self._once(uid, rid, "trip-profile", body, operation)

    def business_statement(self, uid, period):
        if period not in PERIODS:
            raise Problem(404, "Unknown statement period")
        today = self.clock().astimezone(HOUSTON).date()
        start, end = period_range(period, today)
        rows = []
        for r in self._rider_rides(uid):
            tag = r.get("trip_profile") or {}
            if r["status"] != "COMPLETED" or tag.get("profile") != "BUSINESS" or not r.get("locked_pricing"):
                continue
            day = dt(r["completed_at"]).astimezone(HOUSTON).date()
            if not start <= day <= end:
                continue
            p = r["locked_pricing"]
            tip = _tip_cents(r)
            payments = getattr(self, "_payments", None)
            status = payment_status(r, payments[r["id"]]["state"]) if payments and r["id"] in payments else payment_status(r)
            frm, to = self._route_areas(r)
            rows.append({"date": day.isoformat(), "ride_id": r["id"], "invoice_number": invoice_number(r),
                         "from_area": frm, "to_area": to, "total_cents": p["total_cents"], "tip_cents": tip, "payment_status": status,
                         "tax_cents": p.get("tax_cents", 0), "purpose": tag.get("purpose"), "company": tag.get("company"),
                         "expense_code": tag.get("expense_code"), "pay_with": tag.get("pay_with")})
        rows.sort(key=lambda x: x["date"])
        return {"period": period, "from": start.isoformat(), "to": end.isoformat(), "rides": rows,
                "total_cents": sum(x["total_cents"] + x["tip_cents"] for x in rows),
                "tip_cents": sum(x["tip_cents"] for x in rows),
                # what the rider has actually paid, and what is still owed (not yet a settled expense)
                "paid_cents": sum(x["total_cents"] + x["tip_cents"] for x in rows if x["payment_status"] == "PAID"),
                "outstanding_cents": sum(x["total_cents"] + x["tip_cents"] for x in rows if x["payment_status"] == "PENDING"),
                "policy_version": POLICY_VERSION}

    @staticmethod
    def _route_areas(r):
        if r["direction"] == "CITY":
            return r["zone"], r.get("destination_zone")
        if r["direction"] == "TO_AIRPORT":
            return r["zone"], r.get("airport")
        return r.get("airport"), r["zone"]
