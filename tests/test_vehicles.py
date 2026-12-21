# SPDX-License-Identifier: AGPL-3.0-only
"""Driver vehicles: VIN checks, classification, review, switching cars, upkeep, holds and rider reports."""
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from backend import vehicles as V
from backend.app import Problem
from backend.community_market import DEMO_ACTORS
from backend.community_store import SQLiteMarket
from backend.eligibility import evaluate

TODAY = date(2026, 12, 21)


def car(**over):
    base = {"vin": V.sample_vin(2023, 7), "plate": "TST1234", "plate_state": "TX", "county": "Harris", "make": "Toyota",
            "model": "Camry", "model_year": 2023, "body": "SEDAN", "doors": 4, "passenger_seats": 4, "exterior_color": "WHITE",
            "interior_color": "BLACK", "interior": "CLOTH", "fuel": "HYBRID", "title": "CLEAN", "commercial_markings": False,
            "wheelchair_ramp": False}
    base.update(over)
    if "model_year" in over and "vin" not in over:
        base["vin"] = V.sample_vin(over["model_year"], 7)
    return base


class Rules(unittest.TestCase):
    def test_vin_check_digit_and_year_code(self):
        vin = V.sample_vin(2023)
        self.assertIsNone(V.valid_vin(vin, 2023))
        self.assertIn("year code", V.valid_vin(vin, 2022))
        bad = vin[:8] + ("0" if vin[8] != "0" else "1") + vin[9:]
        self.assertIn("check digit", V.valid_vin(bad, 2023))
        self.assertIn("without I, O or Q", V.valid_vin("I" * 17, 2023))
        self.assertIsNone(V.valid_vin("1M8GDM9AXKP042788", 2019), "a published check-digit example passes")

    def classes(self, **over):
        return V.classify(V.parse_car(car(**over), TODAY), TODAY)

    def test_standard_sedan_is_standard_only(self):
        c = self.classes()
        # A sedan trunk is guessed at 3 bags; Comfort needs 4, so only a reviewer's measurement can add it.
        self.assertEqual(c["classes"], ["SEDAN"])
        self.assertEqual(c["tiers"], ["STANDARD"])
        self.assertTrue(any(u.startswith("Premium") for u in c["upgrades"]))

    def test_old_car_keeps_standard_loses_comfort_and_too_old_is_not_eligible(self):
        self.assertEqual(self.classes(model_year=2016)["classes"], ["SEDAN"])
        out = self.classes(model_year=TODAY.year - 13)   # 13 years: past every class limit
        self.assertEqual(out["classes"], [])
        self.assertTrue(out["not_eligible"][0].startswith("Older than 12 years"))

    def test_three_row_suv_is_xl_and_suv(self):
        self.assertEqual(self.classes(body="SUV", passenger_seats=6, model_year=2022)["classes"], ["SEDAN", "COMFORT", "XL", "SUV"])

    def test_premium_needs_luxury_black_on_black_leather(self):
        lux = dict(make="Lexus", model="ES", exterior_color="BLACK", interior="LEATHER", model_year=2024)
        self.assertIn("PREMIUM", self.classes(**lux)["classes"])
        self.assertIn("EXECUTIVE", self.classes(**lux)["tiers"])
        self.assertNotIn("PREMIUM", self.classes(**{**lux, "exterior_color": "WHITE"})["classes"])
        self.assertNotIn("PREMIUM", self.classes(**{**lux, "interior": "CLOTH"})["classes"])
        self.assertNotIn("PREMIUM", self.classes(**{**lux, "model_year": 2019})["classes"])

    def test_blockers(self):
        for over, text in (({"doors": 2}, "4 doors"), ({"title": "SALVAGE"}, "titles"), ({"commercial_markings": True}, "markings"),
                           ({"passenger_seats": 3}, "4 passengers"), ({"passenger_seats": 8}, "At most 7")):
            out = self.classes(**over)
            self.assertEqual(out["classes"], [], over)
            self.assertTrue(any(text in b for b in out["not_eligible"]), (over, out))

    def test_bad_input_is_refused(self):
        for over in ({"plate_state": "CA"}, {"vin": "SHORT"}, {"body": "TANK"}, {"doors": "4"}, {"wheelchair_ramp": "no"}):
            with self.assertRaises(Problem):
                V.parse_car(car(**over), TODAY)


