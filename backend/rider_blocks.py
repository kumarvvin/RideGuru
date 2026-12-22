# SPDX-License-Identifier: AGPL-3.0-only
"""Block a driver (#94).

A rider blocks a driver from one of their past rides (completed, or cancelled after a driver
was assigned). From then on the driver is never matched with that rider: no invitations or
offers, no shared trips, no flash listings, no ride proposals, and the rider can't book them by
name. Rides already assigned to that driver are not changed (cancel them as usual). The driver
is never told: they simply don't see that rider's rides, as with any ride that isn't for them.
The rider can list and unblock at any time.

Cross-lane: dispatch (Codex, #54). One check in _available, which every matching path uses.
"""
from copy import deepcopy

from .app import Problem
from .community_market import fields, new_id, request_id

MAX_BLOCKS = 50
FROM = ("COMPLETED", "CANCELLED")


class RiderBlocks:
    """Mixed into CommunityMarket. Uses _rider_blocks: rider -> list of {id, driver, blocked_at, ride_id}."""

    def _rider_blocked(self, rider, driver):
        return bool(rider) and any(b["driver"] == driver for b in self._rider_blocks.get(rider, ()))

    def _block_once(self, uid, scope, body, operation):
        key = (uid, scope, request_id(body["request_id"]))
        prior = self._action_keys.get(key)
        if prior:
            if prior[0] != body:
                raise Problem(409, "Request ID reused with different details")
            return deepcopy(prior[1])
        result = operation()
        self._action_keys[key] = (deepcopy(body), deepcopy(result))
        return result

    def blocked_drivers(self, rider):
        return {"drivers": [deepcopy(b) for b in self._rider_blocks.get(rider, [])], "max": MAX_BLOCKS}

    def block_driver(self, rider, rid, body):
        fields(body, ("request_id",))

        def operation():
            r = self._requests.get(rid)
            if not r or r["passenger"] != rider:
                raise Problem(404, "Ride not found")
            driver = r.get("driver")
            if r["status"] not in FROM or not driver:
                raise Problem(409, "You can block the driver of a past ride")
            rows = self._rider_blocks.setdefault(rider, [])
            existing = next((b for b in rows if b["driver"] == driver), None)
            if existing:
                return deepcopy(existing)
            if len(rows) >= MAX_BLOCKS:
                raise Problem(409, f"You can block up to {MAX_BLOCKS} drivers")
            b = {"id": new_id(), "driver": driver, "blocked_at": self.clock().isoformat(), "ride_id": rid}
            rows.append(b)
            self._event("DRIVER_BLOCKED", rider, rider)   # the rider's own record; nothing goes to the driver
            return deepcopy(b)
        return self._block_once(rider, "block-driver:" + rid, body, operation)

    def unblock_driver(self, rider, bid, body):
        fields(body, ("request_id",))

        def operation():
            rows = self._rider_blocks.get(rider, [])
            if not any(b["id"] == bid for b in rows):
                raise Problem(404, "Block not found")
            self._rider_blocks[rider] = [b for b in rows if b["id"] != bid]
            self._event("DRIVER_UNBLOCKED", rider, rider)
            return {"unblocked": bid}
        return self._block_once(rider, "unblock-driver:" + bid, body, operation)
