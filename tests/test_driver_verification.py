# SPDX-License-Identifier: AGPL-3.0-only
"""Driver verification: license, citizenship or work authorization, expiry and team review."""
import unittest
from datetime import datetime, timedelta, timezone

from backend.app import Problem
from backend.community_market import DEMO_ACTORS, CommunityMarket

NOW = datetime(2026, 12, 21, 14, 0, tzinfo=timezone.utc)  # a Monday
NEW = "driver-unverified"


class VerificationTests(unittest.TestCase):
    def setUp(self):
        self.now = NOW
        self.m = CommunityMarket(clock=lambda: self.now)
        self.n = 0

    def call(self, who, method, path, body=None):
        return self.m.dispatch(method, path, DEMO_ACTORS[who], body)[1]

    def refused(self, who, method, path, body=None):
        with self.assertRaises(Problem) as ctx:
            self.m.dispatch(method, path, DEMO_ACTORS[who], body)
        return ctx.exception

    def key(self):
        self.n += 1
        return f"verify-key-{self.n:04d}"

    def scan(self, document, scenario="CLEAN", expires=None, who=NEW):
        return self.call(who, "POST", "/verification/scan", {"request_id": self.key(), "document": document,
                         "scenario": scenario, "expires_on": expires})

    def status(self, work, who=NEW):
        return self.call(who, "POST", "/verification/work-status", {"request_id": self.key(), "work_status": work})

    def in_days(self, days):
        return (self.now.date() + timedelta(days=days)).isoformat()

    def decide(self, decision, who="staff-membership", driver=NEW, reason="Checked the documents carefully"):
        version = self.m._verifications[driver]["version"]
        return self.call(who, "POST", f"/admin/verifications/{driver}/decision",
                         {"request_id": self.key(), "decision": decision, "reason": reason, "expected_version": version})

    def test_a_new_driver_cannot_drive_until_verified(self):
        v = self.call(NEW, "GET", "/verification")
        self.assertEqual((v["status"], v["needs"]), ("NOT_STARTED", ["DRIVERS_LICENSE", "WORK_STATUS"]))
        self.assertFalse(self.m._verified(NEW))
        self.assertEqual(self.call(NEW, "GET", "/invitations"), [])

    def test_a_citizen_with_clean_checks_is_approved_automatically(self):
        self.scan("DRIVERS_LICENSE", expires=self.in_days(900))
        v = self.status("US_CITIZEN")
        self.assertEqual(v["needs"], ["US_PASSPORT"])
        # A driver's license doesn't prove citizenship; a passport does.
        self.assertEqual(self.refused(NEW, "POST", "/verification/scan", {"request_id": self.key(), "document": "GREEN_CARD",
                         "scenario": "CLEAN", "expires_on": None}).status, 409)
        v = self.scan("US_PASSPORT")
        self.assertEqual((v["status"], v["decided_by"]), ("ACTIVE", "AUTOMATIC"))
        self.assertTrue(self.m._verified(NEW))
        version = self.call(NEW, "GET", "/availability")["version"]
        self.call(NEW, "POST", "/availability", {"request_id": self.key(), "available": True,
                  "until": (self.now + timedelta(days=1)).isoformat(), "expected_version": version})

    def test_failed_checks_go_to_the_membership_team(self):
        self.scan("DRIVERS_LICENSE", "FACE_NO_MATCH", self.in_days(900))
        self.status("PERMANENT_RESIDENT")
        v = self.scan("GREEN_CARD")
        self.assertEqual((v["status"], v["reasons"]), ("NEEDS_REVIEW", ["FACE_NO_MATCH"]))
        queue = self.call("staff-membership", "GET", "/admin/verifications")
        self.assertEqual((queue[0]["driver_id"], queue[0]["status"]), (NEW, "NEEDS_REVIEW"))
        self.assertEqual(self.refused("staff-support", "POST", f"/admin/verifications/{NEW}/decision",
                         {"request_id": self.key(), "decision": "APPROVE", "reason": "looks fine to me", "expected_version": 1}).status, 403)
        self.assertEqual(self.decide("APPROVE")["status"], "ACTIVE")
        log = self.call("staff-auditor", "GET", "/admin/audit")
        self.assertEqual((log[0]["actor"], log[0]["action"], log[0]["target"]), ("staff-membership", "verification.approve", NEW))

    def test_work_permits_always_get_a_person_and_expire(self):
        self.scan("DRIVERS_LICENSE", expires=self.in_days(900))
        self.status("WORK_PERMIT")
        v = self.scan("EAD", expires=self.in_days(45))
        self.assertEqual((v["status"], v["reasons"]), ("NEEDS_REVIEW", ["WORK_DOCUMENT_REVIEW"]))
        self.decide("APPROVE")
        v = self.call(NEW, "GET", "/verification")
        self.assertEqual(v["reminders"], [f"EAD:{self.in_days(45)}:60"])
        self.now += timedelta(days=16)
        self.assertIn(":30", self.call(NEW, "GET", "/verification")["reminders"][-1])
        # On the end date, the driver is paused and can't go online.
        self.now += timedelta(days=29)
        v = self.call(NEW, "GET", "/verification")
        self.assertEqual((v["status"], v["reasons"]), ("PAUSED", ["EXPIRED_WORK_PERMIT"]))
        self.assertFalse(self.m._verified(NEW))
        # A renewal receipt extends it once a person checks it.
        v = self.scan("EAD_RENEWAL_RECEIPT", expires=self.in_days(400))
        self.assertEqual(v["status"], "NEEDS_REVIEW")
        self.assertEqual(self.decide("APPROVE")["status"], "ACTIVE")

    def test_permanent_residents_are_not_rechecked_when_the_card_expires(self):
        self.scan("DRIVERS_LICENSE", expires=self.in_days(900))
        self.status("PERMANENT_RESIDENT")
        with self.assertRaises(Problem):
            self.scan("GREEN_CARD", expires=self.in_days(10))
        self.assertEqual(self.scan("GREEN_CARD")["status"], "ACTIVE")
        self.now += timedelta(days=600)
        self.assertEqual(self.call(NEW, "GET", "/verification")["status"], "ACTIVE")

    def test_an_expired_license_pauses_and_returns_booked_rides(self):
        self.scan("DRIVERS_LICENSE", expires=self.in_days(3))
        self.status("US_CITIZEN")
        self.scan("US_PASSPORT")
        self.now += timedelta(days=3)
        v = self.call(NEW, "GET", "/verification")
        self.assertEqual((v["status"], v["reasons"]), ("PAUSED", ["EXPIRED_LICENSE"]))
        self.assertEqual(self.refused("staff-membership", "POST", f"/admin/verifications/{NEW}/decision", {
            "request_id": self.key(), "decision": "APPROVE", "reason": "Trying to approve it",
            "expected_version": self.m._verifications[NEW]["version"]}).status, 409)
        self.assertEqual(self.scan("DRIVERS_LICENSE", expires=self.in_days(1500))["status"], "ACTIVE")

    def test_background_rejection_needs_a_notice_and_five_business_days(self):
        self.scan("DRIVERS_LICENSE", "BACKGROUND_RECORD", self.in_days(900))
        self.status("US_CITIZEN")
        self.assertEqual(self.scan("US_PASSPORT")["reasons"], ["BACKGROUND_RECORD"])
        self.assertEqual(self.refused("staff-membership", "POST", f"/admin/verifications/{NEW}/decision", {
            "request_id": self.key(), "decision": "REJECT", "reason": "Record found in check",
            "expected_version": self.m._verifications[NEW]["version"]}).status, 409)
        v = self.decide("NOTICE", reason="Record found in the background check")
        self.assertEqual(v["notice"]["final_decision_after"][:10], "2026-12-28")
        self.call(NEW, "POST", "/verification/dispute", {"request_id": self.key(), "message": "That record isn't mine."})
        self.now += timedelta(days=3)
        with self.assertRaises(Problem):
            self.decide("REJECT")
        self.now += timedelta(days=4)
        self.assertEqual(self.decide("REJECT")["status"], "NOT_APPROVED")

    def test_unreadable_scans_ask_for_another_try(self):
        self.assertEqual(self.refused(NEW, "POST", "/verification/scan", {"request_id": self.key(), "document": "DRIVERS_LICENSE",
                         "scenario": "UNREADABLE", "expires_on": self.in_days(100)}).status, 422)
        self.assertEqual(self.refused(NEW, "POST", "/verification/scan", {"request_id": self.key(), "document": "DRIVERS_LICENSE",
                         "scenario": "CLEAN", "expires_on": self.in_days(-1)}).status, 409)

    def test_demo_drivers_start_verified(self):
        a = self.call("driver-a", "GET", "/verification")
        b = self.call("driver-b", "GET", "/verification")
        self.assertEqual((a["status"], a["work_status"], b["work_status"]), ("ACTIVE", "US_CITIZEN", "PERMANENT_RESIDENT"))


if __name__ == "__main__":
    unittest.main()
