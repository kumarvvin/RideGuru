# SPDX-License-Identifier: AGPL-3.0-only
"""#236 protected return advisory on real PostgreSQL and Redis.

The outbound ride to the airport is a real ride: Redis presence and discovery, offer, booking, PIN
start and completion through the protected facade. Dispatch lets a driver go online only once they
hold no booking, so return requests reach a driver who has completed the outbound ride and is
waiting at the airport: the wait-or-leave moment this advice is for. The advice changes nothing.
"""
from datetime import datetime, timedelta, timezone
import json
import os
import secrets
import sys
import time
import unittest
from unittest.mock import patch

import test_pg_redis_dispatch as dispatch
from backend.postgres_protected_preview import PostgresProtectedPreview
from backend.postgres_staff_access import PostgresStaffAccess
from backend.postgres_support_compliance import PostgresSupportCompliance

uid = dispatch.uid
BASE = {"destination": "Galveston", "deadline_minutes": 600, "max_wait_minutes": 180, "cost_cents_per_mile": 30,
        "time_cents_per_hour": 0, "min_value_cents": 0, "hypothetical_fare_cents": 9000, "at_airport": True}


class ReturnAdvisoryTests(dispatch.CombinedDispatchTests):
    def setUp(self):
        super().setUp()
        self.preview = PostgresProtectedPreview(self.connect, self.schema, self.geo, pickup_key=secrets.token_bytes(32))
        self.rider_t, self.other_t = self.tokens[self.rider], self.tokens[self.other]
        self.driver_t, self.driver2_t = self.tokens[self.driver], self.tokens[self.driver2]

    def run_(self, action, body, token):
        return self.preview.execute(action, body, token=token)

    def cmd(self, action, ride, version, token, **fields):
        return self.run_(action, {"ride_id": ride, "version": version, "key": uid(), **fields}, token)

    def ride(self, token, start, pickup, dropoff, seats=2):
        ride = self.run_("request", {"key": uid(), "start": start.isoformat(),
                                     "end": (start + timedelta(hours=1)).isoformat(), "seats": seats}, token)["ride_id"]
        self.run_("set_pickup", {"ride_id": ride, "version": 1, "pickup": pickup, "mode": "NEARBY"}, token)
        if dropoff:
            self.cmd("set_dropoff", ride, 1, token, dropoff=dropoff)
        return ride

    def lease(self, point="IAH", seconds=60):
        """driver_one goes online at a catalog point through real Redis presence."""
        lease = self.dispatch.enable(self.driver_t, consent_seconds=120, online_seconds=seconds)
        lat, lon = dispatch.POINTS[point]
        obs = dispatch.geo_tests.observation(self.driver, self.schema, lat=lat, lon=lon, offset=-.1)
        self.assertEqual(self.dispatch.publish(self.driver_t, obs, epoch=lease["epoch"]), "UPDATED")

    def invite(self, ride, token):
        # Real discovery: the only driver online near the pickup is invited.
        self.assertEqual(self.run_("discover", {"ride_id": ride, "version": 1, "limit": 1}, token)["created"], 1)

    def book(self, ride, token, fare=6000, assign=True, offer=None):
        offer = offer or self.cmd("offer", ride, 1, self.driver_t, fare_cents=fare)["offer_id"]
        self.cmd("reserve", ride, 1, token, offer_id=offer)
        if assign:
            self.cmd("assign", ride, 2, self.driver_t, vehicle_id=self.vehicle)

    def outbound(self, pickup="Katy", dropoff="IAH", complete=True, assign=True):
        """driver_one's own ride to the airport, through the whole real journey."""
        start = datetime.now(timezone.utc) + timedelta(seconds=3)
        ride = self.ride(self.rider_t, start, pickup, dropoff)
        self.lease(pickup)
        self.invite(ride, self.rider_t)
        self.book(ride, self.rider_t, assign=assign)
        if complete:
            self.cmd("arrive", ride, 3, self.driver_t)
            pin = self.cmd("issue_pickup_pin", ride, 4, self.rider_t)["pin"]
            time.sleep(max(0, (start - datetime.now(timezone.utc)).total_seconds()) + .05)
            self.cmd("start_ride", ride, 4, self.driver_t, pin=pin)
            self.cmd("complete_ride", ride, 5, self.driver_t)
        return ride

    def candidate(self, dropoff, *, after=timedelta(minutes=90), seats=2, invite=True):
        ride = self.ride(self.other_t, datetime.now(timezone.utc) + after, "IAH", dropoff, seats)
        if invite:
            self.invite(ride, self.other_t)
        return ride

    def advise(self, anchor, token=None, **changes):
        return self.run_("return_advisory", {"anchor_ride_id": anchor, **BASE, **changes}, token or self.driver_t)

    def state(self):
        """Every row in the schema, and every Redis call: the advice must change neither."""
        with self.db.transaction() as c:
            c.execute("""SELECT table_name FROM information_schema.tables WHERE table_schema=%s
                         AND table_type='BASE TABLE' ORDER BY 1""", (self.schema,))
            digest = {}
            for (t,) in c.fetchall():
                c.execute(f"""SELECT md5(coalesce(string_agg(x::text, '|' ORDER BY x::text), '')) FROM "{t}" x""")
                digest[t] = c.fetchone()[0]
        return digest, self.cache.calls

    @staticmethod
    def by_ride(advice):
        return {o.get("ride_id"): o for o in advice["options"]}

    def test_full_and_partial_returns_filtering_pricing_and_no_writes(self):
        anchor = self.outbound()
        self.lease("IAH", seconds=2)                 # this invitation expires before the advice is read
        expired = self.candidate("League City")
        expired_at = time.monotonic()
        self.lease("IAH")
        full = self.candidate("Galveston")
        partial = self.candidate("Clear Lake", after=timedelta(minutes=110))
        off_corridor = self.candidate("Katy")
        declined = self.candidate("Texas City")
        uninvited = self.candidate("Galveston", invite=False)
        self.cmd("decline_invitation", declined, 1, self.driver_t)
        time.sleep(max(0, 2.3 - (time.monotonic() - expired_at)))
        self.assertEqual(self.advise(anchor, at_airport=False)["reason"], "AIRPORT_PRESENCE_REQUIRED")
        before = self.state()
        advice = self.advise(anchor)
        self.assertEqual(self.state(), before)                    # no PostgreSQL row or Redis call at all
        options = self.by_ride(advice)
        self.assertEqual(advice["decision"], "CONSIDER_RETURN_OFFER")
        self.assertEqual(set(options), {None, full, partial})
        self.assertEqual(options[None]["kind"], "LEAVE_EMPTY")
        self.assertEqual((options[full]["kind"], options[full]["certainty"], options[full]["dropoff_zone"]),
                         ("FULL_RETURN", "HYPOTHETICAL_FARE", "Galveston"))
        self.assertEqual((options[partial]["kind"], options[partial]["dropoff_zone"]), ("PARTIAL_RETURN", "Clear Lake"))
        self.assertEqual(options[full]["ride_version"], 1)
        self.assertEqual(options[full]["empty_miles10"], 0)
        self.assertGreater(options[partial]["empty_miles10"], 0)
        self.assertEqual(advice["recommended"]["ride_id"], full)   # highest incremental value
        self.assertFalse(advice["bookable"])
        self.assertIn("No return discount", advice["pricing"]["basis"])
        self.assertEqual(advice["skipped"], {})                     # off-corridor Katy is dropped by the planner
        self.assertLessEqual(datetime.fromisoformat(advice["next_review_at"]),
                             datetime.fromisoformat(options[full]["expires_at"]))
        # Unassigned requests are shown by the coarse pickup hour, as invitations are.
        self.assertEqual(datetime.fromisoformat(options[full]["pickup_window_start"]).minute, 0)
        text = json.dumps(advice)
        for hidden in (self.rider, self.other, self.driver2, uninvited, declined, expired, off_corridor):
            self.assertNotIn(str(hidden), text)
        # The driver's own pending bid is the fare used, not the hypothetical one.
        self.cmd("offer", partial, 1, self.driver_t, fare_cents=8000)
        own = self.by_ride(self.advise(anchor))[partial]
        self.assertEqual((own["certainty"], own["projected_driver_fare_cents"]), ("OWN_OFFER_PENDING", 8000))
        # Without a fare to compare (no bid and no hypothetical), nothing is priced or suggested.
        none = self.advise(anchor, hypothetical_fare_cents=0)
        self.assertEqual(set(self.by_ride(none)), {None, partial})
        self.assertEqual(none["skipped"]["no_fare"], 2)            # Galveston and off-corridor Katy
        # A deadline the return can't meet: no departure advice.
        short = self.advise(anchor, deadline_minutes=30)
        self.assertEqual(short["decision"], "DEADLINE_UNREACHABLE")
        self.assertIsNone(short["recommended"])
        # Another driver, or a rider, can't read it.
        self.err("NOT_FOUND", lambda: self.advise(anchor, token=self.driver2_t))
        self.err("FORBIDDEN", lambda: self.advise(anchor, token=self.rider_t))

    def test_business_rules_limit_elective_rides(self):
        anchor = self.outbound()
        self.err("INVALID_FIELDS", lambda: self.advise(anchor, destination="Nowhere"))
        self.err("INVALID_CHOICE", lambda: self.advise(anchor, at_airport="yes"))
        self.lease("IAH")
        self.candidate("Galveston", after=timedelta(minutes=150))
        self.candidate("Clear Lake")
        # The daily limit excludes elective rides; the completed outbound ride counts toward it.
        with self.db.transaction() as c:
            c.execute("""INSERT INTO driver_business (driver_id, name, booking_days, notice_minutes, buffer_minutes,
                         max_rides_per_day, marketplace, workdays, day_start, day_end)
                         VALUES (%s,'Test Rides',7,30,10,1,'FILL_GAPS',ARRAY[0,1,2,3,4,5,6]::smallint[],'00:00','23:59')""",
                      (self.driver,))
        limited = self.advise(anchor)
        self.assertEqual(limited["business"], {"buffer_minutes": 10, "max_rides_per_day": 1, "remaining_today": 0,
                                               "workday": True})
        self.assertEqual(limited["skipped"], {"daily_limit": 2})
        self.assertEqual(limited["decision"], "LEAVE_IF_NO_MATCH")
        with self.db.transaction() as c:
            c.execute("UPDATE driver_business SET max_rides_per_day=20 WHERE driver_id=%s", (self.driver,))
        self.assertEqual(self.advise(anchor)["decision"], "CONSIDER_RETURN_OFFER")

    def test_booked_commitments_and_compliance_come_first(self):
        self.err("NOT_FOUND", lambda: self.advise(uid()))
        anchor = self.outbound()
        self.lease("IAH")
        self.candidate("Galveston", after=timedelta(minutes=150))
        booked = self.candidate("Clear Lake")
        # A booked ride home from the airport is the commitment: keep it, suggest nothing else.
        self.book(booked, self.other_t, fare=7000)
        keep = self.advise(anchor)
        self.assertEqual(keep["decision"], "KEEP_CONFIRMED")
        self.assertEqual(keep["recommended"]["booked_ride_id"], booked)
        # A compliance hold on the anchor vehicle: no advice at all.
        staff = PostgresStaffAccess(self.connect, self.schema)
        staff.provision_test_member("lead_one", "synthetic-lead-passphrase", "LEAD")
        lead = staff.login("lead_one", "synthetic-lead-passphrase")["token"]
        PostgresSupportCompliance(self.connect, self.schema).place_hold(lead, uid(), self.driver, "VEHICLE_INSPECTION",
                                                                         vehicle=self.vehicle)
        self.assertEqual(self.advise(anchor)["decision"], "COMPLIANCE_REVIEW")

    def test_unmodelled_booking_is_never_dropped(self):
        # A booked ride the planner can't model (no drop-off) stays in the itinerary: review, no advice.
        anchor = self.outbound()
        self.lease("IAH")
        self.candidate("Galveston", after=timedelta(minutes=150))
        legacy = self.candidate(None, after=timedelta(hours=6))
        self.book(legacy, self.other_t, fare=5000, assign=False)
        review = self.advise(anchor)
        self.assertEqual((review["decision"], review["reason"], review["options"]),
                         ("COMMITMENT_REVIEW", "ITINERARY_UNSUPPORTED", []))

    def test_anchor_must_be_own_vehicle_confirmed_airport_ride(self):
        unassigned = self.outbound(complete=False, assign=False)
        self.assertEqual(self.advise(unassigned)["reason"], "VEHICLE_NOT_CONFIRMED")
        self.cmd("assign", unassigned, 2, self.driver_t, vehicle_id=self.vehicle)
        heading = self.advise(unassigned, at_airport=False)         # still driving there: no presence asked
        self.assertEqual(heading["decision"], "LEAVE_IF_NO_MATCH")  # no requests reach a booked driver
        self.assertEqual([o["kind"] for o in heading["options"]], ["LEAVE_EMPTY"])
        self.cmd("release_assignment", unassigned, 3, self.driver_t)
        self.err("NOT_FOUND", lambda: self.advise(unassigned))      # released: no longer the driver's ride
        city = self.outbound(pickup="Katy", dropoff="Downtown")
        self.assertEqual(self.advise(city)["reason"], "ANCHOR_NOT_TO_AIRPORT")

    def test_optional_solver_and_deterministic_fallback(self):
        anchor = self.outbound()
        self.lease("IAH")
        self.candidate("Galveston")
        try:
            import ortools  # noqa: F401
            expected = "BASELINE_MATCH"
        except ImportError:
            expected = "DEPENDENCY_UNAVAILABLE"
        with patch.dict(os.environ, {"RIDEGURU_ORTOOLS_ADVISORY": "1"}):
            solved = self.advise(anchor)
            self.assertEqual(solved["solver"]["status"], expected)
            if expected == "BASELINE_MATCH":
                # No saved business rules: multi-ride sequencing has no trusted policy and says so.
                self.assertEqual(solved["solver"]["multi_schedule"], "TRUSTED_POLICY_REQUIRED")
            with patch.dict(sys.modules, {"ortools.sat.python": None, "ortools.sat.python.cp_model": None}):
                fallback = self.advise(anchor)
            self.assertEqual(fallback["solver"]["status"], "DEPENDENCY_UNAVAILABLE")
            pick = lambda a: (a["recommended"]["kind"], a["recommended"].get("ride_id"))
            self.assertEqual(pick(fallback), pick(solved))                      # deterministic advice unchanged
        plain = self.advise(anchor)
        self.assertIsNone(plain["solver"])
        self.assertEqual(pick(plain), pick(solved))


def load_tests(loader, tests, pattern):
    return unittest.TestSuite(ReturnAdvisoryTests(n) for n in sorted(vars(ReturnAdvisoryTests)) if n.startswith("test_"))


if __name__ == "__main__":
    unittest.main()
