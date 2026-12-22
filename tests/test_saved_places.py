# SPDX-License-Identifier: AGPL-3.0-only
"""#92: Home, Work and other places saved on the rider's account."""
import unittest

from tests import test_community_pilot as _base

HOME = {"lat": 29.7858, "lon": -95.8245, "label": "12345 Example Pine Court"}   # synthetic, in Katy
WORK = {"lat": 29.7604, "lon": -95.3698, "label": "Test Office Plaza"}


class SavedPlacesTests(_base.PilotTests):
    def save(self, kind="HOME", name="Home", point=HOME, who="rider-test", expected=201, **extra):
        return self.post(who, "/saved-places", {"request_id": self.token(), "kind": kind, "name": name, "point": point, **extra}, expected)

    def test_save_rename_and_delete_on_the_account(self):
        home = self.save(pickup_note="Gate code 1234, blue door")
        self.save("WORK", "Work", WORK)
        self.save("OTHER", "Gym", WORK)
        listed = self.get("rider-test", "/saved-places")["places"]
        self.assertEqual([p["kind"] for p in listed], ["HOME", "WORK", "OTHER"])
        self.assertEqual(listed[0]["pickup_note"], "Gate code 1234, blue door")
        renamed = self.post("rider-test", f"/saved-places/{home['id']}/update",
                            {"request_id": self.token(), "expected_version": 1, "name": "Home sweet home"})
        self.assertEqual((renamed["name"], renamed["version"]), ("Home sweet home", 2))
        self.bad(409, lambda: self.post("rider-test", f"/saved-places/{home['id']}/update",
                                        {"request_id": self.token(), "expected_version": 1, "name": "Stale"}))
        left = self.post("rider-test", f"/saved-places/{home['id']}/delete", {"request_id": self.token()})
        self.assertEqual([p["kind"] for p in left["places"]], ["WORK", "OTHER"])

    def test_it_survives_a_restart_and_another_device(self):
        self.save()
        self.market = self.reopen()                     # a fresh server process on the same database
        self.login("rider-test")                        # a second sign-in, as from another device
        self.assertEqual(self.get("rider-test", "/saved-places")["places"][0]["name"], "Home")

    def test_private_to_the_rider(self):
        place = self.save()
        self.register("rider-two", "passenger")
        self.assertEqual(self.get("rider-two", "/saved-places")["places"], [])
        self.bad(404, lambda: self.post("rider-two", f"/saved-places/{place['id']}/delete", {"request_id": self.token()}))
        self.bad(404, lambda: self.get("driver-test", "/saved-places"))

    def test_rules(self):
        self.save()
        self.bad(409, lambda: self.save(name="Second home"))                            # one Home
        self.bad(400, lambda: self.save("OTHER", "Far", {"lat": 40.71, "lon": -74.0}))  # outside Houston
        self.bad(400, lambda: self.save("OTHER", "", WORK))
        self.bad(400, lambda: self.save("OTHER", "Bad", WORK, pickup_note="x" * 201))
        masked = self.save("OTHER", "Masked", WORK, pickup_note="Call me at 713 555 0142")
        self.assertEqual(masked["pickup_note"], "Call me at [number hidden]")
        body = {"request_id": "same-key-0001", "kind": "OTHER", "name": "Once", "point": WORK}
        first = self.post("rider-test", "/saved-places", body, 201)
        self.assertEqual(self.post("rider-test", "/saved-places", body, 201)["id"], first["id"])   # safe retry


for _name in [n for n in dir(_base.PilotTests) if n.startswith("test_")]:
    setattr(SavedPlacesTests, _name, None)

if __name__ == "__main__":
    unittest.main()
