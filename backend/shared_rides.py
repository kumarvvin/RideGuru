# SPDX-License-Identifier: AGPL-3.0-only
"""Shared rides (Requirements v5 MATCH-04, "TagAlong"): opt in, match, both say yes.

1. A rider opts a waiting request in: up to 1 stop (share with one rider) or up
   to 2 stops (up to two), and what happens with no match (ride alone at the
   regular fare, or cancel). Wheelchair rides and rides with child seats or
   planned stops stay private in this version.
2. Requests match when they start in the same pickup area, end at the same place
   (same airport, or same destination area for city rides), have pickups within
   15 minutes, fit one car (seats and bags) and every rider's stop limit allows
   the group size. Test places have no coordinates; production would compare
   ~1-mile map cells (H3, MATCH-08).
3. Each rider in a proposed group sees the shared price and says yes or no.
   One "no" dissolves the group; the others look again.
4. Once everyone says yes, the riders' own offers close and eligible drivers
   see one fixed-price shared trip. The first driver to take it is assigned
   every ride at once. Each rider pays their own discounted fare; the driver
   keeps the sum (no commission).
Each ride stays its own record with its own PIN, status, messages and receipt.
"""
from datetime import timedelta

from .app import Problem, dt
from .community_market import breakdown, fields, new_id
from . import community_journey as journey, fair_fares

DISCOUNT_BPS = {2: 2000, 3: 3000}  # group of 2 riders: 20% off each; 3 riders: 30%
EXTRA_MIN_PER_STOP = 10
PICKUP_WINDOW = timedelta(minutes=15)
ANSWER_WINDOW = timedelta(minutes=10)
POLICY = "rideguru-shared-rides-v1"
SEATS = {"SEDAN": (4, 4), "COMFORT": (4, 5), "XL": (6, 6), "SUV": (6, 8), "PREMIUM": (4, 4)}


def destination(r):
    return r.get("destination_zone") if r["direction"] == "CITY" else (r["airport"] if r["direction"] == "TO_AIRPORT" else r["zone"])


def origin(r):
    return r["airport"] if r["direction"] == "FROM_AIRPORT" else r["zone"]


def shareable(r):
    return not r.get("wheelchair_accessible") and not r.get("child_seats") and not r.get("stops")


def shared_fare(solo, riders):
    return solo - (solo * DISCOUNT_BPS[riders] + 5000) // 10000


