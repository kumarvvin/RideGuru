# SPDX-License-Identifier: AGPL-3.0-only
"""Driver businesses: an owner's own customers, bookings and calendar (quick demo).

A driver with regular clients turns on My business. Their customers join with the
owner's code and can book them directly ("only this driver" or "this driver first").
The owner can also enter a ride for a customer, which the rider confirms before it is
booked. The calendar shows the next 7 days with the drive between rides.
Synthetic data only; no messages leave the machine.
"""
import re
from copy import deepcopy
from datetime import datetime, time, timedelta
from hashlib import sha256
import secrets
from zoneinfo import ZoneInfo

from .app import Problem, dt, integer
from .community_market import fields, get_enum, new_id, request_id
from .community_recovery import reposition_minutes, travel_end, start as ride_start
from . import fair_fares, itineraries, rate_cards
from .city_routes import estimate
from .community_experience import CAPACITY
from .pricing import ROUTES

HOUSTON = ZoneInfo("America/Chicago")
POLICIES = {"ONLY": "PREFERRED_ONLY", "FIRST": "PREFERRED_FIRST"}
MARKETPLACE = ("OWN_ONLY", "FILL_GAPS")
DEFAULTS = {"name": None, "booking_days": 7, "notice_minutes": 120, "buffer_minutes": 15,
            "max_rides_per_day": 13, "marketplace": "FILL_GAPS", "workdays": [0, 1, 2, 3, 4, 5],
            "start": "04:00", "end": "21:00", "version": 0}
LIMITS = {"booking_days": (1, 7), "notice_minutes": (30, 1440), "buffer_minutes": (0, 60),
          "max_rides_per_day": (1, 20)}
NOTE_MAX = 200
CUSTOMER_LIMIT = 2000
PROPOSAL_DAYS = 7
PROPOSAL_WAIT = timedelta(hours=2)
LIVE = ("ASSIGNED", "IN_PROGRESS")
PAGE_MAX = 50
JOIN_TRIES_PER_HOUR = 10
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"   # no 0/O or 1/I


def _clock(value, name):
    if not isinstance(value, str) or not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", value):
        raise Problem(400, f"{name} must be HH:MM")
    return value


def code_for(driver):
    """Stable, short invite code; synthetic, not a secret (quick demo)."""
    return "RG-" + sha256(("rideguru-business:" + driver).encode()).hexdigest()[:6].upper()


def random_code():
    """A business invite code that can't be worked out from the driver's ID (signed-in pilot, #116)."""
    return "RG-" + "".join(secrets.choice(CODE_ALPHABET) for _ in range(8))


