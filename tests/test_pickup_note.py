# SPDX-License-Identifier: AGPL-3.0-only
"""#91: a note for the driver at pickup, seen only by the rider and the assigned driver."""
import json
import unittest
from datetime import timedelta

from tests import test_community_pilot as _base


class PickupNoteTests(_base.PilotTests):
    def book(self, note=None, minutes=90):
        body = {"request_id": self.token(), "origin_id": "v1-katy-0", "destination_id": "v1-iah-0",
                "pickup_at": (self.now + timedelta(minutes=minutes)).isoformat(), "return_at": None,
                "vehicle": "SEDAN", "seats": 1, "bags": 1}
        if note is not None:
            body["pickup_note"] = note
        rid = self.post("rider-test", "/itineraries", body, 201)["ride_ids"][0]
        return self.current({"id": rid})

    def note(self, r, text, expected=200):
        return self.post("rider-test", f"/requests/{r['id']}/pickup-note", {"request_id": self.token(), "note": text}, expected)

    def test_note_at_booking_reaches_only_the_assigned_driver(self):
        self.approve()
        self.register("driver-two", "driver")
        self.approve("driver-two")
        r = self.book("Gate code 1234, blue door")
        self.assertEqual(r["pickup_note"]["text"], "Gate code 1234, blue door")
        invites = self.get("driver-test", "/invitations")
        self.assertNotIn("Gate code", json.dumps(invites))              # never in invitations
        o = self.bid()
        self.checkout(r, o)
        mine = next(x for x in self.get("driver-test", "/assignments") if x["id"] == r["id"])
        self.assertEqual(mine["pickup_note"]["text"], "Gate code 1234, blue door")
        self.assertNotIn("Gate code", json.dumps(self.get("driver-two", "/invitations")))
        self.assertNotIn("Gate code", json.dumps(self.get("driver-two", "/assignments")))

    def test_edit_until_the_ride_starts_with_contact_details_hidden(self):
        self.approve()
        r = self.book(minutes=60)
        self.assertNotIn("pickup_note", r)
        res = self.note(r, "Call 713-555-0142 or mail me@example.test")
        self.assertEqual(res["pickup_note"]["text"], "Call [number hidden] or mail [email hidden]")
        self.checkout(r, self.bid())
        self.assertEqual(self.note(r, "Side entrance")["pickup_note"]["version"], 2)
        self.assertIsNone(self.note(r, None)["pickup_note"])           # cleared
        self.bad(400, lambda: self.note(r, "x" * 201))
        self.complete(r)
        self.bad(409, lambda: self.note(r, "Too late"))

    def test_only_the_rider_can_write_it(self):
        self.approve()
        r = self.book()
        self.register("rider-two", "passenger")
        self.bad(404, lambda: self.post("rider-two", f"/requests/{r['id']}/pickup-note", {"request_id": self.token(), "note": "x"}))
        self.bad(404, lambda: self.post("driver-test", f"/requests/{r['id']}/pickup-note", {"request_id": self.token(), "note": "x"}))

    def test_bad_note_creates_no_ride(self):
        self.approve()
        before = len(self.get("rider-test", "/requests"))
        self.bad(400, lambda: self.book("x" * 500))
        self.assertEqual(len(self.get("rider-test", "/requests")), before)


for _name in [n for n in dir(_base.PilotTests) if n.startswith("test_")]:
    setattr(PickupNoteTests, _name, None)

if __name__ == "__main__":
    unittest.main()
