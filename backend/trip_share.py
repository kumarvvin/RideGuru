# SPDX-License-Identifier: AGPL-3.0-only
"""Trip link for family: a rider shares a read-only link to follow their ride.

The link shows the trip's progress, the pickup and drop-off areas, the pickup
time, the driver's display name, car type and plate, and (in signed-in mode)
the car's live position while the driver shares it. It never shows the rider,
exact addresses or prices. It stops working when the ride ends (drop-off or
cancellation), when the rider stops sharing, or after 12 hours, whichever is
first. Only a digest of the link's secret is stored.
"""
from datetime import timedelta
from hashlib import sha256
from secrets import token_urlsafe
import re

from .app import Problem, dt
from .community_market import fields
from .local_routing import POINTS

LINK_TTL = timedelta(hours=12)
POLICY = "rideguru-trip-link-v1"
TOKEN = re.compile(r"[A-Za-z0-9_-]{22,64}")
LIVE = ("ASSIGNED", "IN_PROGRESS")
SHAREABLE = ("REQUESTED", "RECOVERY_PENDING", "ASSIGNED", "IN_PROGRESS")


def digest(token):
    return sha256(("rideguru-trip-link:" + token).encode()).hexdigest()


class TripShare:
    """Mixed into CommunityMarket. Uses _share_links: token digest -> row."""

    def _own_ride(self, uid, role, rid):
        r = self._requests.get(rid)
        if role != "passenger" or not r or r["passenger"] != uid:
            raise Problem(404, "Ride not found")
        return r

    def _links_for(self, rid):
        return [k for k, row in self._share_links.items() if row["ride_id"] == rid]

    def share_status(self, uid, role, rid):
        self._own_ride(uid, role, rid)
        now = self.clock()
        live = [self._share_links[k] for k in self._links_for(rid) if dt(self._share_links[k]["expires_at"]) > now]
        return {"active": bool(live), "expires_at": live[0]["expires_at"] if live else None, "policy_version": POLICY}

    def share_trip(self, uid, role, rid, body):
        fields(body, ("request_id",))
        r = self._own_ride(uid, role, rid)
        if r["status"] not in SHAREABLE:
            raise Problem(409, "Only an upcoming or current ride can be shared")
        for k in self._links_for(rid):  # one link per ride: a new one replaces the old
            del self._share_links[k]
        token = token_urlsafe(16)
        now = self.clock()
        self._share_links[digest(token)] = {"ride_id": rid, "created_at": now.isoformat(), "expires_at": (now + LINK_TTL).isoformat()}
        self._event("TRIP_LINK_CREATED", rid, uid)
        return 201, {"token": token, "path": "/t/" + token, "expires_at": (now + LINK_TTL).isoformat(),
                     "ends": "AT_DROP_OFF", "policy_version": POLICY}

    def stop_sharing_trip(self, uid, role, rid, body):
        fields(body, ("request_id",))
        self._own_ride(uid, role, rid)
        for k in self._links_for(rid):
            del self._share_links[k]
        self._event("TRIP_LINK_STOPPED", rid, uid)
        return 200, {"active": False}

    def _shared_point(self, r):
        return None  # The signed-in pilot supplies the driver's live point, if shared.

    def public_trip(self, token):
        ended = {"status": "ENDED", "policy_version": POLICY}
        if not isinstance(token, str) or not TOKEN.fullmatch(token):
            raise Problem(404, "This trip link isn't valid")
        key = digest(token)
        row = self._share_links.get(key)
        if not row:
            return 404, {"error": "This trip link isn't valid or has been stopped"}
        r = self._requests.get(row["ride_id"])
        if not r or dt(row["expires_at"]) <= self.clock() or r["status"] not in SHAREABLE:
            self._share_links.pop(key, None)  # ended: the link stops working for good
            return 200, ended
        full = self._request_view(r, share_readiness=False)
        ident = full.get("pickup_identity") or {}
        view = {"status": r["status"], "stage": full.get("driver_stage"), "direction": r["direction"],
                "zone": r["zone"], "airport": r.get("airport"), "destination_zone": r.get("destination_zone"),
                "pickup_at": r["pickup_at"], "duration_min": r.get("duration_min"), "started_at": r.get("started_at"),
                "expires_at": row["expires_at"], "policy_version": POLICY, "synthetic": True}
        ends = {"CITY": (r["zone"], r.get("destination_zone")), "TO_AIRPORT": (r["zone"], r.get("airport"))}.get(
            r["direction"], (r.get("airport"), r["zone"]))
        view["from_area"], view["to_area"] = ends
        view["from_point"], view["to_point"] = (list(POINTS[a]) if a in POINTS else None for a in ends)
        if r["status"] in LIVE and r.get("driver"):
            view["driver"] = {"label": r["driver"], "vehicle_class": ident.get("vehicle_class"), "plate": ident.get("sample_plate")}
            view["car"] = self._shared_point(r)
        return 200, view
