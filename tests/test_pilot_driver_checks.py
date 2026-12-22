# SPDX-License-Identifier: AGPL-3.0-only
"""#127: driver checks in the signed-in synthetic pilot, behind their own switch."""
import unittest
from datetime import timedelta
from unittest.mock import patch

from backend.pilot_market import PilotMarket
from tests import test_community_pilot as _base


class PilotDriverChecks(_base.PilotTests):
    def setUp(self):
        switch = patch.object(PilotMarket, "VERIFICATION", True)
        switch.start()
        self.addCleanup(switch.stop)
        super().setUp()

    def day(self, days):
        return (self.now.date() + timedelta(days=days)).isoformat()

    def scan(self, document, scenario="CLEAN", expires=None, driver="driver-test", expected=200):
        return self.post(driver, "/verification/scan", {"request_id": self.token(), "document": document,
                         "scenario": scenario, "expires_on": expires}, expected)

    def checked(self, driver="driver-test"):
        self.post(driver, "/verification/work-status", {"request_id": self.token(), "work_status": "US_CITIZEN"})
        self.scan("DRIVERS_LICENSE", expires=self.day(700), driver=driver)
        return self.scan("US_PASSPORT", driver=driver)

    def decide(self, decision="APPROVE", who="review-test", driver="driver-test", expected=200):
        v = self.get(driver, "/verification")
        return self.post(who, f"/admin/verifications/{self.actors[driver]}/decision",
                         {"request_id": self.token(), "decision": decision, "reason": "Checked the sample documents",
                          "expected_version": v["version"]}, expected)

    def onboard(self, driver="driver-test"):
        row = self.post(driver, "/onboarding", {"request_id": self.token(), "fixture": "VALID_TEST_DOCUMENTS"}, 201)
        self.post("review-test", f"/onboarding/{row['driver_id']}/decision", {"request_id": self.token(), "expected_version": row["version"],
                  "decision": "APPROVE", "reason": "SYNTHETIC_DOCUMENT_CHECKED"})

    def go_online(self, driver="driver-test", expected=200):
        a = self.get(driver, "/availability")
        return self.post(driver, "/availability", {"available": True, "until": (self.now + timedelta(days=1)).isoformat(),
                         "expected_version": a["version"], "request_id": self.token()}, expected)

    def can_drive(self, driver="driver-test"):
        return self.get(driver, "/driver/today")["online"]["effective"]

    def test_onboarding_alone_no_longer_lets_a_new_driver_drive(self):
        self.onboard()                                   # profile approved through onboarding
        self.bad(403, lambda: self.go_online())          # can't go online without checks
        self.assertFalse(self.can_drive())
        self.assertIn("Your driver checks aren't current", self.get("driver-test", "/driver/today")["online"]["reasons"])
        self.request()
        self.assertEqual(self.get("driver-test", "/invitations"), [])

    def test_clean_documents_still_wait_for_a_reviewer(self):
        self.onboard()
        v = self.checked()
        self.assertEqual((v["status"], v["reasons"]), ("NEEDS_REVIEW", ["INDEPENDENT_REVIEW"]))   # never automatic here
        self.assertFalse(self.can_drive())
        self.assertEqual(self.decide()["status"], "ACTIVE")
        self.go_online()
        self.assertTrue(self.can_drive())
        self.request()
        self.assertEqual(len(self.get("driver-test", "/invitations")), 1)

    def test_drivers_cannot_decide_checks(self):
        self.onboard()
        self.checked()
        version = self.get("driver-test", "/verification")["version"]
        self.bad(404, lambda: self.result("driver-test", "POST", f"/admin/verifications/{self.actors['driver-test']}/decision",
                                          {"request_id": self.token(), "decision": "APPROVE", "reason": "Approving myself please",
                                           "expected_version": version}))
        self.assertEqual(self.get("driver-test", "/verification")["status"], "NEEDS_REVIEW")

    def test_verified_documents_never_create_a_driver_profile(self):
        self.checked()                                   # no onboarding approval
        self.decide()
        self.assertFalse(self.can_drive())
        self.assertEqual(self.get("driver-test", "/vehicles"), [])   # no test car was handed out

    def test_an_expired_license_pauses_the_driver(self):
        self.onboard()
        self.checked()
        self.decide()
        self.go_online()
        self.post("driver-test", "/verification/work-status", {"request_id": self.token(), "work_status": "US_CITIZEN"})
        self.scan("DRIVERS_LICENSE", expires=self.day(2))
        self.decide()
        self.now += timedelta(days=3)
        self.login("driver-test")
        self.login("review-test")
        v = self.get("driver-test", "/verification")
        self.assertEqual(v["status"], "PAUSED")
        self.assertFalse(self.can_drive())
        self.bad(409, lambda: self.decide())             # an expired license can't be approved


for _name in [n for n in dir(_base.PilotTests) if n.startswith("test_")]:
    setattr(PilotDriverChecks, _name, None)   # those run in test_community_pilot


class SwitchOff(unittest.TestCase):
    def test_off_by_default(self):
        self.assertFalse(PilotMarket.VERIFICATION)
        self.assertFalse(PilotMarket.AUTO_APPROVE)
        self.assertFalse(PilotMarket.LEGACY_PASS)


if __name__ == "__main__":
    unittest.main()