class SharedRides:
    """Mixed into CommunityMarket. Uses _share_groups and ride["sharing"]."""

    # ---------- rider: opt in, answer ----------

    def opt_in_sharing(self, uid, rid, body):
        fields(body, ("request_id", "max_stops", "if_no_match"))
        r = self.owner(rid, uid)
        if body["max_stops"] not in (0, 1, 2) or body["if_no_match"] not in ("RIDE_ALONE", "CANCEL"):
            raise Problem(400, "Choose 0, 1 or 2 stops, and RIDE_ALONE or CANCEL")
        if r["status"] != "REQUESTED":
            raise Problem(409, "Only a ride still waiting for a driver can be shared")
        if body["max_stops"] and not shareable(r):
            raise Problem(409, "Wheelchair rides and rides with child seats or stops can't be shared yet")
        current = r.get("sharing") or {}
        if current.get("group"):
            group = self._share_groups.get(current["group"])
            if group and group["status"] == "CONFIRMED":
                raise Problem(409, "This ride is already matched for sharing")
            self._dissolve(current["group"], rid)
        if body["max_stops"] == 0:
            r.pop("sharing", None)
        else:
            r["sharing"] = {"max_stops": body["max_stops"], "if_no_match": body["if_no_match"], "status": "LOOKING"}
            self._match(r)
        r["version"] += 1
        self._event("SHARING_" + ("OFF" if body["max_stops"] == 0 else "ON"), rid, uid)
        return self._request_view(r)

    def answer_sharing(self, uid, rid, body):
        fields(body, ("request_id", "group_id", "accept"))
        r = self.owner(rid, uid)
        share = r.get("sharing") or {}
        group = self._share_groups.get(body["group_id"])
        if not group or share.get("group") != body["group_id"] or rid not in group["rides"]:
            raise Problem(404, "Sharing offer not found")
        if group["status"] != "PROPOSED":
            return self._request_view(r)  # already decided: answering again is harmless
        if body["accept"] is not True:
            r["share_declined"] = sorted(set(r.get("share_declined", [])) | {x for x in group["rides"] if x != rid})
            self._dissolve(group["id"], rid)
            r.pop("sharing", None)  # "No thanks": this ride goes nonstop
            r["version"] += 1
            self._event("SHARING_DECLINED", rid, uid)
            return self._request_view(r)
        group["answers"][rid] = True
        r["version"] += 1
        self._event("SHARING_ACCEPTED", rid, uid)
        if all(group["answers"].get(x) for x in group["rides"]):
            self._confirm(group)
        return self._request_view(r)

    # ---------- driver: see and take shared trips ----------

    def shared_trips(self, driver):
        out = []
        for g in self._share_groups.values():
            if g["status"] != "CONFIRMED" or driver not in g["drivers"]:
                continue
            rides = [self._requests[x] for x in g["rides"]]
            if not all(self._available(driver, r) for r in rides[:1]):
                continue
            first = min(rides, key=lambda r: r["pickup_at"])
            start = dt(first["pickup_at"]).replace(minute=0, second=0, microsecond=0)
            out.append({"shared_trip_id": g["id"], "riders": len(rides), "direction": first["direction"],
                        "from_area": origin(first), "to_area": destination(first), "airport": first.get("airport"),
                        "pickup_window_start": start.isoformat(), "pickup_window_end": (start + timedelta(hours=1)).isoformat(),
                        "seats": sum(r["seats"] for r in rides), "bags": sum(r["bags"] for r in rides), "vehicle": g["vehicle"],
                        "stops": len(rides) - 1, "extra_minutes": EXTRA_MIN_PER_STOP * (len(rides) - 1),
                        "distance_miles10": max(r["distance_miles10"] for r in rides),
                        "driver_total_cents": sum(g["fares"].values()), "solo_fare_cents": max(g["solo"].values()),
                        "driver_payout_cents": sum(breakdown(g["fares"][r["id"]], r["airport"] if r is rides[0] else None,
                                                             collection=self._collection_for(driver, r))["driver_payout_cents"] for r in rides),
                        "policy_version": POLICY})
        return out

    def take_shared_trip(self, driver, gid, body):
        fields(body, ("request_id",))
        g = self._share_groups.get(gid)
        if not g or driver not in g.get("drivers", ()):
            raise Problem(404, "Shared trip not found")
        if g["status"] == "ASSIGNED" and g.get("driver") == driver:
            return {"shared_trip_id": gid, "status": "ASSIGNED", "ride_count": len(g["rides"])}
        if g["status"] != "CONFIRMED":
            raise Problem(409, "This shared trip is no longer available")
        rides = [self._requests[x] for x in g["rides"]]
        if any(r["status"] != "REQUESTED" for r in rides):
            raise Problem(409, "A rider changed their booking; this shared trip is closed")
        if not self._available(driver, min(rides, key=lambda r: r["pickup_at"])):
            raise Problem(409, "You're not available for this pickup time")
        if not all(self._collection_ok(driver, r) for r in rides):
            raise Problem(409, "These riders' payment choice doesn't match yours")

        share_airport = {r["id"]: r["airport"] if r is rides[0] else None for r in rides}  # the airport fee is charged once per car
        for r in rides:
            fare = g["fares"][r["id"]]
            pricing = {**breakdown(fare, share_airport[r["id"]], g["solo"][r["id"]], self._collection_for(driver, r)), "shared": True, "riders": len(rides),
                       "discount_percent": DISCOUNT_BPS[len(rides)] // 100}
            r.update(status="ASSIGNED", driver=driver, accepted_offer_id=None, locked_pricing=pricing,
                     version=r["version"] + 1, confirmed_pickup_at=r["pickup_at"])
            r["sharing"]["status"] = "ASSIGNED"
            self._pin_trip_car(r)
            self._journeys[r["id"]] = journey.new_journey()
            self._close_market(r["id"])
            self._event("SHARED_ASSIGNMENT", r["id"], driver)
        g.update(status="ASSIGNED", driver=driver)
        self._recheck(driver)
        return {"shared_trip_id": gid, "status": "ASSIGNED", "ride_count": len(rides)}

    # ---------- views ----------

    def _sharing_view(self, r):
        share = r.get("sharing")
        if not share:
            return None
        view = {"max_stops": share["max_stops"], "if_no_match": share["if_no_match"], "status": share["status"]}
        g = self._share_groups.get(share.get("group") or "")
        if g:
            view.update(group_id=g["id"], riders=len(g["rides"]), your_fare_cents=g["fares"][r["id"]],
                        solo_fare_cents=g["solo"][r["id"]], discount_percent=DISCOUNT_BPS[len(g["rides"])] // 100,
                        extra_minutes_max=EXTRA_MIN_PER_STOP * (len(g["rides"]) - 1),
                        you_said_yes=bool(g["answers"].get(r["id"])), group_status=g["status"])
            if g["status"] == "PROPOSED":
                view["answer_by"] = g["expires_at"]
            order = sorted(g["rides"], key=lambda x: (self._requests[x]["pickup_at"], x))
            view["pickup_order"] = order.index(r["id"]) + 1
        return view

    def _same_shared_trip(self, a, b):
        """Riders of one assigned shared trip may be on board together."""
        ga, gb = (a.get("sharing") or {}).get("group"), (b.get("sharing") or {}).get("group")
        return bool(ga) and ga == gb and (self._share_groups.get(ga) or {}).get("status") == "ASSIGNED"

    def _collapse_shared(self, rides):
        """A shared trip is one job in the driver's schedule: earliest pickup, longest ride plus stop time."""
        out, seen = [], {}
        for r in rides:
            gid = (r.get("sharing") or {}).get("group")
            g = self._share_groups.get(gid) if gid else None
            if not g or g["status"] != "ASSIGNED" or r["status"] not in ("ASSIGNED", "IN_PROGRESS"):
                out.append(r)
                continue
            if gid in seen:
                lead = seen[gid]
                if r["pickup_at"] < lead["pickup_at"]:
                    lead["pickup_at"] = r["pickup_at"]
                continue
            members = [self._requests[x] for x in g["rides"]]
            lead = {**r, "duration_min": max(m["duration_min"] for m in members) + EXTRA_MIN_PER_STOP * (len(members) - 1)}
            seen[gid] = lead
            out.append(lead)
        return out

    # ---------- matching ----------

    def _compatible(self, a, b):
        sa, sb = a.get("sharing") or {}, b.get("sharing") or {}
        return (a["id"] != b["id"] and a["passenger"] != b["passenger"] and b["status"] == "REQUESTED"
                and sb.get("status") == "LOOKING" and shareable(b) and a["direction"] == b["direction"]
                and origin(a) == origin(b) and destination(a) == destination(b)
                and abs(dt(a["pickup_at"]) - dt(b["pickup_at"])) <= PICKUP_WINDOW
                and b["id"] not in a.get("share_declined", []) and a["id"] not in b.get("share_declined", []))

    def _fits(self, rides):
        vehicle = max((r["vehicle"] for r in rides), key=lambda v: SEATS.get(v, (4, 4)))
        seats, bags = SEATS.get(vehicle, (4, 4))
        size_ok = all(len(rides) - 1 <= r["sharing"]["max_stops"] for r in rides)
        return size_ok and sum(r["seats"] for r in rides) <= seats and sum(r["bags"] for r in rides) <= bags, vehicle

    def _match(self, r):
        if r["status"] != "REQUESTED" or (r.get("sharing") or {}).get("status") != "LOOKING":
            return None
        pool = [b for b in self._requests.values() if self._compatible(r, b)]
        pool.sort(key=lambda b: (abs(dt(b["pickup_at"]) - dt(r["pickup_at"])), b["id"]))
        group = [r]
        for b in pool:
            trial = group + [b]
            if all(self._compatible(x, b) for x in group) and self._fits(trial)[0]:
                group = trial
            if len(group) == 3:
                break
        if len(group) < 2:
            return None
        _, vehicle = self._fits(group)
        gid = new_id()
        solo = {x["id"]: fair_fares.suggested_fare(x) for x in group}
        now = self.clock()
        first_pickup = min(dt(x["pickup_at"]) for x in group)
        self._share_groups[gid] = {
            "id": gid, "rides": [x["id"] for x in group], "status": "PROPOSED", "answers": {}, "vehicle": vehicle,
            "solo": solo, "fares": {k: shared_fare(v, len(group)) for k, v in solo.items()}, "drivers": [],
            "created_at": now.isoformat(), "expires_at": min(now + ANSWER_WINDOW, first_pickup).isoformat()}
        for x in group:
            x["sharing"].update(status="PROPOSED", group=gid)
            x["version"] += 1
            self._event("SHARING_PROPOSED", x["id"], "system")
        return gid

    def _dissolve(self, gid, cause=None):
        g = self._share_groups.get(gid)
        if not g or g["status"] in ("DISSOLVED", "ASSIGNED"):
            return
        g["status"] = "DISSOLVED"
        for x in g["rides"]:
            r = self._requests.get(x)
            share = (r or {}).get("sharing")
            if r and share and share.get("group") == gid:
                share.pop("group", None)
                share["status"] = "LOOKING"
            if r and share:
                r["version"] += 1
        for x in g["rides"]:
            if x != cause and x in self._requests:
                self._match(self._requests[x])

    def _confirm(self, g):
        rides = [self._requests[x] for x in g["rides"]]
        g["status"] = "CONFIRMED"
        for r in rides:
            r["sharing"]["status"] = "MATCHED"
            self._close_market(r["id"])  # private offers close: the group rides together
            r["version"] += 1
        lead = min(rides, key=lambda r: r["pickup_at"])
        lead_probe = {**lead, "duration_min": max(r["duration_min"] for r in rides) + EXTRA_MIN_PER_STOP * (len(rides) - 1),
                      "vehicle": g["vehicle"], "seats": sum(r["seats"] for r in rides), "bags": sum(r["bags"] for r in rides)}
        g["drivers"] = [d for d in self._invitation_candidates(lead_probe, 1) if self._available(d, lead_probe)]
        self._event("SHARED_TRIP_OFFERED", g["id"], "system")

    def _refresh_sharing(self):
        now = self.clock()
        for g in list(self._share_groups.values()):
            rides = [self._requests.get(x) for x in g["rides"]]
            if g["status"] == "PROPOSED" and any(not r or r["status"] != "REQUESTED" for r in rides):
                self._dissolve(g["id"])
            elif g["status"] == "PROPOSED" and dt(g["expires_at"]) <= now:
                # Riders who didn't answer stop looking (no repeated prompts); those who said yes look again.
                silent = [x for x in g["rides"] if not g["answers"].get(x)]
                for x in silent:
                    self._requests[x]["sharing"].update(status="NO_ANSWER")
                    self._requests[x]["sharing"].pop("group", None)
                self._dissolve(g["id"])
            elif g["status"] == "CONFIRMED" and any(not r or r["status"] != "REQUESTED" for r in rides):
                self._dissolve_confirmed(g)
        for r in self._requests.values():
            share = r.get("sharing")
            if r["status"] != "REQUESTED" or not share or share["status"] != "LOOKING":
                continue
            # Stop looking 45 minutes before pickup; for a ride within the hour, 5 minutes after booking.
            pickup = dt(r["pickup_at"])
            created = dt(r["created_at"]) if r.get("created_at") else now
            cutoff = created + timedelta(minutes=5) if pickup - created < timedelta(hours=1) else pickup - timedelta(minutes=45)
            if now >= min(cutoff, dt(r["pickup_at"])):
                if share["if_no_match"] == "CANCEL":
                    r.update(status="CANCELLED", version=r["version"] + 1, cancelled_by="no-share-match")
                    self._close_market(r["id"])
                    self._event("SHARING_NO_MATCH_CANCELLED", r["id"], "system")
                else:
                    share["status"] = "NO_MATCH"
                    r["version"] += 1
                    self._event("SHARING_NO_MATCH_RIDE_ALONE", r["id"], "system")

    def _dissolve_confirmed(self, g):
        """A rider left before a driver took the trip: the rest go back to their own offers and look again."""
        g["status"] = "DISSOLVED"
        for x in g["rides"]:
            r = self._requests.get(x)
            if r and r["status"] == "REQUESTED" and (r.get("sharing") or {}).get("group") == g["id"]:
                r["sharing"].pop("group", None)
                r["sharing"]["status"] = "LOOKING"
                r["version"] += 1
                self._invite(r)
        for x in g["rides"]:
            r = self._requests.get(x)
            if r and r["status"] == "REQUESTED":
                self._match(r)
