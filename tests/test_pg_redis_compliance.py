# SPDX-License-Identifier: AGPL-3.0-only
"""#191 x #199: real compliance holds against Codex's PostgreSQL + Redis GEO dispatch.

Codex's hold tests in test_pg_redis_dispatch.py use a disposable stand-in for the
predicate. Here they run unchanged against #191's real migration: holds placed through
PostgresSupportCompliance.place_hold, which replaces driver_dispatch_blocked() and revokes
the discovery epoch under the driver lock.
"""
import unittest

import test_pg_redis_dispatch as dispatch
from backend.postgres_staff_access import PostgresStaffAccess
from backend.postgres_support_compliance import PostgresSupportCompliance

uid = dispatch.uid
PW = "synthetic-testing-passphrase"
CODEX_HOLD_TESTS = ("test_driver_compliance_hold_does_not_poison_discovery",
                    "test_vehicle_hold_allows_only_unblocked_capable_vehicle")


class RealComplianceDispatchTests(dispatch.CombinedDispatchTests):
    def _install_test_compliance(self):
        """No stand-in: the real #191 predicate and triggers are already migrated."""
        staff = PostgresStaffAccess(self.connect, self.schema)
        staff.provision_test_member("membership_one", PW, "MEMBERSHIP")
        self.staff_token = staff.login("membership_one", PW)["token"]
        self.support = PostgresSupportCompliance(self.connect, self.schema)

    def _block(self, driver, vehicle=None):
        return self.support.place_hold(self.staff_token, uid(), driver, "INSURANCE_LAPSE", vehicle=vehicle)

    def epoch(self, driver):
        with self.db.transaction() as c:
            return c.execute("SELECT epoch, online_until FROM driver_discovery WHERE driver_id=%s",
                             (driver,)).fetchone()

    def test_hold_revokes_discovery_epoch_and_lift_restores_dispatch(self):
        self._install_test_compliance()
        lease, obs = self.publish()
        self.publish(self.driver2)
        before = self.epoch(self.driver)
        hold = self._block(self.driver)
        after = self.epoch(self.driver)
        self.assertEqual((after[0], after[1]), (before[0] + 1, None))
        token = self.tokens[self.driver]
        self.assertEqual(self.dispatch.publish(token, obs, epoch=lease["epoch"]), "NOT_AUTHORIZED")
        self.err("DRIVER_INELIGIBLE", lambda: self.dispatch.enable(token, consent_seconds=60, online_seconds=30))
        ride = self.request()
        self.assertEqual(self._invited_drivers(ride) | set(), set())
        self.assertEqual(self.discover(ride)["created"], 1)
        self.assertEqual(self._invited_drivers(ride), {self.driver2})
        # Lifting the hold lets the driver go online again with a fresh epoch.
        self.support.lift_hold(self.staff_token, uid(), hold["hold_id"], "Insurance renewed (synthetic)")
        fresh = self.dispatch.enable(token, consent_seconds=60, online_seconds=30)
        self.assertGreater(fresh["epoch"], after[0])


def load_tests(loader, tests, pattern):
    names = list(CODEX_HOLD_TESTS) + [n for n in vars(RealComplianceDispatchTests) if n.startswith("test_")]
    return unittest.TestSuite(RealComplianceDispatchTests(n) for n in names)
