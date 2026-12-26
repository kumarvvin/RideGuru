# SPDX-License-Identifier: AGPL-3.0-only
"""#249 assigned-driver live location on real PostgreSQL 16 and Redis 7.

Every ride goes through the real journey (exact places, Redis presence, discovery, offer, booking,
assignment, PIN start, completion). Fixes are synthetic test coordinates on the fixture grid, sent the
way a driver's browser sends them; nothing is inserted behind the facade.
"""
from datetime import datetime, timedelta, timezone
import time
import unittest
from unittest.mock import patch

import test_pg_redis_passenger_map as pm
from backend import postgres_trip_tracking as tt
from backend.postgres_staff_access import PostgresStaffAccess
from backend.postgres_reservations import ReservationError

uid, NORTH, WEST = pm.uid, pm.NORTH, pm.WEST


def now_iso(offset=0.0):
    return (datetime.now(timezone.utc) + timedelta(seconds=offset)).isoformat()


class TripTrackingTests(pm.PassengerMapTests):
    def assigned(self, start_in=3):
        """rider_one's ride with exact places, booked and assigned to driver_one."""
        start = datetime.now(timezone.utc) + timedelta(seconds=start_in)
        ride = self.trip(self.rider_t, start)
        ctx = {"ride_id": ride, "version": 1}
        self.run_("set_places", {**ctx, "pickup": NORTH, "dropoff": WEST}, self.rider_t)
        self.lease("IAH")
        self.assertEqual(self.run_("discover", {**ctx, "limit": 1}, self.rider_t)["created"], 1)
        offer = self.run_("offer", {**ctx, "key": uid(), "fare_cents": 7600}, self.driver_t)["offer_id"]
        self.run_("reserve", {**ctx, "key": uid(), "offer_id": offer}, self.rider_t)
        self.run_("assign", {"ride_id": ride, "version": 2, "key": uid(), "vehicle_id": self.vehicle}, self.driver_t)
        return ride, start

    def share(self, ride, on=True, token=None):
        return self.run_("share_location", {"ride_id": ride, "share": on}, token or self.driver_t)

    def fix(self, ride, lat, lon, acc=12.4, at=None, token=None):
        return self.run_("post_location", {"ride_id": ride, "point": {"lat": lat, "lon": lon}, "accuracy_m": acc,
                                           "observed_at": at or now_iso()}, token or self.driver_t)

    def seen(self, ride, token=None):
        return self.run_("driver_location", {"ride_id": ride}, token or self.rider_t)

    def keys(self, ride):
        return self.preview._tracking._keys(ride)

    def redis_has(self, ride):
        return sum(self.client.exists(k) for k in self.keys(ride))

    def start_trip(self, ride, start):
        self.run_("arrive", {"ride_id": ride, "version": 3, "key": uid()}, self.driver_t)
        pin = self.run_("issue_pickup_pin", {"ride_id": ride, "version": 4, "key": uid()}, self.rider_t)["pin"]
        time.sleep(max(0, (start - datetime.now(timezone.utc)).total_seconds()) + .05)
        self.run_("start_ride", {"ride_id": ride, "version": 4, "key": uid(), "pin": pin}, self.driver_t)

    def staff_token(self):
        staff = PostgresStaffAccess(self.connect, self.schema)
        staff.provision_test_member("lead_track", "synthetic-lead-passphrase", "LEAD")
        return staff.login("lead_track", "synthetic-lead-passphrase")["token"]

    # --- tests -------------------------------------------------------------------------------------
    def test_trip_bound_authorization(self):
        start = datetime.now(timezone.utc) + timedelta(minutes=20)
        ride = self.trip(self.rider_t, start)
        # Before assignment: passenger sees "starts once assigned"; the driver can't share.
        self.assertEqual(self.seen(ride)["state"], "NOT_ASSIGNED")
        self.err("NOT_FOUND", lambda: self.share(ride))
        ride, _ = self.assigned()
        # Only this ride's driver writes; only this ride's passenger reads the position.
        self.err("NOT_FOUND", lambda: self.share(ride, token=self.tokens[self.driver2]))
        self.err("FORBIDDEN", lambda: self.share(ride, token=self.rider_t))
        self.share(ride)
        self.fix(ride, NORTH["lat"] + .01, NORTH["lon"])
        self.err("NOT_FOUND", lambda: self.fix(ride, NORTH["lat"], NORTH["lon"], token=self.tokens[self.driver2]))
        self.err("NOT_FOUND", lambda: self.seen(ride, self.other_t))
        self.err("NOT_FOUND", lambda: self.seen(ride, self.tokens[self.driver2]))
        self.preview.staff_enabled = True
        self.err("FORBIDDEN", lambda: self.seen(ride, self.staff_token()))      # no staff location view
        mine = self.seen(ride, self.driver_t)
        self.assertEqual(mine["state"], "LIVE")
        self.assertNotIn("point", mine)                                        # the driver isn't sent their own trail
        self.assertEqual(self.seen(ride)["state"], "LIVE")
        # Revoked session: refused.
        self.run_("logout", {}, self.rider_t)
        with self.assertRaises(ReservationError):
            self.seen(ride)

    def test_consent_fix_bounds_and_labels(self):
        ride, start = self.assigned()
        self.assertEqual(self.seen(ride)["state"], "NOT_SHARED")
        self.err("NOT_SHARING", lambda: self.fix(ride, NORTH["lat"], NORTH["lon"]))
        self.assertEqual(self.share(ride)["sharing"], True)
        self.assertEqual(self.seen(ride)["state"], "WAITING")
        # Fix bounds.
        self.err("FIX_TOO_OLD", lambda: self.fix(ride, NORTH["lat"], NORTH["lon"], at=now_iso(-16)))
        self.err("FIX_IN_FUTURE", lambda: self.fix(ride, NORTH["lat"], NORTH["lon"], at=now_iso(5)))
        self.err("FIX_TOO_INACCURATE", lambda: self.fix(ride, NORTH["lat"], NORTH["lon"], acc=250))
        self.err("OUTSIDE_SERVICE_AREA", lambda: self.fix(ride, 32.7, -96.8))
        self.err("INVALID_NUMBER", lambda: self.fix(ride, NORTH["lat"], NORTH["lon"], acc=float("nan")))
        # About 1.4 mi north of the pickup, then too soon again.
        self.fix(ride, NORTH["lat"] + .02, NORTH["lon"])
        self.err("TOO_FREQUENT", lambda: self.fix(ride, NORTH["lat"], NORTH["lon"]))
        far = self.seen(ride)
        self.assertEqual((far["state"], far["target"], far["accuracy_m"]), ("LIVE", "PICKUP", 13))
        self.assertEqual(far["label"], "Your driver is about 1.4 mi away (straight line).")
        self.assertEqual(far["point"], {"lat": round(NORTH["lat"] + .02, 6), "lon": NORTH["lon"]})
        with patch.object(tt, "MIN_INTERVAL_MS", 0):
            self.fix(ride, NORTH["lat"] + .002, NORTH["lon"])
            self.assertEqual(self.seen(ride)["label"], "Your driver is nearby.")
            self.fix(ride, NORTH["lat"] + .0003, NORTH["lon"])
            self.assertEqual(self.seen(ride)["label"], "Your driver is at your pickup.")
        # Stale after 30 s; the fix itself expires after 60 s (Redis TTL).
        later = tt._now_ms() + 31_000
        with patch.object(tt, "_now_ms", return_value=later):
            stale = self.seen(ride)
        self.assertEqual((stale["state"], stale["label"]), ("STALE", "Location last updated 31 s ago."))
        self.assertLessEqual(self.client.pttl(self.keys(ride)[1]), tt.FIX_TTL_MS)
        # Arrival is the driver's confirmation, not inferred; then the trip moves to the drop-off.
        with patch.object(tt, "MIN_INTERVAL_MS", 0):
            self.start_trip(ride, start)
            self.fix(ride, WEST["lat"] + .01, WEST["lon"])
        moving = self.seen(ride)
        self.assertEqual((moving["target"], moving["label"]), ("DROPOFF", "0.7 mi to your drop-off (straight line)."))
        # Turning sharing off deletes the fix at once.
        self.share(ride, False)
        self.assertEqual(self.redis_has(ride), 0)
        self.assertEqual(self.seen(ride)["state"], "NOT_SHARED")

    def test_trip_end_stops_tracking_and_nothing_reaches_postgres(self):
        ride, start = self.assigned()
        self.share(ride)
        self.fix(ride, NORTH["lat"] + .01, NORTH["lon"])
        with patch.object(tt, "MIN_INTERVAL_MS", 0):
            self.start_trip(ride, start)
            self.fix(ride, WEST["lat"] + .01, WEST["lon"])
        self.run_("complete_ride", {"ride_id": ride, "version": 5, "key": uid()}, self.driver_t)
        self.assertEqual(self.redis_has(ride), 0)                                   # deleted at the end
        ended = self.seen(ride)
        self.assertEqual((ended["state"], ended.get("point")), ("ENDED", None))
        # The completed ride is no longer the driver's held trip: they learn nothing and can write nothing.
        self.err("NOT_FOUND", lambda: self.share(ride))
        self.err("NOT_FOUND", lambda: self.fix(ride, WEST["lat"], WEST["lon"]))
        # A missed delete still shows nothing: the read rechecks the ride and clears what it finds.
        self.client.hset(self.keys(ride)[1], mapping={"lat": 1, "lon": 1, "acc": 1, "obs": 1, "recv": 1})
        self.assertEqual(self.seen(ride)["state"], "ENDED")
        self.assertEqual(self.redis_has(ride), 0)
        # No fix reached PostgreSQL: neither coordinate appears anywhere in any table of the schema.
        with self.db.transaction() as c:
            c.execute("SELECT table_name FROM information_schema.tables WHERE table_schema=%s", (self.schema,))
            dump = ""
            for (t,) in c.fetchall():
                c.execute(f"""SELECT coalesce(string_agg(x::text, '|'), '') FROM "{t}" x""")
                dump += c.fetchone()[0]
        for value in (NORTH["lat"] + .01, WEST["lat"] + .01):
            self.assertNotIn(f"{value:.6f}".rstrip("0"), dump)
        self.assertNotIn("observed_at", dump)

    def test_cancel_and_release_clear_consent_and_fix(self):
        ride, _ = self.assigned(start_in=1200)
        self.share(ride)
        self.fix(ride, NORTH["lat"] + .01, NORTH["lon"])
        self.run_("release_assignment", {"ride_id": ride, "version": 3, "key": uid()}, self.driver_t)
        self.assertEqual(self.redis_has(ride), 0)
        self.assertEqual(self.seen(ride)["state"], "NOT_ASSIGNED")
        self.err("NOT_FOUND", lambda: self.share(ride))                               # no longer this driver's trip
        other, _ = self.assigned(start_in=1200)
        self.share(other)
        self.fix(other, NORTH["lat"] + .01, NORTH["lon"])
        self.run_("cancel_assignment", {"ride_id": other, "version": 3, "key": uid()}, self.rider_t)   # passenger cancels
        self.assertEqual(self.redis_has(other), 0)
        self.assertEqual(self.seen(other)["state"], "ENDED")

    def test_trip_end_racing_share_or_post_leaves_nothing(self):
        tracking = self.preview._tracking
        real = tracking._redis.eval

        def race(script, transition):
            fired = []

            def eval_(lua, *args):
                if lua == script and not fired:            # the trip ends between the check and the write
                    fired.append(1)
                    transition()
                return real(lua, *args)
            return patch.object(tracking._redis, "eval", eval_)

        # Share races a release handled here: consent written after the release's delete is removed.
        ride, _ = self.assigned(start_in=1200)
        with race(tt._SHARE, lambda: self.run_("release_assignment",
                                               {"ride_id": ride, "version": 3, "key": uid()}, self.driver_t)):
            self.err("NOT_FOUND", lambda: self.share(ride))
        self.assertEqual(self.redis_has(ride), 0)
        # Post races a cancel handled by another process (which never saw sharing turned on, so it skips
        # Redis): the fix written after the cancel is deleted at once, never served.
        other, _ = self.assigned(start_in=1200)
        self.share(other)
        tracking._shared.clear()

        def cancel():
            self.run_("cancel_assignment", {"ride_id": other, "version": 3, "key": uid()}, self.rider_t)
            self.assertEqual(self.redis_has(other), 1)     # the other process left the consent behind
        with race(tt._POST, cancel):
            self.err("NOT_FOUND", lambda: self.fix(other, NORTH["lat"] + .01, NORTH["lon"]))
        self.assertEqual(self.redis_has(other), 0)
        self.assertEqual(self.seen(other)["state"], "ENDED")
        self.assertFalse(self.geo.client.overlap)

    def test_redis_down_is_unavailable_never_a_position(self):
        ride, _ = self.assigned()
        self.share(ride)
        self.fix(ride, NORTH["lat"] + .01, NORTH["lon"])
        self.geo.client.fail = True
        self.addCleanup(setattr, self.geo.client, "fail", False)
        down = self.seen(ride)
        self.assertEqual((down["state"], down.get("point")), ("UNAVAILABLE", None))
        with patch.object(tt, "MIN_INTERVAL_MS", 0):
            self.err("TRACKING_UNAVAILABLE", lambda: self.fix(ride, NORTH["lat"], NORTH["lon"]))
        self.err("TRACKING_UNAVAILABLE", lambda: self.share(ride, False))
        self.assertFalse(self.geo.client.overlap)                 # never a Redis call inside a DB transaction


def load_tests(loader, tests, pattern):
    # Only this module's tests, not the inherited map tests.
    return loader.loadTestsFromNames([f"{__name__}.TripTrackingTests.{n}" for n in dir(TripTrackingTests)
                                      if n.startswith("test_") and n in TripTrackingTests.__dict__])


if __name__ == "__main__":
    unittest.main()