class DriverBusiness:
    BUSINESS = True
    # Signed-in pilot (#116): codes are random and can be replaced, joining needs the rider's
    # explicit consent, and an owner-proposed ride goes through the rider's normal checkout.
    RANDOM_CODES = False
    CONSENT_REQUIRED = False
    CHECKOUT_PROPOSALS = False

    def _invite_code(self, driver):
        return self._businesses.get(driver, {}).get("invite_code") or code_for(driver)

    def _need_business_mode(self):
        if not getattr(self, "BUSINESS", True):
            raise Problem(409, "Driver businesses are in the quick demo for now")

    # ---------- routes ----------
    def _business_route(self, uid, role, method, path, body):
        """Routes for driver businesses; None when the path isn't one of them."""
        if role == "driver":
            if path == "/business" and method in ("GET", "POST"):
                return 200, self.business(uid, body if method == "POST" else None)
            if path == "/business/customers" and method == "GET":
                return 200, self.customers(uid)
            if path == "/business/customers/search" and method == "POST":
                return 200, self.search_customers(uid, body)
            if path == "/business/invite-code/rotate" and method == "POST":
                return 200, self.rotate_code(uid, body)
            m = re.fullmatch(r"/business/customers/([a-z0-9][a-z0-9_-]{1,63})/note", path)
            if m and method == "POST":
                return 200, self.customer_note(uid, m.group(1), body)
            if path == "/business/calendar" and method == "GET":
                return 200, self.calendar(uid)
            if path == "/business/blocks" and method == "POST":
                return 201, self.block_time(uid, body)
            m = re.fullmatch(r"/business/blocks/([a-f0-9-]{36})/remove", path)
            if m and method == "POST":
                return 200, self.unblock(uid, m.group(1), body)
            if path == "/business/rides" and method == "GET":
                return 200, self.proposals(uid, role)
            if path == "/business/rides" and method == "POST":
                return 201, self.propose_ride(uid, body)
            m = re.fullmatch(r"/business/rides/([a-f0-9-]{36})/withdraw", path)
            if m and method == "POST":
                return 200, self.answer_proposal(uid, role, m.group(1), "withdraw", body)
        if role == "passenger":
            if path == "/my-drivers" and method == "GET":
                return 200, self.my_drivers(uid)
            if path == "/my-drivers" and method == "POST":
                return self.join_driver(uid, body)
            m = re.fullmatch(r"/my-drivers/([a-z0-9][a-z0-9_-]{1,63})/leave", path)
            if m and method == "POST":
                return 200, self.leave_driver(uid, m.group(1), body)
            if path == "/ride-proposals" and method == "GET":
                return 200, self.proposals(uid, role)
            m = re.fullmatch(r"/ride-proposals/([a-f0-9-]{36})/(confirm|decline)", path)
            if m and method == "POST":
                return 200, self.answer_proposal(uid, role, m.group(1), m.group(2), body)
        return None

    # ---------- settings ----------
    def business(self, driver, body=None):
        self._need_business_mode()
        if driver not in self._profiles:
            raise Problem(403, "Approved synthetic driver profile required")
        current = {**DEFAULTS, **self._businesses.get(driver, {})}
        if body is None:
            customers = [c for c in self._customers.values() if c["driver"] == driver]
            current.pop("invite_code", None)
            return {**deepcopy(current), "driver_id": driver, "invite_code": self._invite_code(driver),
                    "enabled": driver in self._businesses, "customers": len(customers)}
        fields(body, ("request_id", "name", "booking_days", "notice_minutes", "buffer_minutes",
                      "max_rides_per_day", "marketplace", "workdays", "start", "end", "expected_version"))
        key = (driver, "business", request_id(body["request_id"]))
        prior = self._action_keys.get(key)
        if prior:
            if prior[0] != body:
                raise Problem(409, "Request ID reused with different settings")
            return deepcopy(prior[1])
        self._admit_action(driver, "business")
        if integer(body["expected_version"], 0, 1_000_000, "expected_version") != current["version"]:
            raise Problem(409, "Business settings changed; refresh")
        name = body["name"]
        if not isinstance(name, str) or not 2 <= len(name.strip()) <= 60:
            raise Problem(400, "Business name must be 2 to 60 characters")
        row = {"name": name.strip()}
        for k, (lo, hi) in LIMITS.items():
            row[k] = integer(body[k], lo, hi, k.replace("_", " "))
        row["marketplace"] = get_enum(body["marketplace"], MARKETPLACE, "marketplace")
        days = body["workdays"]
        if not isinstance(days, list) or not days or len(set(days)) != len(days) or any(type(d) is not int or not 0 <= d <= 6 for d in days):
            raise Problem(400, "workdays must be distinct numbers 0 (Monday) to 6 (Sunday)")
        row["workdays"] = sorted(days)
        row["start"], row["end"] = _clock(body["start"], "start"), _clock(body["end"], "end")
        if row["start"] >= row["end"]:
            raise Problem(400, "Working hours must end after they start")
        row["version"] = current["version"] + 1
        if self.RANDOM_CODES:
            row["invite_code"] = current.get("invite_code") or random_code()
        self._businesses[driver] = row
        self._expire_market()
        self._event("BUSINESS_UPDATED", driver, driver)
        result = self.business(driver)
        self._action_keys[key] = (deepcopy(body), deepcopy(result))
        return result

    def _rules(self, driver):
        return {**DEFAULTS, **self._businesses.get(driver, {})}

    def _within_hours(self, driver, ride):
        rules = self._rules(driver)
        local = ride_start(ride).astimezone(HOUSTON)
        hhmm = local.strftime("%H:%M")
        return local.weekday() in rules["workdays"] and rules["start"] <= hhmm <= rules["end"]

    def _rides_on_day(self, driver, when, exclude=None):
        day = when.astimezone(HOUSTON).date()
        return [r for r in self._requests.values() if r.get("driver") == driver and r["id"] != exclude
                and r["status"] in LIVE + ("COMPLETED",) and ride_start(r).astimezone(HOUSTON).date() == day]

    def _blocked(self, driver, ride):
        a = ride_start(ride)
        b = a + timedelta(minutes=ride["duration_min"])
        return any(x["driver"] == driver and dt(x["start"]) < b and a < dt(x["end"]) for x in self._blocks.values())

    def _buffer_clash(self, driver, ride):
        """True when this ride and one the owner already has don't leave the drive between them plus
        the owner's own buffer: the same sum the calendar shows (end + drive + buffer <= next start).
        The buffer is on top of the drive and the turnaround, never instead of them (#114)."""
        gap = timedelta(minutes=self._rules(driver)["buffer_minutes"])
        a0 = ride_start(ride)
        a1 = a0 + timedelta(minutes=ride["duration_min"])
        for r in self._requests.values():
            if r.get("driver") != driver or r["id"] == ride.get("id") or r["status"] not in LIVE:
                continue
            b0, b1 = ride_start(r), travel_end(r, self.clock())
            if b1 <= a0:
                first, second, end, nxt = r, ride, b1, a0
            elif a1 <= b0:
                first, second, end, nxt = ride, r, a1, b0
            else:
                return True   # they overlap
            drive = reposition_minutes(first, second)
            if drive is None or end + timedelta(minutes=drive) + gap > nxt:
                return True
        return False

    def _owner_unavailable(self, driver, ride):
        """Why the owner can't take this ride of their own customer's, or None when dispatch would
        give it to them right now: the same rules and checks as dispatch (#113)."""
        probe = {**ride, "id": ride.get("id") or "proposal-probe", "status": "REQUESTED",
                 "preferred_driver_id": driver, "preferred_policy": "PREFERRED_ONLY"}
        rules = self._rules(driver)
        if hasattr(self, "_preference_consent") and not self._preference_consent(driver):
            return "Turn on 'Riders can request me' first"   # signed-in pilot: the driver's own opt-in
        if self._blocked(driver, probe):
            return "That time is blocked on your calendar"
        if len(self._rides_on_day(driver, ride_start(probe), probe["id"])) >= rules["max_rides_per_day"]:
            return "That day is at your daily ride limit"
        if not self._within_hours(driver, probe):
            return "That pickup is outside your working hours"
        if not self._available(driver, probe):
            return "You aren't free for that trip: another ride, travel time, your car or a review hold"
        return None

    # ---------- dispatch hooks, called from CommunityMarket ----------
    def _business_ok(self, driver, ride):
        """False when the owner's business rules keep this ride away from them."""
        preferred = ride.get("preferred_driver_id")
        if ride.get("preferred_policy") == "PREFERRED_ONLY" and driver != preferred:
            return False
        if driver not in self._businesses:
            return True
        rules = self._rules(driver)
        if preferred != driver and rules["marketplace"] == "OWN_ONLY":
            return False
        if self._blocked(driver, ride):
            return False
        if len(self._rides_on_day(driver, ride_start(ride), ride["id"])) >= rules["max_rides_per_day"]:
            return False
        if not self._within_hours(driver, ride):
            return False
        if self._buffer_clash(driver, ride):
            return False
        return True

    def _owner_booked(self, driver, ride):
        """The owner's own customer booked them: no need to be switched online."""
        return ride.get("preferred_driver_id") == driver and driver in self._businesses

    def _business_candidates(self, ride, round_number, candidates):
        preferred = ride.get("preferred_driver_id")
        if (ride.get("preferred_policy") == "PREFERRED_FIRST" and ride["status"] == "REQUESTED"
                and round_number == 1 and preferred in candidates):
            return [preferred]
        return candidates

    def _preferred(self, rider, driver, policy, pickup_at):
        """Validate a rider's choice of one of their drivers at booking time."""
        if driver is None and policy is None:
            return None
        if not isinstance(driver, str) or policy not in POLICIES:
            raise Problem(400, "driver_policy must be ONLY or FIRST with a driver_id")
        if (driver + "|" + rider) not in self._customers:
            raise Problem(409, "Add this driver under My drivers first")
        if self._rider_blocked(rider, driver):
            raise Problem(409, "You blocked this driver. Unblock them in Account first")
        rules = self._rules(driver)
        pickup = dt(pickup_at)
        if pickup > self.clock() + timedelta(days=rules["booking_days"]):
            raise Problem(409, f"This driver takes bookings up to {rules['booking_days']} days ahead")
        if pickup < self.clock() + timedelta(minutes=rules["notice_minutes"]) and policy == "ONLY":
            hours = rules["notice_minutes"] / 60
            raise Problem(409, f"This driver needs {hours:g} hours' notice")
        return driver, POLICIES[policy]

    # ---------- customers ----------
    def _customer_view(self, c, owner_view):
        rides = self._archived().rides(driver=c["driver"], passenger=c["rider"]) + [
            r for r in self._requests.values() if r.get("driver") == c["driver"] and r["passenger"] == c["rider"]]
        done = [r for r in rides if r["status"] == "COMPLETED"]
        view = {"rider_id": c["rider"], "joined_at": c["joined_at"], "rides": len(done),
                "upcoming": sum(1 for r in rides if r["status"] in LIVE),
                "last_ride_at": max((r["completed_at"] for r in done), default=None), "version": c["version"]}
        if owner_view:
            view.update(note=c.get("note", ""), tags=list(c.get("tags", [])))
        return view

    def customers(self, driver):
        self._need_business_mode()
        rows = [self._customer_view(c, True) for c in self._customers.values() if c["driver"] == driver]
        return sorted(rows, key=lambda c: c["rider_id"])

    def search_customers(self, driver, body):
        """One page of the owner's own customers (#116): filtered on rider ID, the owner's note and
        tags, at most PAGE_MAX a page. Ride counts are worked out in one pass for that page only."""
        self._need_business_mode()
        fields(body, ("query", "after", "limit"))
        query, after = body["query"], body["after"]
        if not isinstance(query, str) or len(query) > 40:
            raise Problem(400, "Search is at most 40 characters")
        if after is not None and (not isinstance(after, str) or len(after) > 64):
            raise Problem(400, "Invalid page cursor")
        limit = integer(body["limit"], 1, PAGE_MAX, "limit")
        q = query.strip().lower()
        mine = sorted((c for c in self._customers.values() if c["driver"] == driver), key=lambda c: c["rider"])
        total = len(mine)
        if q:
            mine = [c for c in mine if q in c["rider"].lower() or q in c.get("note", "").lower()
                    or any(q in t.lower() for t in c.get("tags", []))]
        matched = len(mine)
        if after is not None:
            mine = [c for c in mine if c["rider"] > after]
        page = mine[:limit]
        riders = {c["rider"] for c in page}
        stats = {r: {"rides": 0, "upcoming": 0, "last": None} for r in riders}
        archived = self._archived().rides(driver=driver) if riders else []
        for r in archived + [r for r in self._requests.values() if r.get("driver") == driver]:
            s = stats.get(r["passenger"])
            if s is None:
                continue
            if r["status"] == "COMPLETED":
                s["rides"] += 1
                s["last"] = max(filter(None, (s["last"], r.get("completed_at"))), default=None)
            elif r["status"] in LIVE:
                s["upcoming"] += 1
        rows = [{"rider_id": c["rider"], "joined_at": c["joined_at"], "rides": stats[c["rider"]]["rides"],
                 "upcoming": stats[c["rider"]]["upcoming"], "last_ride_at": stats[c["rider"]]["last"],
                 "version": c["version"], "note": c.get("note", ""), "tags": list(c.get("tags", []))} for c in page]
        return {"customers": rows, "total": total, "matched": matched,
                "next_after": page[-1]["rider"] if len(mine) > limit else None}

    def rotate_code(self, driver, body):
        """A new invite code; the old one stops working. Customers who already joined stay."""
        self._need_business_mode()
        fields(body, ("request_id",))
        key = (driver, "rotate-code", request_id(body["request_id"]))
        prior = self._action_keys.get(key)
        if prior:
            return deepcopy(prior[1])
        if not self.RANDOM_CODES:
            raise Problem(409, "Quick demo codes don't change")
        if driver not in self._businesses:
            raise Problem(409, "Turn on My business first")
        self._admit_action(driver, "rotate-code")
        self._businesses[driver]["invite_code"] = random_code()
        self._event("BUSINESS_CODE_ROTATED", driver, driver)
        result = {"invite_code": self._businesses[driver]["invite_code"]}
        self._action_keys[key] = (deepcopy(body), deepcopy(result))
        return result

    def customer_note(self, driver, rider, body):
        self._need_business_mode()
        fields(body, ("request_id", "note", "tags", "expected_version"))
        c = self._customers.get(driver + "|" + rider)
        if not c:
            raise Problem(404, "Customer not found")
        note, tags = body["note"], body["tags"]
        if not isinstance(note, str) or len(note) > NOTE_MAX:
            raise Problem(400, f"Notes are at most {NOTE_MAX} characters; no health, payment or ID details")
        if not isinstance(tags, list) or len(tags) > 5 or any(not isinstance(t, str) or not 1 <= len(t) <= 20 for t in tags):
            raise Problem(400, "Up to 5 tags of 1 to 20 characters")
        key = (driver, rider, "customer-note", request_id(body["request_id"]))
        prior = self._action_keys.get(key)
        if prior:
            if prior[0] != body:
                raise Problem(409, "Request ID reused")
            return deepcopy(prior[1])
        if integer(body["expected_version"], 1, 1_000_000, "expected_version") != c["version"]:
            raise Problem(409, "Customer changed; refresh")
        c.update(note=note.strip(), tags=[t.strip() for t in tags], version=c["version"] + 1)
        result = self._customer_view(c, True)
        self._action_keys[key] = (deepcopy(body), deepcopy(result))
        return result

    def my_drivers(self, rider):
        self._need_business_mode()
        rows = []
        for c in self._customers.values():
            if c["rider"] == rider:
                rules = self._rules(c["driver"])
                rows.append({"driver_id": c["driver"], "business_name": rules["name"] or "Driver",
                             "booking_days": rules["booking_days"], "notice_minutes": rules["notice_minutes"],
                             "joined_at": c["joined_at"], "rides": self._customer_view(c, False)["rides"]})
        return sorted(rows, key=lambda r: r["business_name"])

    def join_driver(self, rider, body):
        self._need_business_mode()
        fields(body, ("request_id", "code", "consent") if "consent" in body or self.CONSENT_REQUIRED else ("request_id", "code"))
        key = (rider, "join-driver", request_id(body["request_id"]))
        prior = self._action_keys.get(key)
        if prior:
            return 200, deepcopy(prior[1])
        if self.CONSENT_REQUIRED and body.get("consent") is not True:
            raise Problem(400, "Agree that this driver's business sees your rides with them and can propose rides")
        hour_ago = (self.clock() - timedelta(hours=1)).isoformat()
        if sum(1 for k in self._action_keys if k[0] == rider and k[1] == "join-miss" and k[2] >= hour_ago) >= JOIN_TRIES_PER_HOUR:
            raise Problem(429, "Too many codes tried. Try again in an hour.")
        code = body["code"].strip().upper() if isinstance(body["code"], str) else None
        owner = next((d for d in self._businesses if self._invite_code(d) == code), None)
        if not owner:
            # Returned, not raised, so the attempt is kept and counted towards the hourly limit.
            self._event("JOIN_CODE_REJECTED", rider, rider)
            self._action_keys[(rider, "join-miss", self.clock().isoformat(), key[2])] = ({}, {})   # kept across restarts
            return 404, {"error": "No business uses that code. Check it with your driver."}
        ident = owner + "|" + rider
        if ident not in self._customers:
            if sum(1 for c in self._customers.values() if c["driver"] == owner) >= CUSTOMER_LIMIT:
                raise Problem(409, "This business has reached its customer limit")
            self._customers[ident] = {"driver": owner, "rider": rider, "joined_at": self.clock().isoformat(),
                                      "note": "", "tags": [], "version": 1,
                                      **({"consent_at": self.clock().isoformat()} if body.get("consent") is True else {})}
            self._event("CUSTOMER_JOINED", owner, rider)
        result = self.my_drivers(rider)
        self._action_keys[key] = (deepcopy(body), deepcopy(result))
        return 200, result

    def leave_driver(self, rider, driver, body):
        self._need_business_mode()
        fields(body, ("request_id",))
        request_id(body["request_id"])
        if self._customers.pop(driver + "|" + rider, None):
            self._event("CUSTOMER_LEFT", driver, rider)
            # Leaving withdraws consent: rides the owner proposed and the rider hasn't answered go too.
            for p in self._proposals.values():
                if p["driver"] == driver and p["rider"] == rider and p["status"] == "PROPOSED":
                    p.update(status="WITHDRAWN", version=p["version"] + 1)
                    self._event("RIDE_PROPOSAL_WITHDRAWN", p["id"], rider)
        return self.my_drivers(rider)

    # ---------- the owner books a ride for a customer ----------
    def _proposal_view(self, p, owner_view):
        view = {k: deepcopy(p[k]) for k in ("id", "status", "origin_id", "destination_id", "pickup_at",
                                            "vehicle", "seats", "bags", "fare_cents", "suggested_cents", "expires_at", "ride_ids", "version")}
        view["origin_label"] = itineraries.PLACES[p["origin_id"]]["label"]
        view["destination_label"] = itineraries.PLACES[p["destination_id"]]["label"]
        view["driver_id"] = p["driver"]
        view["business_name"] = self._rules(p["driver"])["name"] or "Driver"
        if owner_view:
            view["rider_id"] = p["rider"]
        if p.get("unavailable_reason"):
            view["unavailable_reason"] = p["unavailable_reason"]
        return view

    def _expire_proposals(self):
        now = self.clock()
        for p in self._proposals.values():
            if p["status"] == "PROPOSED" and (dt(p["expires_at"]) <= now or dt(p["pickup_at"]) <= now):
                p.update(status="EXPIRED", version=p["version"] + 1)
            elif p["status"] == "AWAITING_PAYMENT":
                self._settle_checkout_proposal(p)

    def _settle_checkout_proposal(self, p):
        """Signed-in pilot: CONFIRMED once the rider has paid and every ride is the owner's; UNAVAILABLE
        if the rider cancels or the owner's offer lapses first. Never shown as booked before that."""
        rides = [self._requests.get(rid) for rid in p["ride_ids"]]
        if all(r and r.get("driver") == p["driver"] and r["status"] not in ("REQUESTED", "CANCELLED", "EXPIRED") for r in rides):
            p.update(status="CONFIRMED", version=p["version"] + 1)
            return
        now = self.clock()
        offered = lambda r: any(o["request"] == r["id"] and o["driver"] == p["driver"] and o["status"] == "OFFERED"
                                and o["expires_at"] > now for o in self._offers.values())
        if any(not r or r["status"] in ("CANCELLED", "EXPIRED") or (r["status"] == "REQUESTED" and not offered(r)) for r in rides):
            self._undo_proposal_rides(p, [r for r in rides if r], "The ride wasn't paid for in time")

    def propose_ride(self, driver, body):
        self._need_business_mode()
        fields(body, ("request_id", "rider_id", "origin_id", "destination_id", "pickup_at", "vehicle", "seats", "bags", "fare_cents"))
        key = (driver, "propose", request_id(body["request_id"]))
        prior = self._action_keys.get(key)
        if prior:
            if prior[0] != body:
                raise Problem(409, "Request ID reused with a different ride")
            return deepcopy(prior[1])
        self._admit_action(driver, "propose")
        if driver not in self._businesses:
            raise Problem(409, "Turn on My business first")
        rider = body["rider_id"]
        if not isinstance(rider, str) or (driver + "|" + rider) not in self._customers:
            raise Problem(409, "Only your own customers can be booked here")
        for k in ("origin_id", "destination_id"):
            if body[k] not in itineraries.PLACES:
                raise Problem(400, "Select supported pickup and drop-off points")
        trip = itineraries.corridor(itineraries.PLACES[body["origin_id"]], itineraries.PLACES[body["destination_id"]])
        pickup = dt(body["pickup_at"])
        rules = self._rules(driver)
        if not self.clock() + timedelta(minutes=30) <= pickup <= self.clock() + timedelta(days=PROPOSAL_DAYS):
            raise Problem(400, "Pickup must be between 30 minutes and 7 days from now")
        vehicle = get_enum(body["vehicle"], tuple(CAPACITY), "vehicle")
        seats = integer(body["seats"], 1, len(CAPACITY[vehicle]), "seats")
        bags = integer(body["bags"], 0, CAPACITY[vehicle][seats - 1], "bags")   # fewer bags fit as seats fill up
        if trip["direction"] == "CITY":
            miles, minutes = estimate(trip["zone"], trip["destination_zone"])
        else:
            miles, minutes = ROUTES[trip["airport"]][trip["zone"]]
        probe = {**trip, "pickup_at": pickup.isoformat(), "duration_min": minutes, "distance_miles10": miles,
                 "status": "ASSIGNED", "id": "probe", "vehicle": vehicle, "seats": seats, "bags": bags,
                 "rate_card_version": rate_cards.current(self.clock())["version"]}
        suggested = fair_fares.suggested_fare(probe)
        fare = suggested if body["fare_cents"] is None else integer(body["fare_cents"], 1000, fair_fares.max_fare(suggested), "fare")
        self.check_new_booking(trip, vehicle, pickup)   # #140: areas and car types in service now
        reason = self._owner_unavailable(driver, probe)
        if reason:
            raise Problem(409, reason)
        p = {"id": new_id(), "driver": driver, "rider": rider, "status": "PROPOSED",
             "origin_id": body["origin_id"], "destination_id": body["destination_id"],
             "pickup_at": pickup.isoformat(), "vehicle": vehicle, "seats": seats, "bags": bags,
             "trip": trip, "distance_miles10": miles,
             "fare_cents": fare, "suggested_cents": suggested, "duration_min": minutes, "ride_ids": [], "created_at": self.clock().isoformat(),
             "expires_at": min(self.clock() + PROPOSAL_WAIT, pickup).isoformat(), "version": 1,
             "rules_version": rules["version"]}
        self._proposals[p["id"]] = p
        self._event("RIDE_PROPOSED", p["id"], driver)
        result = self._proposal_view(p, True)
        self._action_keys[key] = (deepcopy(body), deepcopy(result))
        return result

    def proposals(self, uid, role):
        self._need_business_mode()
        self._expire_proposals()
        who = "driver" if role == "driver" else "rider"
        # #94: a rider never sees proposals from a driver they blocked; the driver isn't told.
        rows = [self._proposal_view(p, role == "driver") for p in self._proposals.values() if p[who] == uid
                and not (who == "rider" and self._rider_blocked(uid, p["driver"]))]
        return sorted(rows, key=lambda p: p["pickup_at"])

    def answer_proposal(self, uid, role, pid, action, body):
        self._need_business_mode()
        fields(body, ("request_id",))
        key = (uid, pid, "proposal-" + action, request_id(body["request_id"]))
        prior = self._action_keys.get(key)
        if prior:
            return deepcopy(prior[1])
        self._expire_proposals()
        p = self._proposals.get(pid)
        if not p or p["driver" if role == "driver" else "rider"] != uid or (role != "driver" and self._rider_blocked(uid, p["driver"])):
            raise Problem(404, "Ride not found")
        if p["status"] != "PROPOSED":
            raise Problem(409, "This ride is no longer waiting for an answer")
        if role == "driver":
            if action != "withdraw":
                raise Problem(404, "Endpoint unavailable")
            p.update(status="WITHDRAWN", version=p["version"] + 1)
        elif action == "decline":
            p.update(status="DECLINED", version=p["version"] + 1)
        else:
            self._book_proposal(p)
        self._event("RIDE_PROPOSAL_" + p["status"], pid, uid)
        result = self._proposal_view(p, role == "driver")
        self._action_keys[key] = (deepcopy(body), deepcopy(result))
        return result

    def _book_proposal(self, p):
        """The rider agrees: book it with the owner at the owner's price. CONFIRMED only when every
        ride is assigned to the owner; otherwise nothing stays booked and the proposal is UNAVAILABLE
        with the reason, so the owner can send a new time (#113). Never handed to another driver."""
        if p.get("trip"):
            probe = {**p["trip"], "pickup_at": p["pickup_at"], "duration_min": p["duration_min"],
                     "distance_miles10": p.get("distance_miles10"), "vehicle": p["vehicle"], "seats": p["seats"], "bags": p["bags"]}
            reason = self._owner_unavailable(p["driver"], probe)
            if reason:
                p.update(status="UNAVAILABLE", unavailable_reason=reason, version=p["version"] + 1)
                return
        command = {"request_id": "prop-" + p["id"][:30], "origin_id": p["origin_id"], "destination_id": p["destination_id"],
                   "pickup_at": p["pickup_at"], "return_at": None, "vehicle": p["vehicle"], "seats": p["seats"],
                   "bags": p["bags"], "price_mode": "OFFERS" if self.CHECKOUT_PROPOSALS else "BOOK_NOW",
                   "driver_id": p["driver"], "driver_policy": "ONLY"}
        _, made = itineraries.submit(self, p["rider"], command)
        for rid in made["ride_ids"]:
            r = self._requests[rid]
            if not self.CHECKOUT_PROPOSALS:   # a book-now fare would accept the bid without checkout
                r["book_now_fare_cents"] = p["fare_cents"]
            invite = next((i for i in self._invites.values() if i["request"] == rid and i["driver"] == p["driver"] and i["active"]), None)
            if invite:
                self.bid(p["driver"], invite["id"], {"request_id": "prop-bid-" + rid[:20], "driver_fare_cents": p["fare_cents"]})
        rides = [self._requests[rid] for rid in made["ride_ids"]]
        if self.CHECKOUT_PROPOSALS:
            # The owner's offer is waiting; the rider pays in their normal checkout (#116).
            if all(r["status"] == "REQUESTED" and any(o["request"] == r["id"] and o["driver"] == p["driver"]
                   and o["status"] == "OFFERED" for o in self._offers.values()) for r in rides):
                p.update(status="AWAITING_PAYMENT", ride_ids=list(made["ride_ids"]), version=p["version"] + 1)
                return
        elif all(r["status"] == "ASSIGNED" and r.get("driver") == p["driver"] for r in rides):
            p.update(status="CONFIRMED", ride_ids=list(made["ride_ids"]), version=p["version"] + 1)
            return
        self._undo_proposal_rides(p, rides, "You aren't free for that trip any more")

    def _undo_proposal_rides(self, p, rides, reason):
        for r in rides:   # undo: no orphan open request, and no other driver is sent the owner's customer
            if r["status"] not in ("CANCELLED", "EXPIRED", "COMPLETED"):
                r.update(status="CANCELLED", cancelled_at=self.clock().isoformat(), cancel_reason="OWNER_UNAVAILABLE",
                         driver=None, version=r["version"] + 1)
                self._close_market(r["id"])
                self._event("PROPOSAL_BOOKING_UNDONE", r["id"], p["driver"])
        p.update(status="UNAVAILABLE", unavailable_reason=reason, ride_ids=[], version=p["version"] + 1)

    # ---------- calendar ----------
    def block_time(self, driver, body):
        self._need_business_mode()
        fields(body, ("request_id", "start", "end", "note"))
        key = (driver, "block", request_id(body["request_id"]))
        prior = self._action_keys.get(key)
        if prior:
            return deepcopy(prior[1])
        a, b = dt(body["start"]), dt(body["end"])
        if not self.clock() - timedelta(days=1) <= a < b <= self.clock() + timedelta(days=30) or b - a > timedelta(hours=24):
            raise Problem(400, "A block is up to 24 hours, within the next 30 days")
        note = body["note"]
        if not isinstance(note, str) or len(note) > 40:
            raise Problem(400, "Block note is at most 40 characters")
        clash = [r for r in self._requests.values() if r.get("driver") == driver and r["status"] in LIVE
                 and ride_start(r) < b and a < ride_start(r) + timedelta(minutes=r["duration_min"])]
        if clash:
            raise Problem(409, "A booked ride is in that time. Hand it to a partner or move it first.")
        block = {"id": new_id(), "driver": driver, "start": a.isoformat(), "end": b.isoformat(), "note": note.strip()}
        self._blocks[block["id"]] = block
        self._expire_market()
        result = deepcopy(block)
        self._action_keys[key] = (deepcopy(body), deepcopy(result))
        return result

    def unblock(self, driver, bid, body):
        self._need_business_mode()
        fields(body, ("request_id",))
        request_id(body["request_id"])
        block = self._blocks.get(bid)
        if not block or block["driver"] != driver:
            raise Problem(404, "Block not found")
        del self._blocks[bid]
        return {"removed": bid}

    def calendar(self, driver):
        """The next 7 days for an owner: rides, requests waiting for them, proposals and blocks."""
        self._need_business_mode()
        self._expire_proposals()
        now = self.clock()
        first = now.astimezone(HOUSTON).date()
        days = [first + timedelta(days=i) for i in range(7)]
        rules = self._rules(driver)
        items = []
        mine = [r for r in self._requests.values() if r.get("driver") == driver and r["status"] in LIVE + ("COMPLETED",)]
        for r in mine:
            items.append(self._calendar_ride(r, "RIDE" if r["status"] != "COMPLETED" else "DONE", rules))
        for i in self._invites.values():
            r = self._requests.get(i["request"])
            if i["driver"] == driver and i["active"] and r and r["status"] == "REQUESTED" and r.get("preferred_driver_id") == driver:
                item = self._calendar_ride(r, "REQUEST", rules)
                item["invitation_id"] = i["id"]
                items.append(item)
        for p in self._proposals.values():
            if p["driver"] == driver and p["status"] == "PROPOSED":
                a = dt(p["pickup_at"])
                items.append({"kind": "PROPOSAL", "id": p["id"], "start": a.isoformat(),
                              "end": (a + timedelta(minutes=p["duration_min"])).isoformat(), "rider_id": p["rider"],
                              "label": itineraries.PLACES[p["origin_id"]]["area"] + " to " + itineraries.PLACES[p["destination_id"]]["area"]})
        for b in self._blocks.values():
            if b["driver"] == driver and dt(b["end"]) > now:
                items.append({"kind": "BLOCK", "id": b["id"], "start": b["start"], "end": b["end"], "label": b["note"] or "Blocked"})
        out = []
        for d in days:
            day_a = datetime.combine(d, time(0), HOUSTON)
            day_b = day_a + timedelta(days=1)
            todays = [x for x in items if dt(x["start"]).astimezone(HOUSTON).date() == d and x["kind"] != "BLOCK"]
            for x in items:   # a block across midnight shows on each day it covers, clipped to that day
                if x["kind"] == "BLOCK" and dt(x["start"]) < day_b and dt(x["end"]) > day_a:
                    clipped = dt(x["start"]) < day_a or dt(x["end"]) > day_b
                    todays.append({**x, "start": max(dt(x["start"]), day_a).isoformat(),
                                   "end": min(dt(x["end"]), day_b).isoformat(), **({"clipped": True} if clipped else {})})
            todays.sort(key=lambda x: x["start"])
            self._mark_drives(todays, mine, rules)
            out.append({"date": d.isoformat(), "working": d.weekday() in rules["workdays"],
                        "hours": [rules["start"], rules["end"]] if d.weekday() in rules["workdays"] else None,
                        "rides": sum(1 for x in todays if x["kind"] in ("RIDE", "DONE")), "items": todays})
        return {"enabled": driver in self._businesses, "booking_days": rules["booking_days"],
                "max_rides_per_day": rules["max_rides_per_day"], "buffer_minutes": rules["buffer_minutes"], "days": out}

    def _calendar_ride(self, r, kind, rules):
        a = ride_start(r)
        end = travel_end(r, self.clock()) if r["status"] != "REQUESTED" else a + timedelta(minutes=r["duration_min"])
        label = (r["zone"] + " to " + (r.get("destination_zone") or "")) if r["direction"] == "CITY" else (
            r["zone"] + " to " + r["airport"] if r["direction"] == "TO_AIRPORT" else r["airport"] + " to " + r["zone"])
        p = r.get("locked_pricing") or {}
        return {"kind": kind, "id": r["id"], "start": a.isoformat(), "end": end.isoformat(),
                "buffer_end": (end + timedelta(minutes=rules["buffer_minutes"])).isoformat(),
                "label": label, "rider_id": r["passenger"], "status": r["status"],
                "fare_cents": p.get("driver_fare_cents") or r.get("book_now_fare_cents"),
                "own": r.get("preferred_driver_id") == r.get("driver") or kind == "REQUEST",
                "flight": (r["flight"]["airline"] + " " + r["flight"]["number"] + " · " + r["flight"]["status"].replace("_", " ").lower()) if r.get("flight") else None}

    def _mark_drives(self, todays, mine, rules):
        by_id = {r["id"]: r for r in self._requests.values()}
        rides = [x for x in todays if x["kind"] in ("RIDE", "DONE", "REQUEST")]
        for a, b in zip(rides, rides[1:]):
            minutes = reposition_minutes(by_id[a["id"]], by_id[b["id"]])
            b["drive_minutes_before"] = minutes
            ready = dt(a["end"]) + timedelta(minutes=(minutes or 0) + rules["buffer_minutes"])
            b["conflict"] = minutes is None or ready > dt(b["start"])
