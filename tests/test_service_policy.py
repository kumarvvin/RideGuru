# SPDX-License-Identifier: AGPL-3.0-only
"""#140 versioned service rules: a reviewed draft turns services off or tightens limits for new bookings from its
effective time; rides already booked keep theirs; prices are not touched; history is append-only. Synthetic only."""
import unittest
from datetime import timedelta

from backend.app import Problem
from backend.community_market import DEMO_ACTORS
from backend.service_policy import BASE_VERSION, catalog, check_settings, services
from tests import test_case_queue as _queue, test_community_pilot as _base, test_payment_choice as _pay

A = DEMO_ACTORS.__getitem__
FULL = {"booking_days_ahead": 30, "max_open_per_rider": 20}


class ServicePolicyTests(_pay.PaymentChoice):
    seq = 0

    def staff(self, who, path, body=None):
        return self.market.dispatch("POST" if body is not None else "GET", path, A(who), body if body is not None else {})[1]

    def key(self):
        ServicePolicyTests.seq += 1
        return f"policy-test-{ServicePolicyTests.seq:06d}"

    def fails(self, status, fn):
        with self.assertRaises(Problem) as e:
            fn()
        self.assertEqual(e.exception.status, status, e.exception)
        return str(e.exception)

    def draft(self, disabled=(), limits=None, who="staff-ops"):
        return self.staff(who, "/admin/service-policy/drafts", {
            "request_id": self.key(), "start_from": "CURRENT", "reason": "DRIVER_SHORTAGE", "note": None,
            "settings": {"disabled": list(disabled), "limits": limits or dict(FULL)}})

    def submit(self, p, hours=1, who="staff-ops"):
        return self.staff(who, f"/admin/service-policy/{p['id']}/submit", {
            "request_id": self.key(), "expected_version": p["version"], "reason": "DRIVER_SHORTAGE", "note": None,
            "effective_from": (self.now + timedelta(hours=hours)).isoformat()})

    def review(self, p, decision="APPROVE", who="staff-admin", reason=None):
        return self.staff(who, f"/admin/service-policy/{p['id']}/review", {
            "request_id": self.key(), "expected_version": p["version"], "decision": decision, "note": None,
            "reason": reason or ("CHECKED_IMPACT" if decision == "APPROVE" else "NEEDS_CHANGES")})

    def publish(self, disabled=(), limits=None, hours=0.1):
        p = self.review(self.submit(self.draft(disabled, limits), hours))
        self.now += timedelta(hours=hours, minutes=1)
        return p

    def quote(self, rider="rider-a", pickup="v1-katy-0", dropoff="v1-iah-0", hours=3):
        from backend.itineraries import PLACES
        point = lambda i: {"lat": PLACES[i]["lat"], "lon": PLACES[i]["lon"], "label": PLACES[i]["label"]}
        return self.market.dispatch("POST", "/quotes", A(rider), {"pickup": point(pickup), "dropoff": point(dropoff),
                                    "pickup_at": (self.now + timedelta(hours=hours)).isoformat()})[1]

    # ---------- the read view ----------
    def test_everyone_on_the_team_sees_the_rules_and_where_they_come_from(self):
        view = self.staff("staff-auditor", "/admin/service-policy")
        self.assertEqual(view["current"]["version"], BASE_VERSION)
        self.assertEqual(view["current"]["settings"], {"disabled": [], "limits": FULL})
        self.assertFalse(view["can_propose"] or view["can_publish"], "the auditor reads, never changes")
        keys = {r["key"]: r for r in view["catalog"]["rules"]}
        self.assertEqual(keys["booking_days_ahead"]["value"], 30)
        self.assertFalse(keys["prices"]["adjustable"])
        self.assertTrue(all(r["source"] for r in view["catalog"]["rules"]), "every rule says where it lives")
        self.assertIn("AIRPORT:IAH", services())
        self.assertEqual({c["vehicle"] for c in catalog()["classes"]}, {"SEDAN", "COMFORT", "XL", "SUV", "PREMIUM"})
        ops = self.staff("staff-ops", "/admin/service-policy")
        self.assertEqual((ops["can_propose"], ops["can_publish"]), (True, False))
        self.assertEqual(self.call("rider-a", "/public/service-policy")["not_offered"], [])
        self.fails(400, lambda: self.staff("staff-ops", "/admin/service-policy?x=1"))

    # ---------- the workflow ----------
    def test_draft_preview_submit_and_independent_approval(self):
        rid = self.book(hours=6)                                  # an upcoming Katy -> IAH ride, waiting for a driver
        p = self.draft(["AREA:Katy"])
        self.assertEqual((p["state"], p["label"]), ("DRAFT", BASE_VERSION + ".1"))
        self.assertEqual(p["changes"], [{"what": "Katy", "change": "OFF"}])
        preview = self.staff("staff-ops", f"/admin/service-policy/{p['id']}/preview?effective_from="
                             + (self.now + timedelta(minutes=30)).isoformat().replace("+", "%2B"))
        self.assertEqual(preview["impact"]["rides_in_turned_off_services"], {"confirmed": 0, "waiting_for_driver": 1})
        self.assertIn("keep their booking", preview["impact"]["protected"])
        p = self.submit(p, hours=0.1)
        self.assertEqual(p["state"], "IN_REVIEW")
        self.assertEqual(p["impact_at_submit"]["rides_in_turned_off_services"]["waiting_for_driver"], 1)
        own = self.submit(self.draft(["AREA:Cypress"], who="reviewer"), who="reviewer")
        self.assertIn("Someone else", self.fails(403, lambda: self.review(own, who="reviewer")))
        self.fails(409, lambda: self.review({**p, "version": p["version"] - 1}))
        p = self.review(p)
        self.assertEqual((p["state"], p["reviewer"]), ("SCHEDULED", "staff-admin"))
        self.assertEqual(self.staff("staff-ops", "/admin/service-policy")["next"]["id"], p["id"])
        self.assertEqual(self.quote()["service_policy_version"], BASE_VERSION, "not yet: its time hasn't come")
        self.now += timedelta(minutes=7)
        self.assertEqual(self.staff("staff-ops", "/admin/service-policy")["current"]["version"], p["label"])
        self.assertIn("Katy", self.fails(409, self.quote))
        self.assertIn("Katy", self.fails(409, self.book))
        self.assertEqual(self.call("driver-a", "/public/service-policy")["not_offered"], ["Katy"])
        kept = self.ride(rid)
        self.assertEqual((kept["status"], kept["service_policy_version"]), ("REQUESTED", BASE_VERSION), "booked before: kept")
        self.assertTrue(self.invite("driver-a"), "drivers are still invited to the ride already booked")
        self.assign(rid)                                          # and it can still be assigned
        self.assertEqual(self.ride(rid)["status"], "ASSIGNED")
        self.assertEqual([h["action"] for h in next(v for v in self.staff("staff-auditor", "/admin/service-policy")["versions"]
                                                    if v["id"] == p["id"])["history"]],
                         ["DRAFTED", "SUBMITTED", "APPROVED"])
        actions = [e["action"] for e in self.staff("staff-auditor", "/admin/audit-log?limit=50")["items"]
                   if e["action"].startswith("service-policy")]
        self.assertEqual(sorted(actions), ["service-policy.approved", "service-policy.drafted", "service-policy.drafted",
                                           "service-policy.submitted", "service-policy.submitted"])

    def test_car_type_off_and_restore(self):
        before = {o["vehicle"]: o["suggested_fare_cents"] for o in self.quote()["options"]}
        self.publish(["CLASS:PREMIUM", "CLASS:SEDAN"])
        q = self.quote()
        self.assertEqual([o["vehicle"] for o in q["options"]], [v for v in before if v not in ("PREMIUM", "SEDAN")])
        self.assertEqual(q["unavailable_classes"], [
            {"vehicle": "SEDAN", "name": "Standard", "reason": "Standard cars aren't offered right now."},
            {"vehicle": "PREMIUM", "name": "Premium", "reason": "Premium cars aren't offered right now."}])
        for o in q["options"]:
            self.assertEqual(o["suggested_fare_cents"], before[o["vehicle"]], "prices of the other cars are unchanged")
        self.assertIn("Standard", self.fails(409, self.book))
        restore = self.staff("staff-ops", "/admin/service-policy/drafts", {
            "request_id": self.key(), "start_from": "BASE", "settings": None, "reason": "RESTORE_SERVICE", "note": None})
        self.assertEqual(restore["changes"], [{"what": "Premium cars", "change": "ON"}, {"what": "Standard cars", "change": "ON"}])
        self.review(self.submit(restore))
        self.now += timedelta(hours=1, minutes=1)
        self.assertIn("PREMIUM", [o["vehicle"] for o in self.quote()["options"]])

    def test_tighter_limits_apply_to_new_bookings_only(self):
        early = [self.book(hours=h) for h in (2, 3)]
        far = self.book(hours=24 * 20)
        self.publish(limits={"booking_days_ahead": 7, "max_open_per_rider": 2})
        self.assertIn("within the next 7 days", self.fails(400, lambda: self.book(hours=24 * 8)))
        self.assertIn("2 rides open", self.fails(409, lambda: self.book(hours=4)))
        self.assertEqual(self.ride(far)["status"], "REQUESTED", "the ride booked 20 days ahead is kept")
        self.assertTrue(all(self.ride(r)["status"] == "REQUESTED" for r in early))
        self.book(hours=4, rider="rider-b")
        self.fails(400, lambda: check_settings({"disabled": [], "limits": {"booking_days_ahead": 31, "max_open_per_rider": 2}}))
        self.fails(400, lambda: check_settings({"disabled": [], "limits": {"booking_days_ahead": 7, "max_open_per_rider": 0}}))

    def test_who_can_do_what(self):
        for who in ("staff-support", "staff-treasurer", "staff-auditor", "staff-admin"):
            self.fails(403, lambda: self.draft(["AREA:Katy"], who=who))
        p = self.draft(["AREA:Katy"])
        self.fails(409, lambda: self.submit(p, who="reviewer"))          # only the author submits
        p = self.submit(p)
        for who in ("staff-ops", "staff-support", "staff-auditor"):
            self.fails(403, lambda: self.review(p, who=who))
        self.assertEqual(self.review(p, who="reviewer")["state"], "SCHEDULED", "the lead may review someone else's draft")
        lead = self.submit(self.draft(["AREA:Cypress"], who="reviewer"), who="reviewer")
        self.fails(403, lambda: self.review(lead, who="reviewer"))     # nobody approves their own
        self.assertEqual(self.review(lead)["state"], "SCHEDULED")

    def test_bad_versions_and_times_are_refused(self):
        bad = lambda s: self.fails(400, lambda: self.draft(**s))
        bad({"disabled": ["AREA:Atlantis"]})
        bad({"disabled": ["AREA:Katy", "AREA:Katy"]})
        bad({"disabled": ["CLASS:" + v for v in ("SEDAN", "COMFORT", "XL", "SUV", "PREMIUM")]})
        bad({"limits": {"booking_days_ahead": 7}})
        bad({"limits": {"booking_days_ahead": "7", "max_open_per_rider": 2}})
        self.fails(400, lambda: self.staff("staff-ops", "/admin/service-policy/drafts", {
            "request_id": self.key(), "start_from": "CURRENT", "settings": None, "reason": "BORED", "note": None}))
        same = self.staff("staff-ops", "/admin/service-policy/drafts", {
            "request_id": self.key(), "start_from": "CURRENT", "settings": None, "reason": "TEST_SCENARIO", "note": None})
        self.assertIn("changes nothing", self.fails(409, lambda: self.submit(same)))
        p = self.draft(["AREA:Katy"])
        self.fails(409, lambda: self.submit(p, hours=-1))                   # in the past
        self.fails(400, lambda: self.submit(p, hours=24 * 31))              # too far ahead
        p = self.submit(p, hours=1)
        self.now += timedelta(hours=2)                                       # nobody reviewed it before its time
        self.assertIn("passed", self.fails(409, lambda: self.review(p)))
        self.assertEqual(self.staff("staff-ops", "/admin/service-policy")["current"]["version"], BASE_VERSION)

    def test_idempotent_withdraw_and_history_is_kept(self):
        body = {"request_id": "policy-replay-0001", "start_from": "CURRENT", "reason": "WEATHER", "note": "Call 555 010 0199",
                "settings": {"disabled": ["AIRPORT:HOU"], "limits": dict(FULL)}}
        first = self.staff("staff-ops", "/admin/service-policy/drafts", dict(body))
        self.assertEqual(self.staff("staff-ops", "/admin/service-policy/drafts", dict(body))["id"], first["id"])
        self.fails(409, lambda: self.staff("staff-ops", "/admin/service-policy/drafts", {**body, "reason": "MISTAKE"}))
        self.assertNotIn("0199", first["history"][0]["note"] or "", "notes are redacted")
        p = self.review(self.submit(first, hours=3))
        self.fails(403, lambda: self.staff("staff-ops", f"/admin/service-policy/{p['id']}/withdraw", {
            "request_id": self.key(), "expected_version": p["version"], "reason": "MISTAKE", "note": None}))
        p = self.staff("staff-admin", f"/admin/service-policy/{p['id']}/withdraw", {
            "request_id": self.key(), "expected_version": p["version"], "reason": "MISTAKE", "note": None})
        self.assertEqual(p["state"], "WITHDRAWN")
        self.now += timedelta(hours=4)
        self.assertEqual(self.staff("staff-ops", "/admin/service-policy")["current"]["version"], BASE_VERSION)
        rejected = self.review(self.submit(self.draft(["AREA:Katy"])), decision="REJECT")
        self.assertEqual(rejected["state"], "REJECTED")
        self.fails(409, lambda: self.review(rejected))
        live = self.publish(["AREA:Cypress"])
        self.assertIn("already in effect", self.fails(409, lambda: self.staff("staff-admin", f"/admin/service-policy/{live['id']}/withdraw", {
            "request_id": self.key(), "expected_version": self.staff("staff-ops", "/admin/service-policy")["versions"][0]["version"],
            "reason": "MISTAKE", "note": None})))
        states = [v["state"] for v in self.staff("staff-auditor", "/admin/service-policy")["versions"]]
        self.assertEqual(states, ["IN_EFFECT", "REJECTED", "WITHDRAWN"], "nothing is deleted")

    def test_later_version_supersedes_and_driver_business_follows_the_rules(self):
        self.publish(["AREA:Katy"])
        second = self.publish(["AREA:Cypress"])
        view = self.staff("staff-ops", "/admin/service-policy")
        self.assertEqual([v["state"] for v in view["versions"]], ["IN_EFFECT", "SUPERSEDED"])
        self.assertEqual(view["versions"][0]["changes"], [{"what": "Cypress", "change": "OFF"}, {"what": "Katy", "change": "ON"}],
                         "an applied version shows what it changed from the version before it")
        self.assertEqual((view["versions"][0]["compared_with"], view["versions"][1]["compared_with"]), (BASE_VERSION + ".1", BASE_VERSION))
        self.assertEqual(view["current"]["version"], second["label"])
        self.assertEqual(self.quote()["service_policy_version"], second["label"], "Katy is back on with the later version")