class Garage(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = SQLiteMarket(Path(self.tmp.name) / "m.db", mode="demo")
        self.n = 0

    def tearDown(self):
        self.tmp.cleanup()

    def call(self, who, method, path, body=None):
        return self.store.dispatch(method, path, DEMO_ACTORS[who], body)[1]

    def refused(self, who, method, path, body=None):
        with self.assertRaises(Problem) as ctx:
            self.store.dispatch(method, path, DEMO_ACTORS[who], body)
        return ctx.exception.status

    def key(self):
        self.n += 1
        return f"vehicle-test-{self.n:04d}"

    def docs(self, **over):
        d = {"registration_until": (date.today() + timedelta(days=300)).isoformat(),
             "insurance_until": (date.today() + timedelta(days=180)).isoformat(),
             "emissions_until": (date.today() + timedelta(days=280)).isoformat(), "photos": "VALID_TEST_PHOTOS"}
        d.update(over)
        return d

    def add(self, who="driver-a", **over):
        year = over.pop("model_year", date.today().year - 1)
        body = {"request_id": self.key(), **car(model_year=year, vin=V.sample_vin(year, 100 + self.n)), **self.docs()}
        body.update(over)
        return self.call(who, "POST", "/vehicles", body)

    def approve(self, v, classes=None, **over):
        seats = v["car"]["passenger_seats"]
        body = {"request_id": self.key(), "expected_version": v["version"], "decision": "APPROVE",
                "classes": classes or v["proposed"]["classes"][:1], "note": "Photos and documents checked",
                "bags_by_occupied_seats": {str(i): max(0, 4 - i // 3) for i in range(1, seats + 1)}}
        body.update(over)
        return self.call("staff-membership", "POST", f"/admin/vehicles/{v['id']}/decision", body)

    def profile(self, who="driver-a"):
        with self.store.transaction() as db:
            return self.store.load(db)[0]._profiles[who]

    def test_existing_driver_sees_their_reviewed_test_car(self):
        cars = self.call("driver-a", "GET", "/vehicles")
        self.assertEqual(len(cars), 1)
        self.assertTrue(cars[0]["active"] and cars[0]["status"] == "APPROVED")

    def test_add_review_switch_and_eligibility_follow_the_active_car(self):
        new = self.add()
        self.assertEqual(new["status"], "SUBMITTED")
        self.assertEqual(self.refused("driver-a", "POST", f"/vehicles/{new['id']}/activate",
                                      {"request_id": self.key(), "expected_version": new["version"]}), 409, "not approved yet")
        self.assertEqual(self.refused("staff-membership", "POST", f"/admin/vehicles/{new['id']}/decision",
                                      {"request_id": self.key(), "expected_version": new["version"], "decision": "APPROVE",
                                       "classes": ["PREMIUM"], "note": "Trying to upgrade", "bags_by_occupied_seats": {}}), 400,
                         "a reviewer can't approve a class the car doesn't fit")
        approved = self.approve(new, classes=["SEDAN", "COMFORT"])
        self.assertEqual(approved["status"], "APPROVED")
        self.assertFalse(approved["active"], "the driver keeps driving the current car until they switch")
        on = self.call("driver-a", "POST", f"/vehicles/{new['id']}/activate", {"request_id": self.key(), "expected_version": approved["version"]})
        self.assertTrue(on["active"])
        p = self.profile()
        self.assertEqual((p["vehicle"]["vehicle_id"], p["vehicle"]["approved_classes"]), (new["id"], ["SEDAN", "COMFORT"]))
        ride = {"pickup_at": (date.today() + timedelta(days=1)).isoformat() + "T12:00:00+00:00", "vehicle": "COMFORT", "seats": 1,
                "bags": 1, "airport": "IAH", "duration_min": 40}
        from datetime import datetime, timezone
        self.assertNotIn("VEHICLE_CLASS", evaluate(p, ride, datetime.now(timezone.utc)))
        self.assertIn("VEHICLE_CLASS", evaluate(p, {**ride, "vehicle": "PREMIUM"}, datetime.now(timezone.utc)))
        self.assertEqual(len([c for c in self.call("driver-a", "GET", "/vehicles") if c["active"]]), 1)

    def test_not_eligible_car_is_recorded_and_never_reaches_review(self):
        old = self.add(model_year=date.today().year - 20)
        self.assertEqual(old["status"], "NOT_ELIGIBLE")
        self.assertNotIn(old["id"], [v["id"] for v in self.call("staff-membership", "GET", "/admin/vehicles")])

    def test_documents_are_checked(self):
        for over in ({"registration_until": "2001-01-01"}, {"registration_until": (date.today() + timedelta(days=500)).isoformat()},
                     {"photos": "NONE"}, {"emissions_until": None}):
            self.assertEqual(self.refused("driver-a", "POST", "/vehicles", {"request_id": self.key(), **car(vin=V.sample_vin(2025, 900 + self.n), model_year=2025), **self.docs(**over)}), 400, over)
        self.assertEqual(self.add(county="Travis", emissions_until=None)["status"], "SUBMITTED",
                         "no emissions test outside the listed counties")

    def test_same_vin_twice_is_refused(self):
        body = {"request_id": self.key(), **car(), **self.docs()}
        self.call("driver-a", "POST", "/vehicles", body)
        self.assertEqual(self.refused("driver-b", "POST", "/vehicles", {**body, "request_id": self.key()}), 409)

    def test_only_roles_that_verify_drivers_can_decide_a_car(self):
        v = self.add()
        self.assertEqual(self.refused("staff-admin", "POST", f"/admin/vehicles/{v['id']}/decision",
                                      {"request_id": self.key(), "expected_version": v["version"], "decision": "NOT_ELIGIBLE",
                                       "note": "x"}), 403)
        self.assertEqual(self.refused("staff-support", "GET", "/admin/vehicles"), 403)

    def test_blurry_photos_cannot_be_approved(self):
        v = self.add(photos="BLURRY_TEST_PHOTOS")
        self.assertEqual(self.refused("staff-membership", "POST", f"/admin/vehicles/{v['id']}/decision",
                                      {"request_id": self.key(), "expected_version": v["version"], "decision": "APPROVE",
                                       "classes": ["SEDAN"], "note": "Looks fine", "bags_by_occupied_seats": {"1": 4, "2": 4, "3": 3, "4": 2}}), 409)

    def test_dirty_car_hold_pauses_the_car_until_a_reviewed_clean_check(self):
        with self.store.transaction() as db:
            m = self.store.load(db)[0]
            m._seed_profile_car("driver-a")
            v = next(x for x in m._vehicles.values() if x["driver"] == "driver-a")
            m._hold(v, "CLEANLINESS", "Rider reports", "AUTOMATIC")
            self.assertEqual((v["status"], v["paused_for"]), ("PAUSED", ["HOLD_CLEANLINESS"]))
            now = m.clock()
            ride = {"pickup_at": now.isoformat(), "airport": "IAH"}
            self.assertIn("INTERIOR_CLEAN", evaluate(m._profiles["driver-a"], ride, now))
            m.vehicle_update("driver-a", v["id"], {"request_id": "fix-0001", "expected_version": v["version"], "kind": "HOLD_FIX",
                                                   **self.docs(registration_until=v["documents"]["registration_until"])})
            out = m.vehicle_decide("staff-membership", v["id"], {"request_id": "fix-0002", "expected_version": v["version"],
                                                            "decision": "APPROVE", "note": "Clean car photos checked"})[1]
            self.assertEqual(out["status"], "APPROVED")
            self.assertNotIn("INTERIOR_CLEAN", evaluate(m._profiles["driver-a"], ride, now))

    def test_upkeep_pauses_a_car_when_registration_lapses_and_reminds_before(self):
        with self.store.transaction() as db:
            m = self.store.load(db)[0]
            m._seed_profile_car("driver-a")
            v = next(x for x in m._vehicles.values() if x["driver"] == "driver-a")
            soon = (m.clock().date() + timedelta(days=5)).isoformat()
            v["documents"]["registration_until"] = soon
            m._vehicle_upkeep_one(v)
            self.assertEqual(v["status"], "APPROVED")
            self.assertTrue(any(r.startswith("REGISTRATION:" + soon) for r in v["reminders"]))
            v["documents"]["registration_until"] = (m.clock().date() - timedelta(days=1)).isoformat()
            m._vehicle_upkeep_one(v)
            self.assertEqual((v["status"], v["paused_for"]), ("PAUSED", ["REGISTRATION"]))
            m._project(v)
            self.assertIn("REGISTRATION_UNTIL", evaluate(m._profiles["driver-a"], {"pickup_at": m.clock().isoformat(), "airport": "IAH"}, m.clock()))

    def test_rules_are_public_to_drivers(self):
        rules = self.call("driver-unverified", "GET", "/vehicle-rules")
        self.assertEqual(rules["max_age_years"], 12)
        self.assertEqual([t["tier"] for t in rules["tiers"]], ["STANDARD", "BUSINESS", "EXECUTIVE"])


if __name__ == "__main__":
    unittest.main()
