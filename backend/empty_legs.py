# SPDX-License-Identifier: AGPL-3.0-only
"""Flash discounts on empty trips home (Requirements v5 MATCH-05).

After a drop-off at the airport a driver usually drives home empty. Here they
can list that empty trip at a discount instead:

1. Only a driver who just finished a trip to that airport (the ride-back
   anchor, within 30 minutes) and confirms they are still there can list.
   They choose the area they are heading to, 10/20/30% off, and how long to
   wait (30/45/60 minutes). One listing per driver at a time.
2. Riders booking from that airport see the listing: area, discount and the
   time it ends. No driver name, car or location is shown.
3. Every waiting request from that airport to that area, with a pickup before
   the listing ends, gets an offer from that driver at the discounted
   rate-card fare, marked as a flash discount. Requests already waiting get
   one right away; new requests get one as soon as they are booked. The rider
   accepts it like any other offer, and every normal check still applies
   (eligibility, availability, schedule conflicts, released rides,
   preferred-driver rules).
4. The first accepted offer ends the listing and the driver's other flash
   offers are withdrawn. The driver can end the listing at any time.

The driver still keeps the whole (discounted) fare; there is no commission.
"""
from datetime import timedelta

from .app import Problem, dt
from .community_market import fields, get_enum, new_id, request_id, breakdown, REVIEW_UNDER
from .pricing import ROUTES
from . import fair_fares, rate_cards

DISCOUNTS = (10, 20, 30)
WAITS = (30, 45, 60)
POLICY = "rideguru-flash-discounts-v1"


def flash_fare(regular, percent):
    return regular * (100 - percent) // 100