class PilotServicePolicy(_base.PilotTests):
    staff = _queue.PilotQueue.staff

    def test_signed_in_flow_survives_a_restart_and_keeps_booked_rides(self):
        ops = self.staff("ops-one", "OPERATIONS")
        self.approve()
        booked = self.request()
        p = self.post("ops-one", "/admin/service-policy/drafts", {"request_id": self.token(), "start_from": "CURRENT",
                      "reason": "AIRPORT_DISRUPTION", "note": None,
                      "settings": {"disabled": ["AREA:Katy"], "limits": dict(FULL)}}, 201)
        self.assertEqual(p["author"], ops)
        p = self.post("ops-one", f"/admin/service-policy/{p['id']}/submit", {"request_id": self.token(), "expected_version": p["version"],
                      "reason": "AIRPORT_DISRUPTION", "note": None, "effective_from": (self.now + timedelta(minutes=5)).isoformat()})
        self.assertEqual(p["impact_at_submit"]["rides_in_turned_off_services"]["waiting_for_driver"], 1)
        self.bad(403, lambda: self.post("ops-one", f"/admin/service-policy/{p['id']}/review", {"request_id": self.token(),
                 "expected_version": p["version"], "decision": "APPROVE", "reason": "CHECKED_IMPACT", "note": None}))
        self.post("review-test", f"/admin/service-policy/{p['id']}/review", {"request_id": self.token(), "expected_version": p["version"],
                  "decision": "APPROVE", "reason": "CHECKED_IMPACT", "note": None})
        self.now += timedelta(minutes=6)
        self.market = self.reopen()                                   # a restart keeps the version and its history
        self.assertEqual(self.get("review-test", "/admin/service-policy")["current"]["version"], p["label"])
        with self.assertRaises(Problem) as e:
            self.request(minutes=120)
        self.assertEqual((e.exception.status, str(e.exception.args[1])), (409, "Rides in Katy aren't offered right now."))
        self.assertEqual(self.current(booked)["service_policy_version"], BASE_VERSION)
        self.checkout(booked, self.bid())                             # the ride booked before still goes ahead
        self.assertEqual(self.current(booked)["status"], "ASSIGNED")
        self.assertEqual(self.get("rider-test", "/public/service-policy")["not_offered"], ["Katy"])
        audit = [e["action"] for e in self.get("review-test", "/admin/audit-log?limit=50")["items"]]
        self.assertIn("service-policy.approved", audit)


