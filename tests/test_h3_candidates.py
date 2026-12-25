# SPDX-License-Identifier: AGPL-3.0-only
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from math import pi
import random
import unittest

from backend.h3_candidates import CandidateIndex, Observation, FRESH, MAX_ROWS, EARTH_RADIUS_M
from backend.community_market import CommunityMarket, DEMO_ACTORS

try:
    import h3
except ImportError:
    h3 = None

NOW = datetime(2026, 12, 22, 15, tzinfo=timezone.utc)
SCOPE = "synthetic-market"
LAT, LON = 29.76, -95.37


def row(driver, lat=LAT, lon=LON, **kwargs):
    fields = dict(driver=driver, scope=SCOPE, lat=lat, lon=lon,
                  observed_at=NOW, consent_until=NOW+timedelta(minutes=2),
                  available=True)
    fields.update(kwargs)
    return Observation(**fields)


def search(index, **kwargs):
    fields = dict(scope=SCOPE, lat=LAT, lon=LON, radius_m=2000,
                  now=NOW, authorize=lambda _: True)
    fields.update(kwargs)
    return index.query(**fields)


class FallbackTests(unittest.TestCase):
    def test_disabled_and_missing_library_exact_results(self):
        rows = [row("near"), row("far", 30.5, -95.37)]
        for enabled, expected in [(False, "LINEAR_DISABLED"), (True, "LINEAR_UNAVAILABLE")]:
            index = CandidateIndex(rows, scope=SCOPE, now=NOW, enabled=enabled, adapter=None)
            result = search(index)
            self.assertEqual((result.drivers, result.source), (("near",), expected))

    def test_library_failure_discards_all_partial_cells(self):
        class Broken:
            calls = 0
            def latlng_to_cell(self, *args):
                self.calls += 1
                if self.calls > 1:
                    raise RuntimeError("fake adapter failure")
                return "cell"
            def is_valid_cell(self, cell):
                return True
            def get_resolution(self, cell):
                return 8
        index = CandidateIndex([row("a"), row("b")], scope=SCOPE, now=NOW,
                               enabled=True, adapter=Broken())
        self.assertEqual(search(index).source, "LINEAR_INDEX_ERROR")
        self.assertEqual(search(index).drivers, ("a", "b"))

    def test_validation_consent_scope_and_current_authority(self):
        fresh = row("fresh")
        rows = [
            fresh, row("blocked"), row("revoked"), row("not-available", available=False),
            row("other-scope", scope="another-business"), row("wrong-source", source="DEVICE_TEST"),
            row("expired", consent_until=NOW), row("stale", observed_at=NOW-FRESH),
            row("future", observed_at=NOW+timedelta(seconds=1)),
            row("nan", lat=float("nan")), row("invalid", lon=181),
            row("bool", lat=True), row("naive", observed_at=NOW.replace(tzinfo=None)),
            row("dup"), row("dup", available=False), row("soon", consent_until=NOW+timedelta(seconds=1)),
        ]
        index = CandidateIndex(rows, scope=SCOPE, now=NOW, enabled=h3 is not None)
        allow = lambda key: key not in {"blocked", "revoked"}
        self.assertEqual(search(index, authorize=allow,
                                now=NOW+timedelta(seconds=2)).drivers, ("fresh",))
        self.assertEqual(search(index, baseline=True, authorize=allow,
                                now=NOW+timedelta(seconds=2)).drivers, ("fresh",))
        with self.assertRaises(PermissionError):
            search(index, scope="another-business")
        with self.assertRaises(ValueError):
            search(index, now=NOW+FRESH)
        with self.assertRaises(ValueError):
            search(index, now=NOW-timedelta(seconds=1))
        with self.assertRaises(ValueError):
            search(index, radius_m=0)
        with self.assertRaises(ValueError):
            search(index, lat=float("inf"))
        with self.assertRaises(ValueError):
            search(index, authorize=None)
        self.assertEqual(search(index, authorize=lambda _: 1).drivers, ())
        def failed(_):
            raise RuntimeError("authorization failed")
        with self.assertRaises(RuntimeError):
            search(index, authorize=failed)

    def test_oversize_raises_instead_of_truncating(self):
        with self.assertRaises(ValueError):
            CandidateIndex((row(str(i)) for i in range(MAX_ROWS+1)), scope=SCOPE, now=NOW)


