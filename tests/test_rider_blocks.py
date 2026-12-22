# SPDX-License-Identifier: AGPL-3.0-only
"""#94: a rider blocks a driver from a past ride; the driver is never matched with them again."""
import json
import unittest

from tests import test_community_pilot as _base


class RiderBlockTests(_base.PilotTests):
    def block(self, r, expected=200):
        return self.post("rider-test", f"/requests/{r['id']}/block-driver", {"request_id": self.token()}, expected)

    def test_blocked_driver_gets_no_invitations_and_other_drivers_still_do(self):
        r = self.assigned()
        self.bad(409, lambda: self.block(r))                       # not a past ride yet
        self.complete(r)
        b = self.block(r)
        self.assertEqual(b["driver"], self.current(r)["driver"])
        self.assertEqual(self.block(r)["id"], b["id"])              # blocking twice is the same block
        self.register("driver-two", "driver")
        self.approve("driver-two")
        nxt = self.request(minutes=180)
        self.assertEqual(self.get("driver-test", "/invitations"), [])
        self.assertEqual(len(self.get("driver-two", "/invitations")), 1)
        self.register("rider-two", "passenger")
        self.request("rider-two", minutes=240)                     # other riders still reach the blocked driver
        self.assertEqual(len(self.get("driver-test", "/invitations")), 1)
        self.assertNotIn("rider-test", json.dumps(self.get("driver-test", "/invitations")))
        self.assertTrue(nxt)

    def test_existing_offer_disappears_and_unblock_restores(self):
        r = self.assigned()
        self.complete(r)
        nxt = self.request(minutes=180)
        o = self.bid()                                             # an offer made before the block
        b = self.block(r)
        self.assertEqual(self.get("rider-test", f"/requests/{nxt['id']}/offers"), [])
        self.bad(409, lambda: self.checkout(nxt, o))
        listed = self.get("rider-test", "/blocked-drivers")
        self.assertEqual([x["id"] for x in listed["drivers"]], [b["id"]])
        self.post("rider-test", f"/blocked-drivers/{b['id']}/unblock", {"request_id": self.token()})
        self.assertEqual(self.get("rider-test", "/blocked-drivers")["drivers"], [])
        before = len(self.get("driver-test", "/invitations"))
        self.request(minutes=300)                                  # new rides reach the driver again
        self.assertEqual(len(self.get("driver-test", "/invitations")), before + 1)

    def test_only_the_rider_and_survives_restart(self):
        r = self.assigned()
        self.complete(r)
        self.register("rider-two", "passenger")
        self.bad(404, lambda: self.post("rider-two", f"/requests/{r['id']}/block-driver", {"request_id": self.token()}))
        self.bad(404, lambda: self.post("driver-test", f"/requests/{r['id']}/block-driver", {"request_id": self.token()}))
        self.block(r)
        self.reopen()
        self.request(minutes=180)
        self.assertEqual(self.get("driver-test", "/invitations"), [])


for _name in [n for n in dir(_base.PilotTests) if n.startswith("test_")]:
    setattr(RiderBlockTests, _name, None)

if __name__ == "__main__":
    unittest.main()