class StoreTests(unittest.TestCase):
    def test_versions_survive_a_restart(self):
        import tempfile
        from datetime import datetime, timezone
        from pathlib import Path
        from backend.community_store import SQLiteMarket
        now = [datetime(2026, 12, 19, 12, tzinfo=timezone.utc)]
        with tempfile.TemporaryDirectory() as d:
            db = Path(d) / "m.sqlite3"
            m = SQLiteMarket(db, clock=lambda: now[0])
            m.dispatch("POST", "/admin/service-policy/drafts", A("staff-ops"), {
                "request_id": "policy-store-0001", "start_from": "CURRENT", "reason": "WEATHER", "note": None,
                "settings": {"disabled": ["AREA:Katy"], "limits": dict(FULL)}})
            again = SQLiteMarket(db, clock=lambda: now[0])
            versions = again.dispatch("GET", "/admin/service-policy", A("staff-ops"), {})[1]["versions"]
            self.assertEqual([v["state"] for v in versions], ["DRAFT"])


def load_tests(loader, tests, pattern):
    """Only the tests written here: the shared base classes' own tests already run in their files."""
    suite = unittest.TestSuite()
    for cls in (ServicePolicyTests, PilotServicePolicy, StoreTests):
        suite.addTests(cls(name) for name in sorted(vars(cls)) if name.startswith("test_"))
    return suite


if __name__ == "__main__":
    unittest.main()
