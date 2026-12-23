# SPDX-License-Identifier: AGPL-3.0-only
"""Book a ride for another consenting adult (#133). Synthetic accounts only.

The booker proposes a trip for another adult who has their own passenger account. Nothing is
requested from drivers and nothing is charged until that person (the traveler) accepts.

    PENDING -> ACCEPTED            (the ride is created as the traveler's own, through the usual
                                    booking path: itineraries.submit)
    PENDING -> DECLINED | REVOKED (by the booker) | EXPIRED

Roles stay separate:
- booker: arranges it, sees the price first, can withdraw it while it's pending, and gets only
  the updates the traveler agrees to share (status, pickup time, driver's first name and car,
  and the final total), never the PIN, the live location, messages or contact details. Sharing
  ends when the trip ends: from then on only the final status and total.
- traveler: rides it, accepts or declines, pays (in this first scope), holds the pickup PIN,
  live trip, contact, safety and sharing, and is the only one who can change or cancel it, using
  the ride's own actions. They can stop sharing with the booker at any time.

Rules:
- The traveler is another passenger account, not the booker. At most 10 pending proposals per booker.
- Pickup and drop-off are points (as the apps send them). The quote for the chosen class is shown
  in the proposal and stored. If, at acceptance, the most the ride could cost has gone up, accepting
  is refused and the booker sends a fresh proposal: consent always covers the price that was shown.
- A proposal expires 24 hours after it's made, or 60 minutes before pickup, whichever is first. A
  pickup sooner than that can't be proposed: the traveler books it themselves.
- Booker-only choices that would bind the traveler are not accepted: a chosen driver, a business
  profile, or how to pay. The traveler can add a Personal/Business profile and how to pay when
  accepting, which only they are authorized to choose.
- Every write takes request_id and, for an existing proposal, expected_version. Accepting twice is
  idempotent: the same ride.
"""
from copy import deepcopy
from datetime import timedelta

from . import itineraries
from .app import Problem, dt
from .community_market import fields, new_id, request_id

ITINERARY = {"pickup_at", "return_at", "vehicle", "seats", "bags", "origin", "destination"}
ITINERARY_OPTIONAL = {"experience", "price_mode", "comfort", "pickup_note"}
TTL = timedelta(hours=24)
LEAD = timedelta(minutes=60)
MAX_PENDING = 10
ENDED = ("COMPLETED", "CANCELLED", "EXPIRED")


