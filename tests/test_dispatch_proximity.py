# SPDX-License-Identifier: AGPL-3.0-only
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from backend.app import Problem
from backend.community_market import CommunityMarket, DEMO_ACTORS, MAX_INVITES, synthetic_profile
from backend.community_store import SQLiteMarket
from backend.dispatch_proximity import SYNTHETIC_SCOPE
from backend.h3_candidates import Observation, MAX_ROWS
from backend.local_routing import POINTS

try:
    import h3
except ImportError:
    h3 = None


class DispatchProximityTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 22, 16, tzinfo=timezone.utc)
        self.clock = lambda: self.now
        self.market = CommunityMarket(self.clock)
        self.payload = dict(request_id="dispatch-proximity-1", airport="IAH",
                            zone="Katy", direction="TO_AIRPORT",
                            pickup_at=(self.now + timedelta(hours=2)).isoformat(),
                            vehicle="SEDAN", seats=2, bags=2)

    def row(self, driver, zone="Katy", **kw):
        lat, lon = POINTS[zone]
        values = dict(driver=driver, scope=SYNTHETIC_SCOPE, lat=lat, lon=lon,
                      observed_at=self.now, consent_until=self.now+timedelta(minutes=2),
                      available=True)
        return Observation(**{**values, **kw})

    def ride(self, market=None, **changes):
        market = market or self.market
        return market.dispatch("POST", "/requests", DEMO_ACTORS["rider-a"],
                               {**self.payload, **changes})[1]

    def drivers(self, market=None):
        return [i["driver"] for i in (market or self.market)._invites.values() if i["active"]]

    def test_disabled_default_exact_coverage(self):
        self.ride()
        self.assertEqual(set(self.drivers()), {"driver-a", "driver-b"})
        self.assertIsNone(getattr(self.market, "_dispatch_proximity_result", None))

    def test_missing_dependency_keeps_dispatch(self):
        with patch.dict("sys.modules", {"h3": None}):
            self.market._set_dispatch_proximity([self.row("driver-a")])
        self.ride()
        self.assertEqual(set(self.drivers()), {"driver-a", "driver-b"})
        self.assertEqual(self.market._dispatch_proximity_result["source"], "LINEAR_UNAVAILABLE")

    def test_expired_snapshot_falls_back(self):
        self.market._set_dispatch_proximity([self.row("driver-a")])
        self.now += timedelta(seconds=60)
        self.ride()
        self.assertEqual(set(self.drivers()), {"driver-a", "driver-b"})
        self.assertEqual(self.market._dispatch_proximity_result["source"], "BASELINE_UNAVAILABLE")

    def test_bad_replacement_clears_previous_snapshot(self):
        row = self.row("driver-a")
        self.market._set_dispatch_proximity([row])
        self.market._set_dispatch_proximity([row]*(MAX_ROWS+1))
        self.assertIsNone(self.market._dispatch_proximity)
        self.ride()
        self.assertEqual(set(self.drivers()), {"driver-a", "driver-b"})

    def test_clear_revokes_snapshot_not_booking_eligibility(self):
        self.market._set_dispatch_proximity([self.row("driver-a")])
        self.market._set_dispatch_proximity(None)
        self.ride()
        self.assertEqual(set(self.drivers()), {"driver-a", "driver-b"})
        self.assertIsNone(self.market._dispatch_proximity_result)

    @unittest.skipUnless(h3, "optional H3 library not installed")
    def test_actual_index_lookup_and_residual_eligibility(self):
        # One geographically near driver, the other has no observation at all.
        self.market._set_dispatch_proximity([self.row("driver-a")])
        self.ride()
        self.assertEqual(set(self.drivers()), {"driver-a", "driver-b"})
        self.assertEqual(self.market._dispatch_proximity_result,
                         {"source":"H3", "nearby_count":1, "examined":1})
        result = self.market.dispatch("GET", "/invitations", DEMO_ACTORS["driver-a"], {})[1]
        self.assertNotIn("nearby_count", result[0])
        self.assertNotIn("lat", result[0])

    @unittest.skipUnless(h3, "optional H3 library not installed")
    def test_no_geo_rights_from_wrong_scope_source_or_denied_consent(self):
        self.market._set_dispatch_proximity([
            self.row("driver-a", scope="foreign-market"),
            self.row("driver-b", consent_until=self.now),
            self.row("driver-c", source="DEVICE_TEST"),
            self.row("driver-d", observed_at=self.now-timedelta(seconds=60)),
        ])
        self.ride()
        self.assertEqual(self.market._dispatch_proximity_result["nearby_count"], 0)
        self.assertEqual(set(self.drivers()), {"driver-a", "driver-b"})

    @unittest.skipUnless(h3, "optional H3 library not installed")
    def test_availability_version_revokes_old_geographic_observation(self):
        self.market._set_dispatch_proximity([self.row("driver-a")])
        self.market.availability("driver-a", {"available":True,
            "until":(self.now+timedelta(days=1)).isoformat(),
            "expected_version":1, "request_id":"renew-availability-1"})
        self.ride()
        self.assertEqual(self.market._dispatch_proximity_result["nearby_count"], 0)
        self.assertEqual(set(self.drivers()), {"driver-a", "driver-b"})

    @unittest.skipUnless(h3, "optional H3 library not installed")
    def test_near_does_not_bypass_safety_hold_block_or_capacity(self):
        self.market._set_dispatch_proximity([self.row(d) for d in ("driver-a","driver-b","driver-c")])
        self.market._profiles["driver-a"]["safety_hold"] = True
        self.market._rider_blocks["rider-a"] = [{"driver":"driver-b"}]
        self.ride()
        self.assertEqual(self.market._dispatch_proximity_result["nearby_count"], 3)
        self.assertEqual(self.drivers(), [])

    @unittest.skipUnless(h3, "optional H3 library not installed")
    def test_far_preferred_business_owner_remains_eligible_even_offline(self):
        ride = self.ride()
        stored = self.market._requests[ride["id"]]
        self.market._businesses["driver-b"] = {"marketplace":"OWN_ONLY"}
        self.market._availability["driver-b"]["available"] = False
        stored["preferred_driver_id"] = "driver-b"
        stored["preferred_policy"] = "PREFERRED_ONLY"
        self.market._set_dispatch_proximity([self.row("driver-a")])
        self.assertEqual(self.market._invitation_candidates(stored,1), ["driver-b"])

    @unittest.skipUnless(h3, "optional H3 library not installed")
    def test_cap_fair_order_exact_parity_with_partial_snapshot(self):
        ride = self.ride()
        original = deepcopy(self.market._requests[ride["id"]])
        def fixture():
            m = CommunityMarket(self.clock)
            for n in range(14):
                key = f"fixture-{n:02}"
                m._profiles[key] = synthetic_profile(self.now)
                m._availability[key] = {"available":True,"version":1,
                                       "until":(self.now+timedelta(days=1)).isoformat()}
            m._requests[original["id"]] = deepcopy(original)
            return m
        baseline, enabled = fixture(), fixture()
        enabled._set_dispatch_proximity([self.row("fixture-01"), self.row("fixture-12", "Galveston")])
        for m in (baseline,enabled): m._invite(m._requests[original["id"]])
        self.assertEqual(len(self.drivers(enabled)), MAX_INVITES)
        self.assertEqual(self.drivers(enabled), self.drivers(baseline))

    @unittest.skipUnless(h3, "optional H3 library not installed")
    def test_booking_rechecks_eligibility_after_geographic_discovery(self):
        self.market._set_dispatch_proximity([self.row("driver-a")])
        ride = self.ride()
        inv = self.market.dispatch("GET","/invitations",DEMO_ACTORS["driver-a"],{})[1][0]
        bid = self.market.dispatch("POST",f"/invitations/{inv['invitation_id']}/bid",
                                   DEMO_ACTORS["driver-a"],
                                   {"request_id":"geo-bid-0001","driver_fare_cents":7500})[1]
        self.market._profiles["driver-a"]["safety_hold"] = True
        with self.assertRaises(Problem) as err:
            self.market.dispatch("POST",f"/requests/{ride['id']}/accept",DEMO_ACTORS["rider-a"],
                                 {"offer_id":bid["offer_id"]})
        self.assertEqual(err.exception.status,409)
        self.assertNotEqual(self.market._requests[ride["id"]]["status"],"ASSIGNED")

    @unittest.skipUnless(h3, "optional H3 library not installed")
    def test_authenticated_pilot_uses_same_invitation_hook(self):
        import test_community_pilot as pilot
        fixture = pilot.PilotTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.approve()
        driver=fixture.actors["driver-test"]
        lat,lon=POINTS["Katy"]
        observation=Observation(driver,SYNTHETIC_SCOPE,lat,lon,fixture.now,
                                fixture.now+timedelta(minutes=2),True)
        def inject(m):
            m._set_dispatch_proximity([observation])
            return 200, {}
        fixture.market._execute("/fixture-proximity",inject)
        fixture.request()
        diag=fixture.market._cache.m._dispatch_proximity_result
        self.assertEqual((diag["source"],diag["nearby_count"]),("H3",1))
        invitation=fixture.get("driver-test","/invitations")[0]
        self.assertNotIn("nearby_count",invitation)
        self.assertNotIn("pickup_at",invitation)

    @unittest.skipUnless(h3, "optional H3 library not installed")
    def test_sqlite_real_transaction_snapshot_not_persisted(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"dispatch.sqlite"
            store = SQLiteMarket(path, self.clock)
            def inject(m):
                m._set_dispatch_proximity([self.row("driver-a")])
                return 200, {}
            store._execute("/fixture-proximity", inject)
            self.ride(store)
            self.assertEqual(store._cache.m._dispatch_proximity_result["source"], "H3")
            with sqlite3.connect(path) as db:
                names = {row[0] for row in db.execute("SELECT DISTINCT bucket FROM entities")}
                self.assertFalse(any("proximity" in x for x in names))
            reopened = SQLiteMarket(path, self.clock)
            result = reopened.dispatch("GET","/invitations",DEMO_ACTORS["driver-a"],{})[1]
            self.assertEqual(len(result),1)
            self.assertIsNone(getattr(reopened._cache.m,"_dispatch_proximity",None))


if __name__ == "__main__":
    unittest.main()
