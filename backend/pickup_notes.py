# SPDX-License-Identifier: AGPL-3.0-only
"""A note for the driver at pickup (#91): "gate code 1234, blue door".

Optional at booking and editable until the ride starts. Only the rider and the ride's assigned
driver see it (through the private ride view); it is never in invitations, offers, shared-trip or
flash listings. Phone numbers and emails are hidden as in messages, so the note can't carry
contact details around the masked-contact rules.
"""
from copy import deepcopy

from .app import Problem
from .community_market import fields, request_id

EDITABLE = ("REQUESTED", "ASSIGNED")


class PickupNotes:
    """Mixed into CommunityMarket. Uses _pickup_notes: ride id -> {text, at, version}."""

    def _set_note(self, rid, text):
        if text is None:
            self._pickup_notes.pop(rid, None)
            return None
        prior = self._pickup_notes.get(rid, {})
        self._pickup_notes[rid] = {"text": text, "at": self.clock().isoformat(), "version": prior.get("version", 0) + 1}
        return self._pickup_notes[rid]

    def note_view(self, ride):
        if ride["status"] not in ("REQUESTED", "ASSIGNED", "IN_PROGRESS"):
            return None
        note = self._pickup_notes.get(ride["id"])
        return deepcopy(note) if note else None

    def pickup_note(self, rider, rid, body):
        fields(body, ("request_id", "note"))
        key = (rider, rid, "pickup-note", request_id(body["request_id"]))
        prior = self._action_keys.get(key)
        if prior:
            if prior[0] != body:
                raise Problem(409, "Request ID reused with different details")
            return deepcopy(prior[1])
        r = self._requests.get(rid)
        if not r or r["passenger"] != rider:
            raise Problem(404, "Ride not found")
        if r["status"] not in EDITABLE:
            raise Problem(409, "The note can be changed until the ride starts")
        note = self._set_note(rid, self._place_note(body["note"]))
        if r.get("driver"):
            self._event("PICKUP_NOTE_CHANGED", rid, rider)   # the driver sees it in their ride
        result = (200, {"ride_id": rid, "pickup_note": deepcopy(note)})
        self._action_keys[key] = (deepcopy(body), deepcopy(result))
        return result