class GuestBookings:
    """Mixed into CommunityMarket. Persisted in self._guest_bookings."""

    def _traveler_id(self, who):
        if not isinstance(who, str) or not 1 <= len(who) <= 80:
            raise Problem(400, "Say who is riding")
        if self._role(who) == "passenger":
            uid = who
        else:
            by_name = getattr(self, "_account_by_name", None)
            account = by_name(who.strip().lower()) if by_name else None
            uid = account["id"] if account else None
        if not uid or self._role(uid) != "passenger" or self._guest_gone(uid):
            raise Problem(404, "No rider account with that name. They need their own RideGuru account.")
        return uid

    def _guest_gone(self, uid):
        check = getattr(self, "_deleted", None)
        return bool(check and check(uid))

    def _guest_expire(self):
        now = self.clock()
        for g in self._guest_bookings.values():
            if g["status"] == "PENDING" and (dt(g["expires_at"]) <= now or self._guest_gone(g["traveler"]) or self._guest_gone(g["booker"])):
                g.update(status="EXPIRED", decided_at=now.isoformat(), version=g["version"] + 1)

    def _guest_quote(self, booker, itinerary):
        q = self.quote(booker, {"pickup": itinerary["origin"], "dropoff": itinerary["destination"], "pickup_at": itinerary["pickup_at"]})
        option = next((o for o in q["options"] if o["vehicle"] == itinerary["vehicle"]), None)
        if not option:
            raise Problem(400, "That ride class isn't offered for this trip")
        return {"vehicle": option["vehicle"], "name": option["name"], "suggested_total_cents": option["suggested_total_cents"],
                "max_total_cents": option["max_total_cents"], "round_trip": itinerary["return_at"] is not None}

    def propose_guest_booking(self, booker, body):
        fields(body, ("request_id", "traveler", "itinerary"))
        key = (booker, "guest", "guest-propose", request_id(body["request_id"]))
        prior = self._action_keys.get(key)
        if prior:
            if prior[0] != body:
                raise Problem(409, "Request ID reused with different details")
            return 200, deepcopy(prior[1])
        self._admit_action(booker, "guest-propose")
        self._guest_expire()
        traveler = self._traveler_id(body["traveler"])
        if traveler == booker:
            raise Problem(409, "This is for booking someone else. Book your own ride as usual.")
        it = body["itinerary"]
        if not isinstance(it, dict) or not ITINERARY <= set(it) <= ITINERARY | ITINERARY_OPTIONAL:
            raise Problem(400, "Itinerary needs pickup and drop-off points, pickup time, return time (or null), class, seats and bags. "
                               "A chosen driver, business profile or payment is the rider's choice.")
        if it["pickup_at"] is None:
            raise Problem(400, "Choose a pickup time")
        now = self.clock()
        pickup = dt(it["pickup_at"])
        if pickup - LEAD <= now:
            raise Problem(409, "Too soon to book for someone else: they can book this ride themselves")
        if sum(g["booker"] == booker and g["status"] == "PENDING" for g in self._guest_bookings.values()) >= MAX_PENDING:
            raise Problem(409, f"You have {MAX_PENDING} bookings waiting for an answer")
        price = self._guest_quote(booker, it)
        g = {"id": new_id(), "booker": booker, "traveler": traveler, "itinerary": deepcopy(it), "price_shown": price,
             "status": "PENDING", "share_updates": False, "consent_version": 1,
             "created_at": now.isoformat(), "expires_at": min(now + TTL, pickup - LEAD).isoformat(),
             "decided_at": None, "ride_ids": [], "version": 1, "synthetic": True}
        self._guest_bookings[g["id"]] = g
        self._event("GUEST_BOOKING_PROPOSED", g["id"], booker)
        view = self._guest_view(g, booker)
        self._action_keys[key] = (deepcopy(body), deepcopy(view))
        return 201, view

    def _guest_get(self, gid, uid, as_role):
        self._guest_expire()
        g = self._guest_bookings.get(gid)
        if not g or g[as_role] != uid:
            raise Problem(404, "Booking not found")
        return g

    def _guest_once(self, uid, gid, action, body):
        key = (uid, gid, action, request_id(body["request_id"]))
        prior = self._action_keys.get(key)
        if prior:
            if prior[0] != body:
                raise Problem(409, "Request ID reused with different details")
            return key, deepcopy(prior[1])
        self._admit_action(uid, action)
        return key, None

    def answer_guest_booking(self, traveler, gid, body):
        allowed = {"request_id", "expected_version", "accept", "share_updates", "trip_profile", "pay_with"}
        if not isinstance(body, dict) or not {"request_id", "expected_version", "accept"} <= set(body) <= allowed:
            raise Problem(400, "Expected request_id, expected_version, accept; optional share_updates, trip_profile, pay_with")
        key, prior = self._guest_once(traveler, gid, "guest-answer", body)
        if prior:
            return prior
        if not isinstance(body["accept"], bool) or not isinstance(body.get("share_updates", False), bool):
            raise Problem(400, "accept and share_updates must be true or false")
        g = self._guest_get(gid, traveler, "traveler")
        if g["status"] != "PENDING":
            raise Problem(409, "This booking is " + g["status"].lower())
        if body["expected_version"] != g["version"]:
            raise Problem(409, "This booking changed; refresh")
        now = self.clock().isoformat()
        if not body["accept"]:
            g.update(status="DECLINED", decided_at=now, version=g["version"] + 1)
            self._event("GUEST_BOOKING_DECLINED", gid, traveler)
            return self._guest_done(key, body, g, traveler)
        price = self._guest_quote(g["booker"], g["itinerary"])
        if price["max_total_cents"] > g["price_shown"]["max_total_cents"]:
            raise Problem(409, "The price went up since it was shown. Ask for a fresh booking.")
        command = {**deepcopy(g["itinerary"]), "request_id": "guest-" + gid.replace("-", "")[:32]}
        for k in ("trip_profile", "pay_with"):
            if k in body:
                command[k] = body[k]
        status, made = itineraries.submit(self, traveler, command)     # the traveler's own booking, checked as usual
        for rid in made["ride_ids"]:
            r = self._requests.get(rid)
            if r is not None:
                r["booked_by"] = g["booker"]
                r["guest_booking"] = gid
        g.update(status="ACCEPTED", decided_at=now, ride_ids=list(made["ride_ids"]), itinerary_id=made["id"],
                 share_updates=body.get("share_updates", False), version=g["version"] + 1)
        self._event("GUEST_BOOKING_ACCEPTED", gid, traveler)
        return self._guest_done(key, body, g, traveler)

    def revoke_guest_booking(self, booker, gid, body):
        fields(body, ("request_id", "expected_version"))
        key, prior = self._guest_once(booker, gid, "guest-revoke", body)
        if prior:
            return prior
        g = self._guest_get(gid, booker, "booker")
        if g["status"] == "ACCEPTED":
            raise Problem(409, "They've accepted: it's their ride now. Ask them to change or cancel it.")
        if g["status"] != "PENDING":
            raise Problem(409, "This booking is " + g["status"].lower())
        if body["expected_version"] != g["version"]:
            raise Problem(409, "This booking changed; refresh")
        g.update(status="REVOKED", decided_at=self.clock().isoformat(), version=g["version"] + 1)
        self._event("GUEST_BOOKING_REVOKED", gid, booker)
        return self._guest_done(key, body, g, booker)

    def guest_sharing(self, traveler, gid, body):
        fields(body, ("request_id", "expected_version", "share_updates"))
        key, prior = self._guest_once(traveler, gid, "guest-sharing", body)
        if prior:
            return prior
        if not isinstance(body["share_updates"], bool):
            raise Problem(400, "share_updates must be true or false")
        g = self._guest_get(gid, traveler, "traveler")
        if g["status"] != "ACCEPTED":
            raise Problem(409, "Sharing is set when you accept")
        if body["expected_version"] != g["version"]:
            raise Problem(409, "This booking changed; refresh")
        g.update(share_updates=body["share_updates"], consent_version=g["consent_version"] + 1, version=g["version"] + 1)
        return self._guest_done(key, body, g, traveler)

    def _guest_done(self, key, body, g, uid):
        view = self._guest_view(g, uid)
        self._action_keys[key] = (deepcopy(body), deepcopy(view))
        return view

    def guest_bookings(self, uid):
        self._guest_expire()
        mine = sorted((g for g in self._guest_bookings.values() if uid in (g["booker"], g["traveler"])),
                      key=lambda g: g["created_at"], reverse=True)[:100]
        return {"sent": [self._guest_view(g, uid) for g in mine if g["booker"] == uid],
                "received": [self._guest_view(g, uid) for g in mine if g["traveler"] == uid]}

    # ---- views ----
    def _guest_name(self, uid):
        """A name to show the other party: never an account ID."""
        a = getattr(self, "_accounts", {}).get(uid) or {}
        if a.get("display_name"):
            return a["display_name"]
        if a.get("username"):
            return a["username"]
        head, _, tail = uid.partition("-")
        return (head.capitalize() + " " + tail.upper()) if len(tail) <= 2 else head.capitalize()

    def _guest_view(self, g, uid):
        it = g["itinerary"]
        booker = g["booker"] == uid
        v = {"id": g["id"], "you_are": "BOOKER" if booker else "TRAVELER", "status": g["status"], "version": g["version"],
             "booker_name": self._guest_name(g["booker"]), "traveler_name": self._guest_name(g["traveler"]),
             "pickup_at": it["pickup_at"], "return_at": it["return_at"], "vehicle": it["vehicle"], "seats": it["seats"], "bags": it["bags"],
             "pickup_label": (it["origin"] or {}).get("label"), "dropoff_label": (it["destination"] or {}).get("label"),
             "price_shown": deepcopy(g["price_shown"]), "expires_at": g["expires_at"], "created_at": g["created_at"],
             "decided_at": g["decided_at"], "share_updates": g["share_updates"], "ride_ids": list(g["ride_ids"]) if not booker else [],
             "rides": [], "synthetic": True}
        if not booker:
            v["pickup_note"] = it.get("pickup_note")
        if g["status"] == "ACCEPTED" and (not booker or g["share_updates"]):
            v["rides"] = [self._guest_ride(rid, booker) for rid in g["ride_ids"]]
        return v

    def _guest_ride(self, rid, booker):
        r = self._requests.get(rid)
        if r is None:
            return {"status": "ENDED", "total_cents": None}       # archived: the trip is over
        total = (r.get("locked_pricing") or {}).get("total_cents")
        row = {"status": r["status"], "total_cents": total if r["status"] == "COMPLETED" else None}
        if not booker:
            row["ride_id"] = rid
        if r["status"] in ENDED:
            return row                      # sharing ends when the trip ends: final status and total only
        row["pickup_at"] = r["pickup_at"]
        if r.get("driver") and r["status"] in ("ASSIGNED", "IN_PROGRESS"):
            card = self.driver_card(r["driver"], r)
            car = card.get("vehicle") or {}
            row["driver_first_name"] = self._guest_name(r["driver"]).split(" ")[0]
            row["car"] = " ".join(str(car[k]) for k in ("color", "make", "model") if car.get(k)) or None   # no plate
        return row

    def _booked_by(self, ride, view):
        """For the traveler's own ride list: who arranged it, by name."""
        if ride.get("booked_by"):
            view["booked_by_name"] = self._guest_name(ride["booked_by"])
        return view
