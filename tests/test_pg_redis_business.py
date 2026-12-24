# SPDX-License-Identifier: AGPL-3.0-only
"""Real #189/#191 business and compliance rules in bounded PG/Redis dispatch.

No stand-in predicate: the actual numbered migrations and authenticated business
and compliance services must supply the dispatch authority.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Event
from unittest.mock import patch
from zoneinfo import ZoneInfo
import unittest

import test_pg_redis_dispatch as dispatch
from backend.postgres_driver_business import PostgresDriverBusiness
from backend.postgres_reservations import PostgresReservations
from backend.postgres_staff_access import PostgresStaffAccess
from backend.postgres_support_compliance import PostgresSupportCompliance

uid = dispatch.uid
PW = "synthetic-testing-passphrase"
SETTINGS = {
    "name": "Synthetic Airport Rides", "booking_days": 7, "notice_minutes": 30,
    "buffer_minutes": 15, "max_rides_per_day": 13, "marketplace": "FILL_GAPS",
    "workdays": [0, 1, 2, 3, 4, 5, 6], "day_start": "00:00", "day_end": "23:59",
}


class RealBusinessDispatchTests(dispatch.CombinedDispatchTests):
    def setUp(self):
        super().setUp()
        self.business = PostgresDriverBusiness(self.connect, self.schema)

    def configure(self, driver, marketplace="FILL_GAPS"):
        return self.business.configure(self.tokens[driver], uid(), 0,
                                       {**SETTINGS, "marketplace": marketplace})

    def prefer(self, ride, driver, policy):
        code = self.business.issue_code(self.tokens[driver], uid())["code"]
        self.business.join(self.tokens[self.rider], uid(), code, True)
        return self.business.prefer(self.tokens[self.rider], uid(), ride, 1, driver, policy)

    def add_driver(self):
        driver, vehicle = uid(), uid()
        now = datetime.now(timezone.utc)
        with self.db.transaction() as c:
            c.execute("""INSERT INTO driver(id,eligible,verified_until,available_from,
                         available_until,seat_capacity) VALUES (%s,true,%s,%s,%s,4)""",
                      (driver, self.end + timedelta(days=1), now - timedelta(hours=1),
                       self.end + timedelta(days=1)))
            c.execute("INSERT INTO synthetic_vehicle VALUES (%s,%s,4,true,%s)",
                      (vehicle, driver, self.end + timedelta(days=1)))
        self.api.provision_test_account("third_driver", PW, "driver", driver)
        self.tokens[driver] = self.api.login("third_driver", PW)["token"]
        return driver

    def assert_invited(self, ride, expected, source):
        self.assertEqual(self._invited_drivers(ride), {expected})
        with self.db.transaction() as c:
            actual = [(str(d), s) for d, s in c.execute(
                "SELECT driver_id,source FROM dispatch_invitation_provenance WHERE ride_id=%s",
                (ride,)).fetchall()]
        self.assertEqual(actual, [(expected, source)])

    def test_real_own_only_and_compliance_filter_before_nearby_limit(self):
        held = self.add_driver()
        self.configure(self.driver, "OWN_ONLY")
        self.publish(self.driver, "IAH")
        self.publish(held, "IAH")
        self.publish(self.driver2, "Downtown")
        staff = PostgresStaffAccess(self.connect, self.schema)
        staff.provision_test_member("membership_one", PW, "MEMBERSHIP")
        token = staff.login("membership_one", PW)["token"]
        support = PostgresSupportCompliance(self.connect, self.schema)
        support.place_hold(token, uid(), held, "INSURANCE_LAPSE")
        ride = self.request()
        self.assertEqual(self.discover(ride, limit=1)["created"], 1)
        self.assert_invited(ride, self.driver2, "REDIS_GEO")

    def test_real_only_preference_before_nearby_limit(self):
        self.configure(self.driver2)
        self.publish(self.driver, "IAH")
        self.publish(self.driver2, "Downtown")
        ride = self.request()
        self.prefer(ride, self.driver2, "ONLY")
        self.assertEqual(self.discover(ride, limit=1)["created"], 1)
        self.assert_invited(ride, self.driver2, "REDIS_GEO")

    def test_real_first_preference_before_and_after_expiry(self):
        self.configure(self.driver2)
        self.publish(self.driver, "IAH")
        self.publish(self.driver2, "Downtown")
        ride = self.request()
        self.prefer(ride, self.driver2, "FIRST")
        self.assertEqual(self.discover(ride, limit=1)["created"], 1)
        self.assert_invited(ride, self.driver2, "REDIS_GEO")
        # Advance only the disposable preference deadline, without sleeping or
        # changing the database clock. The same actual rule must allow fallback.
        with self.db.transaction() as c:
            c.execute("UPDATE ride_driver_preference SET first_until=clock_timestamp()-interval '1 second' WHERE ride_id=%s",
                      (ride,))
        self.assertEqual(self.discover(ride, limit=1)["created"], 1)
        self.assertEqual(self._invited_drivers(ride), {self.driver, self.driver2})

    def test_real_own_only_before_scheduled_limit(self):
        blocked, eligible = sorted((self.driver, self.driver2))
        self.configure(blocked, "OWN_ONLY")
        self.cache.fail = True
        ride = self.request("SCHEDULED")
        out = self.discover(ride, limit=1)
        self.assertEqual((out["source"], out["created"]), ("SCHEDULED_DB", 1))
        self.assert_invited(ride, eligible, "SCHEDULED_DB")

    def test_scheduled_preselection_does_not_invert_reserve_lock_order(self):
        # Actual 011 may take business FOR SHARE during the scheduled scan.
        # Force the scan to finish while a canonical reserve locks the same
        # driver, then let both proceed. Non-overlapping rides must both succeed.
        self.configure(self.driver)
        chicago = ZoneInfo("America/Chicago")
        start = (datetime.now(chicago) + timedelta(days=1)).replace(
            hour=10, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
        competing = start + timedelta(hours=3)
        with self.db.transaction() as c:
            until = competing + timedelta(hours=3)
            c.execute("UPDATE driver SET verified_until=%s,available_until=%s WHERE id=%s",
                      (until,until,self.driver))
            c.execute("UPDATE synthetic_vehicle SET verified_until=%s WHERE driver_id=%s",
                      (until,self.driver))
            c.execute("UPDATE driver SET eligible=false WHERE id=%s",(self.driver2,))
        self.cache.fail = True
        other = self.request("SCHEDULED",start=competing,actor=self.other)
        self.assertEqual(self.discover(other,actor=self.other,limit=1)["created"],1)
        offer = self.offer(other,self.driver)
        ride = self.request("SCHEDULED",start=start)

        selected, driver_locked = Event(), Event()
        scheduled = self.dispatch._scheduled
        lock_driver = PostgresReservations._driver

        def pause_after_selection(cur,row,rid,limit,business):
            result = scheduled(cur,row,rid,limit,business)
            if rid == ride:
                self.assertEqual(result[0],[self.driver])
                selected.set()
                if not driver_locked.wait(5):
                    raise AssertionError("Reserve did not acquire the driver lock")
            return result

        def after_driver_lock(cur,driver,*args):
            result = lock_driver(cur,driver,*args)
            if str(driver) == self.driver:
                driver_locked.set()
            return result

        def reserve_other():
            if not selected.wait(5):
                raise AssertionError("Scheduled preselection did not finish")
            return self.api.reserve(self.tokens[self.other],uid(),other,1,offer)

        with patch.object(self.dispatch,"_scheduled",side_effect=pause_after_selection), \
             patch.object(PostgresReservations,"_driver",staticmethod(after_driver_lock)), \
             ThreadPoolExecutor(max_workers=2) as pool:
            selection = pool.submit(self.discover,ride,limit=1)
            booking = pool.submit(reserve_other)
            result = selection.result(timeout=20)
            held = booking.result(timeout=20)
        self.assertEqual((result["source"],result["created"]),("SCHEDULED_DB",1))
        self.assertEqual(held["status"],"RESERVED_TEST")
        self.assert_invited(ride,self.driver,"SCHEDULED_DB")
        with self.db.transaction() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM reservation WHERE ride_id=%s AND status='HELD_TEST'",
                                       (other,)).fetchone()[0],1)
            self.assertEqual(c.execute("SELECT count(*) FROM reservation WHERE ride_id=%s",(ride,)).fetchone()[0],0)

    def test_real_preference_changes_between_geo_and_locked_insert(self):
        self.configure(self.driver2)
        self.publish(self.driver, "IAH")
        self.publish(self.driver2, "Downtown")
        ride = self.request()
        self.cache.hook = lambda: self.prefer(ride, self.driver2, "ONLY")
        self.assertEqual(self.discover(ride, limit=2)["created"], 1)
        self.assert_invited(ride, self.driver2, "REDIS_GEO")


def load_tests(loader, tests, pattern):
    # Reuse isolated service/identity fixtures without rerunning parent tests.
    return unittest.TestSuite(RealBusinessDispatchTests(n) for n in
                              sorted(vars(RealBusinessDispatchTests)) if n.startswith("test_"))