class EmptyLegs:
    # Listing ---------------------------------------------------------------
    def post_empty_leg(self, driver, body):
        fields(body, ("request_id", "anchor_id", "zone", "discount_percent", "wait_min", "at_airport"))
        key = (driver, "empty-leg", request_id(body["request_id"]))
        prior = self._action_keys.get(key)
        if prior:
            if prior[0] != body:
                raise Problem(409, "request_id reused with a different listing")
            return self._leg_owner_view(self._empty_legs[prior[1]])
        if driver not in self._profiles:
            raise Problem(403, "Approved synthetic driver required")
        anchor = self._requests.get(body["anchor_id"]) if isinstance(body["anchor_id"], str) else None
        if not anchor or anchor.get("driver") != driver:
            raise Problem(404, "Own airport drop-off not found")
        if anchor["status"] != "COMPLETED" or anchor["direction"] != "TO_AIRPORT" or \
                anchor["id"] not in {a["id"] for a in self.return_anchors(driver)}:
            raise Problem(409, "List an empty trip right after an airport drop-off (within 30 minutes)")
        if body["at_airport"] is not True:
            raise Problem(409, "Confirm you are still at the airport")
        if self._return_candidate_blocked(anchor):
            raise Problem(409, "This trip needs review first")
        zone = get_enum(body["zone"], ROUTES[anchor["airport"]], "zone")
        percent = body["discount_percent"]
        if type(percent) is not int or percent not in DISCOUNTS:
            raise Problem(400, "discount_percent must be 10, 20 or 30")
        wait = body["wait_min"]
        if type(wait) is not int or wait not in WAITS:
            raise Problem(400, "wait_min must be 30, 45 or 60")
        if any(l["driver"] == driver and l["status"] == "OPEN" for l in self._empty_legs.values()):
            raise Problem(409, "You already have an open listing; end it first")
        if not self.availability(driver)["effective"]:
            raise Problem(409, "Turn on availability first")
        now = self.clock()
        lid = new_id()
        self._empty_legs[lid] = {
            "id": lid, "driver": driver, "anchor": anchor["id"], "airport": anchor["airport"], "zone": zone,
            "discount_percent": percent, "created_at": now.isoformat(),
            "until": (now + timedelta(minutes=wait)).isoformat(), "status": "OPEN", "offers": {}}
        self._action_keys[key] = (dict(body), lid)
        self._event("EMPTY_LEG_LISTED", lid, driver)
        self._match_empty_legs()
        return self._leg_owner_view(self._empty_legs[lid])

    def end_empty_leg(self, driver, lid, body):
        fields(body, ("request_id",))
        request_id(body["request_id"])
        leg = self._empty_legs.get(lid)
        if not leg or leg["driver"] != driver:
            raise Problem(404, "Listing not found")
        if leg["status"] == "OPEN":
            self._close_leg(leg, "ENDED")
            self._event("EMPTY_LEG_ENDED", lid, driver)
        return self._leg_owner_view(leg)

    def my_empty_legs(self, driver):
        legs = [l for l in self._empty_legs.values() if l["driver"] == driver]
        return [self._leg_owner_view(l) for l in sorted(legs, key=lambda l: l["created_at"], reverse=True)[:5]]

    def empty_legs(self, airport=None, rider=None):
        """What riders see: open listings a booking from the airport could get."""
        out = []
        for l in self._empty_legs.values():
            if l["status"] != "OPEN" or (airport and l["airport"] != airport):
                continue
            if rider and self._rider_blocked(rider, l["driver"]):
                continue  # #94: a rider never sees a blocked driver's listings
            pickup = self._leg_probe_pickup(l)
            if pickup is None:
                continue  # paused: the driver can't take a ride right now
            out.append(self._leg_public_view(l, pickup))
        return sorted(out, key=lambda x: x["until"])

    # Views -----------------------------------------------------------------
    def _leg_price(self, leg, pickup):
        regular = fair_fares.suggested_fare(self._leg_probe(leg, pickup))
        flash = flash_fare(regular, leg["discount_percent"])
        return regular, flash

    def _leg_public_view(self, leg, pickup):
        regular, flash = self._leg_price(leg, pickup)
        return {"listing_id": leg["id"], "airport": leg["airport"], "zone": leg["zone"],
                "discount_percent": leg["discount_percent"], "until": leg["until"],
                "earliest_pickup_at": pickup.isoformat(),
                "regular_total_cents": breakdown(regular, leg["airport"], collection=self._display_collection())["total_cents"],
                "flash_total_cents": breakdown(flash, leg["airport"], collection=self._display_collection())["total_cents"],
                "vehicle": "SEDAN", "max_seats": 4, "max_bags": 4, "policy_version": POLICY}

    def _leg_owner_view(self, leg):
        offers = [self._offers[o] for o in leg["offers"].values() if o in self._offers]
        view = {"listing_id": leg["id"], "airport": leg["airport"], "zone": leg["zone"],
                "discount_percent": leg["discount_percent"], "until": leg["until"], "status": leg["status"],
                "offers_sent": len(offers), "policy_version": POLICY}
        taken = [o for o in offers if o["status"] == "ACCEPTED"]
        if taken:
            view["taken_ride_id"] = taken[0]["request"]
            view["driver_fare_cents"] = taken[0]["pricing"]["driver_fare_cents"]
        if leg["status"] == "OPEN":
            pickup = self._leg_probe_pickup(leg)
            view["paused"] = pickup is None
            if pickup:
                view["earliest_pickup_at"] = pickup.isoformat()
        return view

    # Matching --------------------------------------------------------------
    def _leg_probe_pickup(self, leg):
        """Earliest pickup (in 5-minute steps) this driver could still take, or None if paused."""
        now, until = self.clock(), dt(leg["until"])
        pickup = now.replace(second=0, microsecond=0) + timedelta(minutes=5)
        while pickup <= until:
            if self._available(leg["driver"], self._leg_probe(leg, pickup)):
                return pickup
            pickup += timedelta(minutes=5)
        return None

    def _leg_probe(self, leg, pickup):
        miles, minutes = ROUTES[leg["airport"]][leg["zone"]]
        return {"id": "probe-" + leg["id"], "airport": leg["airport"], "zone": leg["zone"],
                "direction": "FROM_AIRPORT", "pickup_at": pickup.isoformat(), "vehicle": "SEDAN",
                "seats": 1, "bags": 0, "distance_miles10": miles, "duration_min": minutes,
                "status": "REQUESTED", "rate_card_version": rate_cards.current(self.clock())["version"]}

    def _leg_wants(self, leg, r):
        if r["status"] != "REQUESTED" or r["direction"] != "FROM_AIRPORT":
            return False
        if r["airport"] != leg["airport"] or r["zone"] != leg["zone"] or r["id"] in leg["offers"]:
            return False
        if (r.get("sharing") or {}).get("status") == "MATCHED":
            return False  # a confirmed shared trip has closed its private offers
        if r.get("preferred_driver_id") and r["preferred_driver_id"] != leg["driver"]:
            return False  # preferred-driver rides keep their first round for that driver
        pickup = dt(r["pickup_at"])
        return self.clock() < pickup <= dt(leg["until"])

    def _match_empty_legs(self):
        for leg in self._empty_legs.values():
            if leg["status"] != "OPEN":
                continue
            for r in list(self._requests.values()):
                if not self._leg_wants(leg, r) or not self._available(leg["driver"], r):
                    continue
                driver = leg["driver"]
                if any(o["request"] == r["id"] and o["driver"] == driver and o["status"] in ("OFFERED", "REVIEW_REQUIRED")
                       for o in self._offers.values()):
                    leg["offers"][r["id"]] = None  # they already offered on this ride themselves
                    continue
                expires = min(dt(leg["until"]), dt(r["pickup_at"]))
                invite = next((i for i in self._invites.values()
                               if i["request"] == r["id"] and i["driver"] == driver and i["active"]), None)
                if invite:
                    invite["expires_at"] = max(invite["expires_at"], expires)
                else:
                    iid = new_id()
                    invite = self._invites[iid] = {"id": iid, "driver": driver, "request": r["id"],
                                                   "expires_at": expires, "active": True}
                regular = fair_fares.suggested_fare(r)
                fare = flash_fare(regular, leg["discount_percent"])
                oid = new_id()
                self._offers[oid] = {
                    "id": oid, "request": r["id"], "driver": driver, "invitation": invite["id"],
                    "status": "REVIEW_REQUIRED" if fare < REVIEW_UNDER else "OFFERED",
                    "pricing": {**breakdown(fare, r["airport"], regular, self._collection_for(driver, r)), "flash_discount_percent": leg["discount_percent"],
                                "regular_total_cents": breakdown(regular, r["airport"], collection=self._display_collection())["total_cents"],
                                "rate_card_version": rate_cards.for_ride(r)["version"]},
                    "expires_at": invite["expires_at"], "flash_listing": leg["id"]}
                leg["offers"][r["id"]] = oid
                self._event("FLASH_OFFER_CREATED", oid, driver)

    def _close_leg(self, leg, status):
        leg["status"] = status
        for oid in leg["offers"].values():
            o = self._offers.get(oid) if oid else None
            if o and o["status"] in ("OFFERED", "REVIEW_REQUIRED"):
                o["status"] = "WITHDRAWN"
                inv = self._invites.get(o["invitation"])
                if inv and not any(x["invitation"] == inv["id"] and x["id"] != o["id"] and
                                   x["status"] in ("OFFERED", "REVIEW_REQUIRED") for x in self._offers.values()):
                    inv["active"] = False

    def _refresh_empty_legs(self):
        now = self.clock()
        for leg in self._empty_legs.values():
            if leg["status"] != "OPEN":
                continue
            if any(oid and (self._offers.get(oid) or {}).get("status") == "ACCEPTED" for oid in leg["offers"].values()):
                self._close_leg(leg, "TAKEN")
            elif dt(leg["until"]) <= now:
                self._close_leg(leg, "EXPIRED")
        self._match_empty_legs()
