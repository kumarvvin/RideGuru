# SPDX-License-Identifier: AGPL-3.0-only
"""Regression tests for accepted demo-mode issues #38, #40, #41, #42, #43 and #44."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
import tempfile
import unittest

from backend.app import Problem
from backend.community_market import CommunityMarket, DEMO_ACTORS, ACTION_KEYS_PER_PERSON, SEARCH_ROUNDS
from backend.community_store import SQLiteMarket


class DemoBase(unittest.TestCase):
    durable = False

    def setUp(self):
        self.now = datetime(2026, 12, 17, 12, tzinfo=timezone.utc)
        self.n = 0
        if self.durable:
            tmp = tempfile.TemporaryDirectory()
            self.addCleanup(tmp.cleanup)
            self.path = Path(tmp.name) / "demo.sqlite3"
            self.market = self.reopen()
        else:
            self.market = CommunityMarket(lambda: self.now)

    def reopen(self):
        return SQLiteMarket(self.path, lambda: self.now)

    def key(self):
        self.n += 1
        return f"fixes-{self.n:06d}"

    def call(self, who, method, path, body=None):
        code, value = self.market.dispatch(method, path, DEMO_ACTORS[who], body if body is not None else {})
        return value

    def get(self, who, path):
        return self.call(who, "GET", path)

    def post(self, who, path, body):
        return self.call(who, "POST", path, body)

    def bad(self, status, fn):
        with self.assertRaises(Problem) as err:
            fn()
        self.assertEqual(err.exception.status, status)
        return err.exception

    def book(self, who="rider-a", hours=1):
        return self.post(who, "/requests", dict(request_id=self.key(), airport="IAH", zone="Katy", direction="TO_AIRPORT",
                                                 pickup_at=(self.now + timedelta(hours=hours)).isoformat(),
                                                 vehicle="SEDAN", seats=1, bags=1))

    def ride(self, r, who="rider-a"):
        return next(x for x in self.get(who, "/requests") if x["id"] == r["id"])

    def act(self, r, who, action, **extra):
        rider = "rider-a"
        version = self.ride(r, rider)["version"]
        return self.post(who, f"/requests/{r['id']}/{action}", {"request_id": self.key(), "expected_version": version, **extra})

    def offer(self, driver="driver-a", cents=5500):
        i = self.get(driver, "/invitations")[0]
        return i, self.post(driver, f"/invitations/{i['invitation_id']}/bid", {"request_id": self.key(), "driver_fare_cents": cents})

    def assign(self, hours=1):
        r = self.book(hours=hours)
        _, o = self.offer()
        self.post("rider-a", f"/requests/{r['id']}/accept", {"offer_id": o["offer_id"]})
        return r

    def start(self, r):
        self.now = max(self.now, datetime.fromisoformat(r["pickup_at"]))
        self.act(r, "driver-a", "driver-stage", stage="EN_ROUTE")
        self.act(r, "driver-a", "driver-stage", stage="ARRIVED")
        with patch("backend.community_journey.secrets.randbelow", return_value=42718):
            pin = self.act(r, "rider-a", "issue-pin", identity_matched=True)["pin"]
        self.act(r, "driver-a", "start", pin=pin)


class OwnOfferVisible(DemoBase):  # 40
    def test_driver_sees_own_offer_after_reload_but_not_others(self):
        self.book()
        i, o = self.offer("driver-a", 5500)
        mine = self.get("driver-a", "/invitations")[0]["my_offer"]
        self.assertEqual((mine["offer_id"], mine["status"], mine["driver_fare_cents"]), (o["offer_id"], "OFFERED", 5500))
        other = self.get("driver-b", "/invitations")[0]
        self.assertNotIn("my_offer", other)
        self.assertNotIn(o["offer_id"], str(other))

    def test_rejected_offer_is_shown_and_driver_can_offer_again(self):
        self.book()
        i, o = self.offer("driver-a", 300)  # below the review threshold
        self.assertEqual(o["status"], "REVIEW_REQUIRED")
        review = self.get("reviewer", "/reviews")[0]
        self.post("reviewer", f"/reviews/{review['offer_id']}/decision",
                  {"decision": "REJECT", "reason": "Synthetic fare below the modeled cost"})
        self.assertEqual(self.get("driver-a", "/invitations")[0]["my_offer"]["status"], "REJECTED")
        again = self.post("driver-a", f"/invitations/{i['invitation_id']}/bid", {"request_id": self.key(), "driver_fare_cents": 5500})
        self.assertEqual(self.get("driver-a", "/invitations")[0]["my_offer"]["offer_id"], again["offer_id"])


class DemoDriversStayEligible(DemoBase):  # 41
    durable = True

    def test_booking_two_days_out_can_still_start(self):
        r = self.assign(hours=50)
        self.now += timedelta(hours=49)
        self.market = self.reopen()
        self.assertEqual(self.ride(r)["schedule_status"], "FEASIBLE")
        self.start(r)
        self.assertEqual(self.ride(r)["status"], "IN_PROGRESS")

    def test_pilot_drivers_are_not_renewed(self):
        from backend.pilot_market import PilotMarket
        self.assertEqual(PilotMarket.DEMO_FIXTURE_DRIVERS, ())


class OnePersonCannotBlockOthers(DemoBase):  # 42
    def test_completion_survives_another_drivers_heavy_use(self):
        r = self.assign()
        self.start(r)
        version = self.get("driver-b", "/availability")["version"]
        for n in range(ACTION_KEYS_PER_PERSON):
            body = {"request_id": self.key(), "expected_version": version, "available": n % 2 == 0,
                    "until": (self.now + timedelta(hours=2)).isoformat() if n % 2 == 0 else None}
            version = self.post("driver-b", "/availability", body)["version"]
        err = self.bad(409, lambda: self.post("driver-b", "/availability", {
            "request_id": self.key(), "expected_version": version, "available": True,
            "until": (self.now + timedelta(hours=2)).isoformat()}))
        self.assertIn("this account", err.message)
        self.now += timedelta(minutes=50)
        self.act(r, "driver-a", "complete")
        self.assertEqual(self.ride(r)["status"], "COMPLETED")
        self.assertTrue(self.post("driver-a", "/availability", {
            "request_id": self.key(), "expected_version": self.get("driver-a", "/availability")["version"],
            "available": False, "until": None}) is not None)

    def test_replay_still_works_at_the_limit(self):
        self.get("driver-b", "/availability")
        body = {"request_id": "replay-000001", "expected_version": self.get("driver-b", "/availability")["version"],
                "available": False, "until": None}
        first = self.post("driver-b", "/availability", body)
        for n in range(ACTION_KEYS_PER_PERSON):
            self.market._action_keys[("driver-b", "filler", str(n), "x")] = ({}, {})
        self.assertEqual(self.post("driver-b", "/availability", body), first)


class SearchReopens(DemoBase):  # 43
    def offline(self):
        for d in ("driver-a", "driver-b"):
            self.post(d, "/availability", {"request_id": self.key(), "expected_version": self.get(d, "/availability")["version"],
                                           "available": False, "until": None})

    def online(self):
        for d in ("driver-a", "driver-b"):
            self.post(d, "/availability", {"request_id": self.key(), "expected_version": self.get(d, "/availability")["version"],
                                           "available": True, "until": (self.now + timedelta(days=3)).isoformat()})

    def exhaust(self, r):
        for _ in range(SEARCH_ROUNDS):
            self.now += timedelta(minutes=11)
            self.post("reviewer", "/dispatch-cycle", {})
        return self.ride(r)

    def test_long_lead_ride_is_offered_again_automatically(self):
        self.offline()
        r = self.book(hours=48)
        ride = self.exhaust(r)
        self.assertEqual(ride["dispatch_status"], "AWAITING_RETRY")
        self.assertTrue(ride["search_again_available"])
        self.online()
        self.now = datetime.fromisoformat(ride["next_search_at"])
        self.assertEqual(self.post("reviewer", "/dispatch-cycle", {})["retried"], 1)
        self.assertEqual(self.ride(r)["dispatch_status"], "SEARCHING")
        self.assertEqual(len(self.get("driver-a", "/invitations")), 1)
        self.assertEqual(self.post("reviewer", "/dispatch-cycle", {})["retried"], 0)  # no duplicate invitations
        self.assertEqual(len(self.get("driver-a", "/invitations")), 1)

    def test_rider_can_ask_again_once_per_window(self):
        self.offline()
        r = self.book(hours=48)
        self.exhaust(r)
        self.online()
        self.act(r, "rider-a", "search-again")
        self.assertEqual(self.ride(r)["dispatch_status"], "SEARCHING")
        self.assertEqual(self.ride(r)["dispatch_rounds"], 1)
        self.bad(409, lambda: self.act(r, "rider-a", "search-again"))
        self.bad(404, lambda: self.act(r, "rider-b", "search-again"))

    def test_close_to_pickup_hands_over_to_support(self):
        self.offline()
        r = self.book(hours=1)
        ride = self.exhaust(r)
        self.assertEqual(ride["dispatch_status"], "SUPPORT_REQUIRED")
        self.assertNotIn("search_again_available", ride)
        self.bad(409, lambda: self.act(r, "rider-a", "search-again"))


class CancellationUsesConfirmedPickup(DemoBase):  # 44
    def test_moving_pickup_later_does_not_dodge_review(self):
        r = self.assign(hours=1)
        self.now += timedelta(minutes=30)
        self.act(r, "rider-a", "pickup", observed_at=self.now.isoformat(),
                 ready_at=(self.now + timedelta(hours=48)).isoformat())
        self.assertTrue(self.ride(r)["pickup_change_pending"])
        self.assertEqual(self.act(r, "rider-a", "cancel")["cancellation_fee_status"], "POLICY_REVIEW_REQUIRED")

    def test_acknowledged_later_pickup_counts(self):
        r = self.assign(hours=1)
        self.now += timedelta(minutes=30)
        self.act(r, "rider-a", "pickup", observed_at=self.now.isoformat(),
                 ready_at=(self.now + timedelta(hours=3)).isoformat())
        self.act(r, "driver-a", "ack-pickup")
        self.assertEqual(self.act(r, "rider-a", "cancel")["cancellation_fee_status"], "NOT_APPLICABLE")


class OutOfRangeDates(DemoBase):  # 38
    def test_extreme_dates_are_validation_errors(self):
        for stamp in ("0001-01-01T00:00:00+14:00", "9999-12-31T23:59:59-14:00"):
            self.bad(400, lambda: self.post("rider-a", "/itineraries", dict(
                request_id=self.key(), origin_id="v1-katy-0", destination_id="v1-iah-0", pickup_at=stamp,
                return_at=None, vehicle="SEDAN", seats=1, bags=1)))
            self.bad(400, lambda: self.post("rider-a", "/requests", dict(
                request_id=self.key(), airport="IAH", zone="Katy", direction="TO_AIRPORT", pickup_at=stamp,
                vehicle="SEDAN", seats=1, bags=1)))

    def test_local_servers_turn_overflow_into_400(self):
        for name in ("community_local.py", "pilot_local.py"):
            text = (Path(__file__).resolve().parents[1] / name).read_text()
            self.assertIn("except (ValueError,TypeError,OverflowError)", text, name)


if __name__ == "__main__":
    unittest.main()
