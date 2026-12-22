# SPDX-License-Identifier: AGPL-3.0-only
"""How a ride is paid: through the app, or straight to the driver.

Some drivers can't take card payments, and some riders would rather pay cash.

- Each driver chooses how they get paid (PAY-01):
  - DIRECT: "bookings only". The rider pays the driver (cash, Zelle, Venmo,
    Cash App...) when they get in or when they get out.
  - IN_APP: "bookings with payment". The driver requests payment in the app,
    the rider pays there, and the app keeps 5% for card costs.
  - EITHER (default): whatever the rider chose.
- Each rider chooses how they'll pay when booking: IN_APP, DIRECT or EITHER.
  A driver who only takes one way isn't invited to a ride that needs the other.
- The rider's price is the same either way: the fare plus itemized trip
  insurance and airport fee (see community_market.breakdown). On DIRECT rides
  the driver keeps everything and owes the co-op those pass-through costs,
  which are added to their next subscription bill.
- Every ride still gets the electronic receipt Texas requires, listing the
  trip and an itemization of the total fare paid (Occupations Code 2402.105).

Money is simulated in the quick demo: "Pay" records a payment, nothing is
charged. Signed-in mode keeps its existing checkout until real payments support
the choice (payments lane), so PAYMENT_CHOICE is off there.
"""
from .app import Problem, dt
from .community_market import fields, get_enum, request_id

SETTINGS = ("IN_APP", "DIRECT", "EITHER")
DIRECT_METHODS = ("CASH", "ZELLE", "VENMO", "CASH_APP", "OTHER")
POLICY = "rideguru-payment-choice-v1"


def resolve(rider, driver):
    """The one way this pair can settle a ride, or None if they can't."""
    rider, driver = rider or "EITHER", driver or "EITHER"
    if "IN_APP" in (rider, driver):
        return None if "DIRECT" in (rider, driver) else "IN_APP"
    if "DIRECT" in (rider, driver):
        return "DIRECT"
    return "IN_APP"