@unittest.skipIf(h3 is None, "optional H3 not installed (install requirements-h3.txt)")
class RealH3Tests(unittest.TestCase):
    def test_real_h3_boundaries_and_parity(self):
        rng = random.Random(148)
        # Near adjacent H3 cells, including positions across a cell boundary.
        seed = h3.latlng_to_cell(LAT, LON, 8)
        cells = h3.grid_disk(seed, 2)
        self.assertGreater(len(cells), 1)
        rows = [row("cell-"+str(i), *h3.cell_to_latlng(cell)) for i, cell in enumerate(cells)]
        rows += [row(str(i), LAT+rng.uniform(-.3,.3), LON+rng.uniform(-.3,.3)) for i in range(1200)]
        index = CandidateIndex(rows, scope=SCOPE, now=NOW, enabled=True)
        self.assertEqual(search(index).source, "H3")
        for i in range(100):
            args = dict(lat=LAT+rng.uniform(-.2,.2), lon=LON+rng.uniform(-.2,.2),
                        radius_m=rng.choice([150, 1500, 5000, 30000]),
                        authorize=lambda d: not d.endswith("9"))
            self.assertEqual(search(index, **args).drivers, search(index, baseline=True, **args).drivers)
        self.assertLess(search(index).examined, search(index, baseline=True).examined)

    def test_pentagon_pole_antimeridian_and_radius_boundary(self):
        p = h3.get_pentagons(8)[0]
        plat, plon = h3.cell_to_latlng(p)
        r = 2000
        delta = r/EARTH_RADIUS_M*180/pi
        for lat, lon, positions in [
            (plat, plon, [h3.cell_to_latlng(c) for c in h3.grid_disk(p, 1)]),
            (89.99, 0, [(89.99, 180), (89.99, -180), (89.999, 0)]),
            (0, 179.999, [(0,-179.999), (0,179.99), (0,170)]),
            (0,0, [(delta,0), (delta*1.00001,0), (delta*.99999,0)]),
        ]:
            idx = CandidateIndex([row(str(i), *position) for i, position in enumerate(positions)],
                                 scope=SCOPE, now=NOW, enabled=True)
            args = dict(lat=lat, lon=lon, radius_m=r)
            self.assertEqual(search(idx, **args).source, "H3")
            self.assertEqual(search(idx, **args).drivers, search(idx, baseline=True, **args).drivers)
            if lat == lon == 0:
                self.assertEqual(search(idx, **args).drivers, ("0","2"))

    def test_existing_market_still_authoritative_and_unchanged(self):
        market = CommunityMarket(lambda: NOW)
        payload = dict(request_id="h3-test-request", airport="IAH", zone="Katy",
                       direction="TO_AIRPORT", pickup_at=(NOW+timedelta(hours=2)).isoformat(),
                       vehicle="SEDAN", seats=2, bags=2)
        ride = market.dispatch("POST", "/requests", DEMO_ACTORS["rider-a"], payload)[1]
        actual = market._requests[ride["id"]]
        # Existing market eligibility, vehicle/party constraints, schedule and
        # business protections. No new invitation or changed price by this query.
        before = deepcopy((market._requests, market._invites, market._offers))
        observations = [row(d) for d in (*market._profiles, "driver-unverified")]
        index = CandidateIndex(observations, scope=SCOPE, now=NOW, enabled=True)
        allowed = set(market._invitation_candidates(actual, 1))
        gate = lambda d: d in allowed and market._available(d, actual)
        self.assertEqual(search(index, authorize=gate).drivers, tuple(sorted(allowed)))
        self.assertNotIn("driver-unverified", search(index, authorize=gate).drivers)
        self.assertEqual(before, (market._requests, market._invites, market._offers))
        # A previously indexed driver can become unavailable and must not pass.
        d = next(iter(allowed))
        market._availability[d]["available"] = False
        self.assertNotIn(d, search(index, authorize=gate).drivers)

    def test_market_business_policy_and_conflicting_assignment(self):
        market = CommunityMarket(lambda: NOW)
        def call(who, method, path, body=None):
            return market.dispatch(method, path, DEMO_ACTORS[who], body or {})[1]
        call("driver-b", "POST", "/business", {
            "request_id": "h3-business-test", "name": "Synthetic Business", "booking_days": 7, "notice_minutes": 60,
            "buffer_minutes": 15, "max_rides_per_day": 13, "marketplace": "OWN_ONLY",
            "workdays": [0,1,2,3,4,5,6], "start": "00:00", "end": "23:59",
            "expected_version": 0})
        payload = dict(request_id="h3-booking-first", airport="IAH", zone="Katy",
                       direction="TO_AIRPORT", pickup_at=(NOW+timedelta(hours=2)).isoformat(),
                       vehicle="SEDAN", seats=2, bags=2)
        ride = call("rider-a", "POST", "/requests", payload)
        invite = call("driver-a", "GET", "/invitations")[0]
        offer = call("driver-a", "POST", "/invitations/"+invite["invitation_id"]+"/bid",
                     {"request_id":"h3-offer-first", "driver_fare_cents":7500})
        assigned = call("rider-a", "POST", "/requests/"+ride["id"]+"/accept",
                        {"offer_id": offer["offer_id"]})
        self.assertEqual(assigned["status"], "ASSIGNED")
        new = call("rider-b", "POST", "/requests", {**payload, "request_id":"h3-booking-next"})
        actual = market._requests[new["id"]]
        idx = CandidateIndex([row(d) for d in market._profiles], scope=SCOPE,
                             now=NOW, enabled=True)
        def gate(d):
            return d in market._invitation_candidates(actual, 1) and market._available(d, actual)
        self.assertFalse(market._business_ok("driver-b", actual))
        self.assertFalse(market._available("driver-a", actual))
        self.assertEqual(search(idx, authorize=gate).drivers, ())
        self.assertEqual(market._requests[ride["id"]]["status"], "ASSIGNED")
        self.assertEqual(market._requests[ride["id"]]["locked_pricing"]["driver_fare_cents"], 7500)

    def test_no_consent_from_assigned_trip_tracking(self):
        idx = CandidateIndex([row("trip", source="DEVICE_TEST"), row("market")],
                             scope=SCOPE, now=NOW, enabled=True)
        self.assertEqual(search(idx).drivers, ("market",))


