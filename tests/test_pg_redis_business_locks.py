# SPDX-License-Identifier: AGPL-3.0-only
"""#207 review: lock order between business-aware scheduled discovery and a concurrent hold.

reserve locks the driver row, then 008's hold rule locks driver_business FOR UPDATE. Discovery's
pre-limit business predicate must take no lock, or it would hold driver_business while waiting for
the driver row and deadlock with that hold.
"""
import threading
import time
import unittest

import test_pg_redis_business as business

uid = business.uid


class BusinessLockOrderTests(business.RealBusinessDispatchTests):
    def test_advisory_predicate_takes_no_lock_and_locked_variant_does(self):
        import psycopg
        self.configure(self.driver)
        ride = self.request()
        with self.db.transaction() as a:
            self.assertFalse(a.execute("SELECT ride_driver_dispatch_blocked(%s,%s)",
                                       (ride, self.driver)).fetchone()[0])
            with self.db.transaction() as b:      # nothing held: a writer gets the row at once
                b.execute("SELECT 1 FROM driver_business WHERE driver_id=%s FOR UPDATE NOWAIT", (self.driver,))
        with self.db.transaction() as a:
            self.assertIsNone(a.execute("SELECT ride_driver_dispatch_reason_locked(%s,%s)",
                                        (ride, self.driver)).fetchone()[0])
            with self.assertRaises(psycopg.errors.LockNotAvailable):
                with self.db.transaction() as b:  # the durable guards' variant serializes writers
                    b.execute("SELECT 1 FROM driver_business WHERE driver_id=%s FOR UPDATE NOWAIT",
                              (self.driver,))

    def test_scheduled_discovery_and_concurrent_hold_do_not_deadlock(self):
        self.configure(self.driver)
        self.cache.fail = True
        ride = self.request("SCHEDULED")
        result = {}
        with self.db.transaction() as hold:
            # The hold's order: the driver row, then (after discovery is waiting) driver_business.
            hold.execute("SELECT 1 FROM driver WHERE id=%s FOR UPDATE", (self.driver,))

            def run():
                try:
                    result["out"] = self.discover(ride, limit=2)
                except Exception as exc:              # reported below, never swallowed
                    result["error"] = exc
            worker = threading.Thread(target=run)
            worker.start()
            for _ in range(100):                      # until discovery waits on the driver row
                waiting = hold.execute("""SELECT count(*) FROM pg_locks l JOIN pg_stat_activity s ON s.pid=l.pid
                                          WHERE NOT l.granted AND s.datname=current_database()""").fetchone()[0]
                if waiting:
                    break
                time.sleep(0.05)
            self.assertTrue(waiting, "discovery never reached the driver lock")
            hold.execute("SELECT 1 FROM driver_business WHERE driver_id=%s FOR UPDATE", (self.driver,))
        worker.join(timeout=30)
        self.assertNotIn("error", result, result.get("error"))
        out = result["out"]
        # The whole batch survived: both eligible drivers are invited from the schedule.
        self.assertEqual((out["source"], out["created"]), ("SCHEDULED_DB", 2))
        self.assertEqual(self._invited_drivers(ride), {self.driver, self.driver2})


def load_tests(loader, tests, pattern):
    return unittest.TestSuite(BusinessLockOrderTests(n) for n in
                              sorted(vars(BusinessLockOrderTests)) if n.startswith("test_"))