class PaymentChoice:
    PAYMENT_CHOICE = True

    # Settings ---------------------------------------------------------------
    def payment_settings(self, driver, body=None):
        if driver not in self._profiles:
            raise Problem(403, "Approved synthetic driver required")
        current = self._pay_settings.get(driver, {"collect": "EITHER", "direct_methods": ["CASH"], "version": 0})
        if body is None:
            return dict(current, policy_version=POLICY)
        if not self.PAYMENT_CHOICE:
            raise Problem(409, "Payment choice is in the quick demo for now")
        fields(body, ("request_id", "collect", "direct_methods", "expected_version"))
        request_id(body["request_id"])
        if body["expected_version"] != current["version"]:
            raise Problem(409, "Settings changed; reload and try again")
        collect = get_enum(body["collect"], SETTINGS, "collect")
        methods = body["direct_methods"]
        if not isinstance(methods, list) or not methods and collect != "IN_APP" or \
                len(set(methods)) != len(methods) or any(m not in DIRECT_METHODS for m in methods):
            raise Problem(400, "Choose at least one way riders can pay you directly")
        self._pay_settings[driver] = {"collect": collect, "direct_methods": list(methods), "version": current["version"] + 1}
        self._event("PAYMENT_SETTINGS_CHANGED", driver, driver)
        self._recheck(driver)
        return dict(self._pay_settings[driver], policy_version=POLICY)

    def _driver_collect(self, driver):
        return self._pay_settings.get(driver, {}).get("collect", "EITHER")

    def _collection_for(self, driver, ride):
        """IN_APP or DIRECT for this driver and ride; None where the choice is off."""
        if not self.PAYMENT_CHOICE:
            return None
        return resolve(ride.get("pay_with"), self._driver_collect(driver))

    def _collection_ok(self, driver, ride):
        if not self.PAYMENT_CHOICE:
            return True
        locked = (ride.get("locked_pricing") or {}).get("collection")
        if locked:  # a backup driver keeps the payment way the rider already agreed to
            return self._driver_collect(driver) in ("EITHER", locked)
        return resolve(ride.get("pay_with"), self._driver_collect(driver)) is not None

    def _display_collection(self):
        """Riders' totals don't depend on how they pay; this picks the matching formula."""
        return "IN_APP" if self.PAYMENT_CHOICE else None

    # During and after the ride ---------------------------------------------
    def _paid_ride(self, rid, uid, role):
        r = self._requests.get(rid)
        if not r or (role == "driver" and r.get("driver") != uid) or (role == "passenger" and r["passenger"] != uid):
            raise Problem(404, "Ride not found")
        if r["status"] not in ("IN_PROGRESS", "COMPLETED"):
            raise Problem(409, "Payment is settled once the rider is in the car")
        return r

    def mark_collected(self, driver, rid, body):
        """DIRECT: the driver records that the rider paid them, at pickup or drop-off."""
        fields(body, ("request_id", "method", "moment"))
        request_id(body["request_id"])
        r = self._paid_ride(rid, driver, "driver")
        if r["locked_pricing"].get("collection") != "DIRECT":
            raise Problem(409, "This ride is paid in the app")
        method = get_enum(body["method"], DIRECT_METHODS, "method")
        moment = get_enum(body["moment"], ("PICKUP", "DROPOFF"), "moment")
        if r.get("collection_status") == "COLLECTED":
            return self._request_view(r)
        r.update(collection_status="COLLECTED", collected_method=method, collected_moment=moment,
                 collected_at=self.clock().isoformat(), version=r["version"] + 1)
        self._event("DIRECT_PAYMENT_RECORDED", rid, driver)
        return self._request_view(r)

    def request_payment(self, driver, rid, body):
        """IN_APP: the driver asks the rider to pay in the app (at pickup or at the end)."""
        fields(body, ("request_id",))
        request_id(body["request_id"])
        r = self._paid_ride(rid, driver, "driver")
        if r["locked_pricing"].get("collection") != "IN_APP":
            raise Problem(409, "This rider pays you directly")
        if r.get("collection_status") in ("REQUESTED", "PAID"):
            return self._request_view(r)
        r.update(collection_status="REQUESTED", payment_requested_at=self.clock().isoformat(), version=r["version"] + 1)
        self._event("PAYMENT_REQUESTED", rid, driver)
        return self._request_view(r)

    def pay_in_app(self, rider, rid, body):
        """IN_APP: the rider pays (simulated: recorded, nothing is charged)."""
        fields(body, ("request_id",))
        request_id(body["request_id"])
        r = self._paid_ride(rid, rider, "passenger")
        if r["locked_pricing"].get("collection") != "IN_APP":
            raise Problem(409, "You pay this driver directly")
        if r.get("collection_status") == "PAID":
            return self._request_view(r)
        r.update(collection_status="PAID", paid_at=self.clock().isoformat(), version=r["version"] + 1)
        self._settle_tip(r)  # a tip added during the ride is paid with the fare
        self._settle_extras(r)  # #95: waiting and approved tolls too
        self._event("SIMULATED_IN_APP_PAYMENT", rid, rider)
        return self._request_view(r)

    def collections(self, driver):
        """The driver's money by payment type, and what they owe the co-op from direct-pay rides."""
        if driver not in self._profiles:
            raise Problem(403, "Approved synthetic driver required")
        done = [r for r in self._archived().rides(driver=driver, status="COMPLETED") + list(self._requests.values())
                if r.get("driver") == driver and r["status"] == "COMPLETED" and r.get("locked_pricing", {}).get("collection")]
        direct = [r for r in done if r["locked_pricing"]["collection"] == "DIRECT"]
        in_app = [r for r in done if r["locked_pricing"]["collection"] == "IN_APP"]
        total = lambda rows, key: sum(r["locked_pricing"][key] for r in rows)
        return {"direct_rides": len(direct), "collected_directly_cents": total(direct, "total_cents"),
                "owed_to_coop_cents": total(direct, "owed_to_coop_cents"),
                "unconfirmed_direct_rides": sum(1 for r in direct if r.get("collection_status") != "COLLECTED"),
                "in_app_rides": len(in_app), "in_app_payout_cents": total(in_app, "driver_payout_cents"),
                "app_fees_cents": total(in_app, "app_fee_cents"),
                "unpaid_in_app_rides": sum(1 for r in in_app if r.get("collection_status") != "PAID"),
                "app_fee_percent": 5, **self._tips_for(done), "policy_version": POLICY}