if __name__ == "__main__":
    unittest.main()


class H3GridRuntimeTests(unittest.TestCase):
    def setUp(self):
        from backend.h3_dispatch_grid import H3DispatchGrid, DemandObservation
        self.Grid, self.Demand = H3DispatchGrid, DemandObservation
        self.scope = "rg_test_grid"
        self.args = dict(scope=self.scope, now=NOW,
                         window_start=NOW-timedelta(minutes=10), window_end=NOW,
                         authorize_supply=lambda _: True, authorize_request=lambda _: True)

    def supply(self, key, lat=LAT, lon=LON, **kwargs):
        kwargs.setdefault("scope", self.scope)
        return row(key, lat, lon, **kwargs)

    def demand(self, key, lat=LAT, lon=LON, **kwargs):
        fields = dict(request=key, scope=self.scope, lat=lat, lon=lon,
                      requested_at=NOW-timedelta(minutes=1))
        fields.update(kwargs)
        return self.Demand(**fields)

    class Adapter:
        """Contract fixture, not H3 geometry evidence."""
        def __init__(self):
            self.calls = 0

        def latlng_to_cell(self, lat, lon, resolution):
            self.calls += 1
            return f"{resolution}:{int(lat)}"

        def cell_to_parent(self, cell, resolution):
            return f"{resolution}:{cell.split(':')[1]}"

        def is_valid_cell(self, cell):
            return isinstance(cell, str) and ":" in cell

        def get_resolution(self, cell):
            return int(cell.split(":")[0])

    def test_startup_flag_disabled_does_not_touch_data_or_library(self):
        self.assertFalse(self.Grid.from_env({}).enabled)
        self.assertFalse(self.Grid.from_env({"RIDEGURU_H3_ENABLED":"0"}).enabled)
        self.assertTrue(self.Grid.from_env({"RIDEGURU_H3_ENABLED":"1"}).enabled)
        for bad in ("", "true", " 1", "2", 1, True, None):
            with self.assertRaises(ValueError):
                self.Grid.from_env({"RIDEGURU_H3_ENABLED":bad})
        adapter = self.Adapter()
        grid = self.Grid(False, adapter)
        def forbidden():
            raise AssertionError("disabled reader touched snapshot")
            yield
        self.assertEqual(grid.aggregate(forbidden(), forbidden(), **self.args).status, "DISABLED")
        self.assertIsNone(grid.proximity(forbidden(), scope=self.scope, now=NOW))
        self.assertEqual(adapter.calls, 0)

    def test_separate_sparse_counts_consent_and_scope(self):
        from dataclasses import asdict
        adapter = self.Adapter()
        grid = self.Grid(True, adapter)
        supply = [self.supply("private-driver-"+str(i)) for i in range(3)]
        supply += [self.supply("foreign", scope="rg_test_other"),
                   self.supply("expired", consent_until=NOW),
                   self.supply("stale", observed_at=NOW-FRESH),
                   self.supply("revoked"), self.supply("duplicate"),
                   self.supply("duplicate", available=False),
                   self.supply("trip", source="ASSIGNED_TRIP"),
                   self.supply("bad", lat=float("nan")),
                   self.supply("sparse", lat=30.5)]
        demand = [self.demand("sensitive-request-"+str(i), lat=30.5) for i in range(3)]
        demand += [self.demand("one"), self.demand("at-end", requested_at=NOW),
                   self.demand("old", requested_at=NOW-timedelta(hours=1)),
                   self.demand("wrong-scope", scope="rg_test_other"),
                   self.demand("duplicate", lat=31), self.demand("duplicate"),
                   self.demand("blocked")]
        result = grid.aggregate(supply, demand, **{**self.args,
                                "authorize_supply": lambda key: key != "revoked",
                                "authorize_request": lambda key: key != "blocked"})
        self.assertEqual(result.status,"H3_OK")
        self.assertEqual([(c.cell,c.available_supply,c.request_count) for c in result.cells],
                         [("7:29",3,None),("7:30",None,3)])
        self.assertEqual(set(asdict(result.cells[0])),{"cell","available_supply","request_count"})
        self.assertNotIn("private-driver", repr(result))
        self.assertNotIn("sensitive-request", repr(result))
        self.assertEqual(adapter.calls,8)  # four supply + four demand, only authorized
        # Entirely sparse cells are omitted rather than exposing zeros.
        self.assertEqual(grid.aggregate([self.supply("solo")],[],**self.args).cells,())

    def test_optional_library_failure_and_capacity_are_not_counts(self):
        unavailable = self.Grid(True, None)
        self.assertEqual(unavailable.aggregate([],[],**self.args).status,"H3_UNAVAILABLE")
        result = unavailable.proximity([self.supply("a")],scope=self.scope,now=NOW)
        self.assertEqual(result.query(scope=self.scope,now=NOW,lat=LAT,lon=LON,
                                      radius_m=100,authorize=lambda _:True).source,"LINEAR_UNAVAILABLE")
        class Broken(self.Adapter):
            def cell_to_parent(inner, cell, resolution):
                if inner.calls > 3:
                    raise RuntimeError("optional adapter failure")
                return super().cell_to_parent(cell,resolution)
        grid = self.Grid(True, Broken())
        result = grid.aggregate([self.supply(str(i)) for i in range(4)],[],**self.args)
        self.assertEqual((result.status,result.cells),("H3_ERROR",()))
        result = grid.aggregate((self.supply(str(i)) for i in range(MAX_ROWS+1)),[],**self.args)
        self.assertEqual((result.status,result.cells),("CAPACITY_EXCEEDED",()))
        def denied(_):
            raise RuntimeError("authority unavailable")
        with self.assertRaisesRegex(RuntimeError,"authority unavailable"):
            self.Grid(True,self.Adapter()).aggregate([self.supply("a")],[],**{
                **self.args,"authorize_supply":denied})
        for changes in ({"scope":"production"}, {"window_end":NOW+timedelta(seconds=1)},
                        {"window_start":NOW-timedelta(hours=2)}, {"authorize_request":None}):
            with self.assertRaises(ValueError):
                self.Grid(True,self.Adapter()).aggregate([],[],**{**self.args,**changes})

    @unittest.skipIf(h3 is None,"optional H3 not installed (install requirements-h3.txt)")
    def test_real_h3_parent_semantics_and_special_cells(self):
        grid = self.Grid(True)
        for loc in ((LAT,LON), h3.cell_to_latlng(h3.get_pentagons(8)[0]),
                    (89.99,179.999),(0,-179.999)):
            fine = h3.latlng_to_cell(*loc,8)
            parent = h3.cell_to_parent(fine,7)
            supply = [self.supply(str(i),*loc) for i in range(3)]
            demand = [self.demand(str(i),*loc) for i in range(3)]
            result = grid.aggregate(supply,demand,**self.args)
            self.assertEqual(result.status,"H3_OK")
            self.assertEqual([(c.cell,c.available_supply,c.request_count) for c in result.cells],
                             [(parent,3,3)])
            index = grid.proximity(supply,scope=self.scope,now=NOW)
            args = dict(scope=self.scope,now=NOW,lat=loc[0],lon=loc[1],
                        radius_m=100,authorize=lambda _: True)
            self.assertEqual(index.query(**args).drivers,index.query(**args,baseline=True).drivers)
            self.assertEqual(index.query(**args).source,"H3")
