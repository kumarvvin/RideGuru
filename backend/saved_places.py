# SPDX-License-Identifier: AGPL-3.0-only
"""Saved places on the rider's account (#92): Home, Work and others, with an optional note for
the driver at that pickup (#91). Private to the rider: drivers never see the list. A note goes to
a driver only when the rider books from the place and the app sends it with that ride.

Places are test points in the Houston service area; labels are what the rider typed or picked.
"""
from copy import deepcopy

from .app import Problem
from .community_market import fields, get_enum, new_id, request_id
from . import places_geo

MAX_PLACES = 20
NAME_MAX = 40
NOTE_MAX = 200
KINDS = ("HOME", "WORK", "OTHER")


def clean_text(value, limit, label, allow_none=False):
    if value is None and allow_none:
        return None
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= limit or any(ord(c) < 32 for c in value):
        raise Problem(400, f"{label}: 1 to {limit} characters")
    return value.strip()


class SavedPlaces:
    """Mixed into CommunityMarket. Uses _saved_places: rider -> {place id: row}."""

    def _place_note(self, value):
        """A note for the driver, with phone numbers and emails hidden (as in messages)."""
        from .trip_contact import mask
        note = clean_text(value, NOTE_MAX, "Note for the driver", allow_none=True)
        return mask(note)[0] if note else None

    def _places_of(self, rider):
        return self._saved_places.setdefault(rider, {})

    def saved_places(self, rider):
        rows = sorted(self._saved_places.get(rider, {}).values(),
                      key=lambda p: (KINDS.index(p["kind"]), p["name"].lower()))
        return {"places": deepcopy(rows), "max": MAX_PLACES, "synthetic": True}

    def _place_once(self, rider, action, body, operation):
        key = (rider, "saved-place", action, request_id(body["request_id"]))
        prior = self._action_keys.get(key)
        if prior:
            if prior[0] != body:
                raise Problem(409, "Request ID reused with different details")
            return deepcopy(prior[1])
        result = operation()
        self._action_keys[key] = (deepcopy(body), deepcopy(result))
        return result

    def _one_of_kind(self, rider, kind, keep=None):
        if kind != "OTHER" and any(p["kind"] == kind and p["id"] != keep for p in self._places_of(rider).values()):
            raise Problem(409, f"You already have a {kind.title()} place. Change that one instead")

    def save_place(self, rider, body):
        if not isinstance(body, dict) or not {"request_id", "kind", "name", "point"} <= set(body) <= {"request_id", "kind", "name", "point", "pickup_note"}:
            raise Problem(400, "Unexpected or missing input fields; expected: request_id, kind, name, point, optional pickup_note")

        def operation():
            kind = get_enum(body["kind"], KINDS, "kind")
            name = clean_text(body["name"], NAME_MAX, "Name")
            point = places_geo.point(body["point"], "place")
            places_geo.area_of(point)                       # inside the service area
            note = self._place_note(body.get("pickup_note"))
            places = self._places_of(rider)
            if len(places) >= MAX_PLACES:
                raise Problem(409, f"You can save up to {MAX_PLACES} places")
            self._one_of_kind(rider, kind)
            pid = new_id()
            places[pid] = {"id": pid, "kind": kind, "name": name, "point": point, "pickup_note": note, "version": 1,
                           "updated_at": self.clock().isoformat()}
            self._event("PLACE_SAVED", pid, rider)
            return 201, deepcopy(places[pid])
        return self._place_once(rider, "save", body, operation)

    def _own_place(self, rider, pid):
        place = self._saved_places.get(rider, {}).get(pid)
        if not place:
            raise Problem(404, "Place not found")
        return place

    def update_place(self, rider, pid, body):
        allowed = {"request_id", "expected_version", "kind", "name", "point", "pickup_note"}
        if not isinstance(body, dict) or not {"request_id", "expected_version"} <= set(body) <= allowed or len(body) < 3:
            raise Problem(400, "Send request_id, expected_version and at least one of kind, name, point, pickup_note")

        def operation():
            place = self._own_place(rider, pid)
            if body["expected_version"] != place["version"]:
                raise Problem(409, "This place changed; refresh")
            change = {}
            if "kind" in body:
                change["kind"] = get_enum(body["kind"], KINDS, "kind")
                self._one_of_kind(rider, change["kind"], keep=pid)
            if "name" in body:
                change["name"] = clean_text(body["name"], NAME_MAX, "Name")
            if "point" in body:
                change["point"] = places_geo.point(body["point"], "place")
                places_geo.area_of(change["point"])
            if "pickup_note" in body:
                change["pickup_note"] = self._place_note(body["pickup_note"])
            place.update(change, version=place["version"] + 1, updated_at=self.clock().isoformat())
            return 200, deepcopy(place)
        return self._place_once(rider, "update:" + pid, body, operation)

    def delete_place(self, rider, pid, body):
        fields(body, ("request_id",))

        def operation():
            self._own_place(rider, pid)
            del self._saved_places[rider][pid]
            self._event("PLACE_DELETED", pid, rider)
            return 200, self.saved_places(rider)
        return self._place_once(rider, "delete:" + pid, body, operation)
