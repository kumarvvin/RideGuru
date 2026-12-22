# SPDX-License-Identifier: AGPL-3.0-only
"""#90: emergency contacts and SOS for riders and drivers (simulated messages only)."""
import unittest

from tests import test_community_pilot as _base


class EmergencyTests(_base.PilotTests):
    def contact(self, who, name, number, expected=201):
        return self.post(who, "/emergency-contacts", {"request_id": self.token(), "name": name, "number": number}, expected)

    def sos(self, who, r, expected=201):
        return self.post(who, f"/requests/{r['id']}/sos", {"request_id": self.token()}, expected)

    def test_contacts_limits_and_privacy(self):
        a = self.contact("rider-test", "Test Contact A", "(713) 555-0142")
        self.assertEqual(a["number_hint"], "•••-0142")
        self.assertNotIn("number", a)
        self.contact("rider-test", "Test Contact B", "713-555-0143")
        self.contact("rider-test", "Test Contact C", "7135550144")
        self.bad(409, lambda: self.contact("rider-test", "Test Contact D", "713-555-0145"))   # 3 at most
        self.bad(400, lambda: self.contact("rider-test", "Real number", "713-555-1234"))       # fictional only
        self.assertEqual(self.get("driver-test", "/emergency-contacts")["contacts"], [])       # private
        self.post("rider-test", f"/emergency-contacts/{a['id']}/delete", {"request_id": self.token()})
        self.assertEqual(len(self.get("rider-test", "/emergency-contacts")["contacts"]), 2)

    def test_sos_alerts_contacts_with_a_trip_link_then_safe(self):
        self.contact("rider-test", "Test Contact A", "713-555-0142")
        gone = self.contact("rider-test", "Test Contact B", "713-555-0143")
        self.post("rider-test", f"/emergency-contacts/{gone['id']}/delete", {"request_id": self.token()})  # revoked: no alert
        r = self.assigned()
        alert = self.sos("rider-test", r)
        self.assertEqual(alert["status"], "ACTIVE")
        self.assertIn("911", alert["call_911"])
        self.assertEqual([s["to"] for s in alert["sent"]], ["Test Contact A"])
        self.assertTrue(all(s["simulated"] for s in alert["sent"]))
        token = alert["trip_link_path"].split("/t/")[1]
        trip = self.get(None, "/public/trip/" + token)
        self.assertEqual(trip["status"], "ASSIGNED")
        self.assertNotIn("rider-test", str(trip))
        self.assertEqual(self.sos("rider-test", r, 200)["id"], alert["id"])                   # one active alert per ride
        staff = self.get("review-test", "/sos-alerts")
        self.assertEqual([(a["id"], a["status"], a["contacts_alerted"]) for a in staff], [(alert["id"], "ACTIVE", 1)])
        self.assertNotIn("sent", staff[0])                                                     # staff don't see contacts
        self.assertEqual(self.current(r)["status"], "ASSIGNED")                                # the ride isn't held
        safe = self.post("rider-test", f"/sos/{alert['id']}/safe", {"request_id": self.token()})
        self.assertEqual(safe["status"], "SAFE")
        self.assertEqual(safe["sent"][-1]["kind"], "ALL_CLEAR")
        self.bad(409, lambda: self.post("rider-test", f"/sos/{alert['id']}/safe", {"request_id": self.token()}))

    def test_driver_sos_and_staff_close_after_ride_end(self):
        self.contact("driver-test", "Test Contact D", "281-555-0150")
        r = self.assigned()
        alert = self.sos("driver-test", r)
        self.assertEqual((alert["role"], alert["contacts_alerted"]), ("DRIVER", 1))
        self.bad(404, lambda: self.post("rider-test", f"/sos/{alert['id']}/safe", {"request_id": self.token()}))
        self.complete(r)
        token = alert["trip_link_path"].split("/t/")[1]
        self.assertEqual(self.get(None, "/public/trip/" + token)["status"], "ENDED")         # link ends with the ride
        self.assertEqual(self.get("review-test", "/sos-alerts")[0]["status"], "ACTIVE")          # the alert isn't lost
        closed = self.post("review-test", f"/sos-alerts/{alert['id']}/close", {"request_id": self.token()})
        self.assertEqual(closed["status"], "CLOSED_BY_STAFF")

    def test_sos_needs_a_live_ride_of_your_own(self):
        self.approve()
        r = self.request()
        self.bad(409, lambda: self.sos("rider-test", r))                                       # not yet assigned
        self.register("rider-two", "passenger")
        self.checkout(r, self.bid())
        self.bad(404, lambda: self.sos("rider-two", r))
        self.reopen()
        self.assertEqual(len(self.get("rider-test", "/emergency-contacts")["contacts"]), 0)


for _name in [n for n in dir(_base.PilotTests) if n.startswith("test_")]:
    setattr(EmergencyTests, _name, None)

if __name__ == "__main__":
    unittest.main()
