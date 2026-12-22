# SPDX-License-Identifier: AGPL-3.0-only
"""Change the drop-off before or during a ride (#93).

The rider previews the new drop-off and its price, then sends it. The assigned driver accepts or
declines. On accept, the route, the estimate and the locked price change together (in the
signed-in pilot, the test authorization is updated to the new total); on decline, or if the
driver doesn't answer, the original ride stays as it was. Stale versions are refused.

Only for point-to-point city rides (not airport rides, whose price and corridor are fixed, and
not shared rides, whose route is planned with other riders). The new price keeps the driver's
accepted markup over the rate card: new fare = accepted fare x new suggested / old suggested,
rounded up, so a longer trip pays more and a shorter one less.

Cross-lane: pricing and dispatch (Codex, #54). Additive only; nothing else is repriced.
"""
from copy import deepcopy

from . import fair_fares, places_geo, rate_cards
from .app import Problem
from .community_market import ZONES, breakdown

CHANGEABLE = ("ASSIGNED", "IN_PROGRESS")


def ceildiv(a, b):
    return -(-a // b)


class DropoffChange:
    """Mixed into CommunityMarket. State lives on the ride as r["dropoff_change"]."""

    def _dropoff_quote(self, r, body):
        if r["status"] not in CHANGEABLE:
            raise Problem(409, "The drop-off can be changed once a driver is assigned and until the ride ends")
        if r.get("direction") != "CITY" or not r.get("pickup_point") or not r.get("dropoff_point"):
            raise Problem(409, "The drop-off can't be changed on an airport ride; contact support")
        if r.get("sharing"):
            raise Problem(409, "The drop-off can't be changed on a shared ride")
        new = places_geo.point(body.get("destination"), "destination")
        area = places_geo.area_of(new)
        if area not in ZONES:
            raise Problem(400, "Choose a new drop-off in the city, not at an airport")
        if (new["lat"], new["lon"]) == (r["dropoff_point"]["lat"], r["dropoff_point"]["lon"]):
            raise Problem(400, "That is already the drop-off")
        miles10, minutes = places_geo.estimate(r["pickup_point"], new)
        miles10 += r.get("stop_extra_miles10", 0)
        minutes += r.get("stop_extra_minutes", 0)
        old = r["locked_pricing"]
        old_suggested = fair_fares.suggested_fare(r)
        changed = {**r, "distance_miles10": miles10, "duration_min": minutes}
        suggested = fair_fares.suggested_fare(changed)
        fare = ceildiv(old["driver_fare_cents"] * suggested, max(1, old_suggested))
        pricing = {**breakdown(fare, None, suggested, old.get("collection")),
                   "rate_card_version": old.get("rate_card_version", rate_cards.for_ride(r)["version"])}
        return {"destination": new, "destination_zone": area, "distance_miles10": miles10, "duration_min": minutes,
                "pricing": pricing, "previous_total_cents": old["total_cents"], "new_total_cents": pricing["total_cents"],
                "difference_cents": pricing["total_cents"] - old["total_cents"]}

    def propose_dropoff(self, uid, rid, body):
        """POST /requests/{id}/dropoff-change {request_id, expected_version, destination, preview?}."""
        preview = body.get("preview", False)
        if not isinstance(preview, bool):
            raise Problem(400, "preview must be true or false")
        core = {k: v for k, v in body.items() if k != "preview"}

        def operation(r):
            quote = self._dropoff_quote(r, body)
            if preview:
                return {**self._receipt(r), "dropoff_change": {**quote, "status": "PREVIEW"}}
            r["dropoff_change"] = {**quote, "status": "PENDING", "proposed_at": self.clock().isoformat()}
            r["version"] += 1
            self._event("DROPOFF_CHANGE_PROPOSED", rid, uid)
            return {**self._receipt(r), "dropoff_change": deepcopy(r["dropoff_change"])}
        if preview:
            # A preview changes nothing and keeps no retry key.
            r = self._requests.get(rid)
            if not r or r["passenger"] != uid:
                raise Problem(404, "Ride not found")
            return operation(r)
        return self._mutate(uid, rid, "dropoff-change", core, ("destination",), operation)

    def answer_dropoff(self, uid, rid, body):
        """POST /requests/{id}/dropoff-change/answer {request_id, expected_version, accept} (assigned driver)."""
        def operation(r):
            change = r.get("dropoff_change")
            if not isinstance(body["accept"], bool):
                raise Problem(400, "accept must be true or false")
            if not change or change["status"] != "PENDING":
                raise Problem(409, "No drop-off change is waiting")
            if r["status"] not in CHANGEABLE:
                raise Problem(409, "The ride has ended")
            now = self.clock().isoformat()
            if body["accept"]:
                r.update(dropoff_point=deepcopy(change["destination"]), destination_zone=change["destination_zone"],
                         distance_miles10=change["distance_miles10"], duration_min=change["duration_min"],
                         locked_pricing=deepcopy(change["pricing"]))
                change.update(status="ACCEPTED", answered_at=now)
                self._after_reprice(r)
                self._event("DROPOFF_CHANGED", rid, uid)
            else:
                change.update(status="DECLINED", answered_at=now)
                self._event("DROPOFF_CHANGE_DECLINED", rid, uid)
            r["version"] += 1
            return {**self._receipt(r), "dropoff_change": deepcopy(change)}
        return self._mutate(uid, rid, "dropoff-answer", body, ("accept",), operation)

    def withdraw_dropoff(self, uid, rid, body):
        """POST /requests/{id}/dropoff-change/withdraw {request_id, expected_version} (rider)."""
        def operation(r):
            change = r.get("dropoff_change")
            if not change or change["status"] != "PENDING":
                raise Problem(409, "No drop-off change is waiting")
            change.update(status="WITHDRAWN", answered_at=self.clock().isoformat())
            r["version"] += 1
            self._event("DROPOFF_CHANGE_WITHDRAWN", rid, uid)
            return {**self._receipt(r), "dropoff_change": deepcopy(change)}
        return self._mutate(uid, rid, "dropoff-withdraw", body, (), operation)

    def _after_reprice(self, r):
        """Hook: the signed-in pilot moves the test authorization to the new total."""
