# SPDX-License-Identifier: AGPL-3.0-only
"""Delete my account (#89), signed-in pilot.

A rider or driver deletes their own account from Account, after typing DELETE to confirm.
Deletion happens at once (no pending state, so nothing can silently re-create it meanwhile).

It is refused, with a clear message, while:
- a ride is booked or under way (as rider or driver): finish or cancel it first;
- money is owed either way: an open refund request, or (drivers) test earnings or tips not yet
  paid out.

What happens:
- Every session ends; signing in by username, password or phone no longer works, and any
  Google/Apple link (#126, when present) is removed, so that sign-in can't reach this account
  again (a later sign-in starts a brand new account).
- Personal data is removed: username (replaced by a random "deleted-..." label), password,
  phone link, display name, saved favourites and places, emergency contacts, blocked-driver
  list, travel profiles; for drivers, their availability, open offers and invitations,
  open flash listings, verification documents and cars.
- Kept, de-identified: rides, payments, the ledger, safety reports and support cases stay under
  the opaque account id, which no longer leads to a name, number or sign-in.

Cross-lane: identity (Codex, #54), coordinated with #126.
"""
from secrets import token_hex

from .app import Problem
from .community_market import fields, request_id

LIVE = ("REQUESTED", "RECOVERY_PENDING", "ASSIGNED", "IN_PROGRESS")
CONFIRM = "DELETE"


class AccountDeletion:
    """Mixed into PilotMarket."""

    def _deleted(self, uid):
        return (self._accounts.get(uid) or {}).get("status") == "DELETED"

    def _deletion_blockers(self, uid, role):
        mine = [r for r in self._requests.values() if (r["passenger"] == uid if role == "passenger" else r.get("driver") == uid)]
        if any(r["status"] in LIVE for r in mine):
            return "You have a ride booked or under way. Finish or cancel it first."
        if any(q.get("status") == "REQUESTED" and (self._requests.get(rid) or {}).get("passenger" if role == "passenger" else "driver") == uid
               for rid, q in self._refund_requests.items()):
            return "A refund request is still open. Wait for it to be decided."
        if role == "driver":
            w = self.driver_wallet(uid)
            if w["available_cents"] or w["held_cents"] or w["tips_available_cents"]:
                return "You have test earnings not yet paid out. Ask for your payout first."
        return None

    def delete_account(self, uid, role, body):
        fields(body, ("request_id", "confirm"))
        request_id(body["request_id"])
        if role not in ("passenger", "driver"):
            raise Problem(403, "Team accounts are removed by a co-op admin")
        if body["confirm"] != CONFIRM:
            raise Problem(400, "Type DELETE to confirm")
        blocker = self._deletion_blockers(uid, role)
        if blocker:
            raise Problem(409, blocker)
        now = self.clock().isoformat()
        a = self._accounts[uid]
        self._accounts[uid] = {"id": uid, "role": a["role"], "status": "DELETED", "deleted_at": now,
                               "username": "deleted-" + token_hex(6)}
        for key in [k for k, s in self._sessions.items() if s["uid"] == uid]:
            del self._sessions[key]
        identities = getattr(self, "_identities", None)
        if identities:
            for key in [k for k, row in identities.items() if row.get("uid") == uid]:
                del identities[key]
        for bucket in ("_saved_places", "_emergency_contacts", "_rider_blocks", "_travel_profiles",
                       "_availability", "_verifications", "_onboarding"):
            getattr(self, bucket, {}).pop(uid, None)
        if role == "driver":
            for i in self._invites.values():
                if i["driver"] == uid:
                    i["active"] = False
            for o in self._offers.values():
                if o["driver"] == uid and o["status"] in ("OFFERED", "REVIEW_REQUIRED"):
                    o["status"] = "WITHDRAWN"
            for leg in self._empty_legs.values():
                if leg["driver"] == uid and leg["status"] == "OPEN":
                    self._close_leg(leg, "ENDED")
            for v in self._vehicles.values():
                if v["driver"] == uid:
                    v.update(status="RETIRED", plate=None, vin=None)
        self._event("ACCOUNT_DELETED", uid, uid)
        return {"deleted": True, "deleted_at": now}
