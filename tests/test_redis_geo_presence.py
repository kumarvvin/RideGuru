# SPDX-License-Identifier: AGPL-3.0-only
"""Local-only integration: launch disposable Redis/Valkey on a private loopback port."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import os
import secrets
import socket
import subprocess
import tempfile
import threading
import time
import unittest
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from backend.h3_candidates import CandidateIndex, Observation
from backend.redis_geo_presence import RedisGeoPresence
from backend.navigation_policy import map_budget, synthetic_navigation_url
from backend.redis_dispatch_proximity import RedisDispatchProximity, DiscoveryConsent
from backend.community_market import CommunityMarket, DEMO_ACTORS
from backend.local_routing import POINTS

BIN = os.environ.get("RIDEGURU_TEST_REDIS_BIN")
REQUIRED = os.environ.get("RIDEGURU_REQUIRE_REDIS_TESTS") == "1"


def observation(driver, scope, lat=29.76, lon=-95.37, offset=-1, consent=120):
    now = datetime.now(timezone.utc)
    return Observation(driver, scope, lat, lon, now+timedelta(seconds=offset),
                       now+timedelta(seconds=consent), True)


class GeoBoundaryTests(unittest.TestCase):
    def test_namespace_and_validation(self):
        for bad in ("production", "rg_test_", "rg_test_a}:other", None):
            with self.assertRaises(ValueError):
                RedisGeoPresence(None, scope=bad)
        adapter=RedisGeoPresence(None,scope="rg_test_geo")
        with self.assertRaises(ValueError):
            adapter.update(observation("driver","rg_test_other"),version=1,authorize=lambda *_:True)
        for value in (90, float("nan"), True):
            with self.assertRaises(ValueError):
                adapter.update(observation("driver",adapter.scope,lat=value),
                               version=1,authorize=lambda *_:True)
        with self.assertRaises(ValueError):
            adapter.nearby(lat=29,lon=-95,radius_m=5000,limit=0,authorize=lambda *_:True)
        with self.assertRaises(ValueError):
            adapter.remove("driver",version=2**53)

    def test_cache_and_authority_outage(self):
        adapter=RedisGeoPresence(None,scope="rg_test_offline")
        self.assertEqual(adapter.update(observation("driver",adapter.scope),version=1,
                                       authorize=lambda *_:True),"UNAVAILABLE")
        self.assertEqual(adapter.remove("driver",version=2),"UNAVAILABLE")
        result=adapter.nearby(lat=29,lon=-95,radius_m=5000,limit=2,authorize=lambda *_:True)
        self.assertEqual((result.drivers,result.source,result.truncated),((),"REDIS_UNAVAILABLE",True))

    def test_phase_cost_policy_and_consent(self):
        self.assertTrue(map_budget("AVAILABLE").discover)
        self.assertTrue(map_budget("ASSIGNED").pickup_tracking)
        self.assertFalse(map_budget("ASSIGNED").discover)
        underway=map_budget("IN_PROGRESS")
        self.assertFalse(underway.discover or underway.pickup_tracking or underway.route_refresh)
        self.assertTrue(underway.ride_safety_only)
        self.assertTrue(map_budget("UNKNOWN").ride_safety_only)
        self.assertFalse(map_budget("COMPLETED").external_navigation)
        for phase in ("AVAILABLE","COMPLETED","CANCELLED","UNKNOWN"):
            self.assertIsNone(synthetic_navigation_url(phase=phase,actor_role="driver",
                authorized_stop="IAH",external_consent=True))
        for role,stop,consent in (("passenger","IAH",True),("driver","unapproved address",True),
                                  ("driver","IAH",False)):
            self.assertIsNone(synthetic_navigation_url(phase="IN_PROGRESS",actor_role=role,
                authorized_stop=stop,external_consent=consent))
        first=synthetic_navigation_url(phase="ASSIGNED",actor_role="driver",
                                       authorized_stop="IAH",external_consent=True)
        changed=synthetic_navigation_url(phase="IN_PROGRESS",actor_role="driver",
                                         authorized_stop="HOU",external_consent=True)
        p=urlsplit(first)
        q=parse_qs(p.query)
        self.assertEqual((p.scheme,p.hostname,p.path),("https","www.google.com","/maps/dir/"))
        self.assertEqual(q["api"],["1"])
        self.assertEqual(q["dir_action"],["navigate"])
        self.assertNotEqual(q["destination"],parse_qs(urlsplit(changed).query)["destination"])
        self.assertNotIn("key",q)


def dispatch_fixture():
    now = datetime.now(timezone.utc)
    clock = [now]
    market = CommunityMarket(lambda: clock[0])
    payload = dict(request_id="redis-bridge-synthetic", airport="IAH", zone="Katy",
                   direction="TO_AIRPORT", pickup_at=(now+timedelta(hours=2)).isoformat(),
                   vehicle="SEDAN", seats=2, bags=2)
    ride = market.dispatch("POST","/requests",DEMO_ACTORS["rider-a"],payload)[1]
    return clock,market,market._requests[ride["id"]]


class RedisDispatchBridgeTests(unittest.TestCase):
    def test_dispatch_parity_local_lease_and_revocation(self):
        clock, market, ride = dispatch_fixture()
        now = clock[0]
        baseline = market._invitation_candidates(ride,1)
        class Client:
            calls = 0
            def eval(self, *args):
                self.calls += 1
                expires = int((now+timedelta(seconds=2)).timestamp()*1000)
                return [1,"driver-a",1,expires]
        client = Client()
        geo = RedisGeoPresence(client,scope="rg_test_bridge")
        consents = {"driver-a":DiscoveryConsent(geo.scope,1,now+timedelta(seconds=60))}
        snap = RedisDispatchProximity.prepare(geo,ride,now=now,
                      availability=market._availability,consents=consents)
        market._install_redis_dispatch_snapshot(snap)
        self.assertEqual(market._invitation_candidates(ride,1),baseline)
        self.assertEqual(market._dispatch_proximity_result["nearby_count"],1)
        self.assertEqual(client.calls,1)
        # A consent revocation between prefetch and dispatch drops the hint immediately.
        saved = consents.pop("driver-a")
        self.assertEqual(market._invitation_candidates(ride,1),baseline)
        self.assertEqual(market._dispatch_proximity_result["nearby_count"],0)
        consents["driver-a"] = saved
        market._availability["driver-a"]["version"] += 1
        self.assertEqual(market._invitation_candidates(ride,1),baseline)
        self.assertEqual(market._dispatch_proximity_result["nearby_count"],0)
        market._availability["driver-a"]["version"] -= 1
        # Exact Redis per-member lease takes precedence over bridge's 5s cap.
        clock[0] = now+timedelta(seconds=2)
        self.assertEqual(market._invitation_candidates(ride,1),baseline)
        self.assertEqual(market._dispatch_proximity_result["nearby_count"],0)
        clock[0] = now
        self.assertEqual(snap.partition({**ride,"id":"different"},now=now,
                     driver_ids=["driver-a"], availability=market._availability).near,())
        self.assertEqual(snap.partition({**ride,"zone":"Galveston"},now=now,
                     driver_ids=["driver-a"], availability=market._availability).near,())
        self.assertEqual(snap.partition({**ride,"version":ride["version"]+1},now=now,
                     driver_ids=["driver-a"], availability=market._availability).near,())
        for phase in ("ASSIGNED","IN_PROGRESS","COMPLETED","CANCELLED"):
            changed = {**ride,"status":phase}
            skipped = RedisDispatchProximity.prepare(geo,changed,now=now,
                      availability=market._availability,consents=consents)
            self.assertEqual(skipped.source,"REDIS_PHASE_SKIPPED")
            self.assertEqual(snap.partition(changed,now=now,driver_ids=["driver-a"],
                      availability=market._availability).near,())
        clock[0] = now+timedelta(seconds=5)
        self.assertEqual(market._invitation_candidates(ride,1),baseline)
        self.assertEqual(market._dispatch_proximity_result["source"],"REDIS_SNAPSHOT_STALE")
        self.assertEqual(client.calls,1)

    def test_cache_loss_and_authoritative_safety(self):
        clock,market,ride = dispatch_fixture()
        now=clock[0]
        baseline=market._invitation_candidates(ride,1)
        geo=RedisGeoPresence(None,scope="rg_test_bridge_down")
        self.assertEqual(len(baseline),2)
        snap=RedisDispatchProximity.prepare(geo,ride,now=now,
                  availability=market._availability,consents={})
        market._install_redis_dispatch_snapshot(snap)
        self.assertEqual(market._invitation_candidates(ride,1),baseline)
        self.assertEqual(market._dispatch_proximity_result["source"],"REDIS_UNAVAILABLE")
        class Client:
            def eval(self,*args):
                expires=int((now+timedelta(seconds=30)).timestamp()*1000)
                return [2,"driver-a",1,expires,"driver-b",1,expires]
        geo=RedisGeoPresence(Client(),scope="rg_test_bridge")
        consents={d:DiscoveryConsent(geo.scope,1,now+timedelta(seconds=60))
                  for d in ("driver-a","driver-b")}
        snap=RedisDispatchProximity.prepare(geo,ride,now=now,
                  availability=market._availability,consents=consents)
        market._install_redis_dispatch_snapshot(snap)
        market._profiles["driver-a"]["safety_hold"]=True
        market._rider_blocks["rider-a"]=[{"driver":"driver-b"}]
        self.assertEqual(market._invitation_candidates(ride,1),[])
        # Existing active assignment removes geographic discovery independently
        # of future booking availability or lagged cache/consent.
        market._requests["occupied"]={**ride,"id":"occupied","driver":"driver-a","status":"ASSIGNED"}
        market._invitation_candidates(ride,1)
        self.assertEqual(market._dispatch_proximity_result["nearby_count"],1)


@unittest.skipUnless(BIN or REQUIRED, "Dedicated local Redis-compatible test binary not configured")
class GeoServiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not BIN:
            raise RuntimeError("Real Redis tests required; configure local server binary")
        import redis
        cls.folder=tempfile.TemporaryDirectory(prefix="rg-geo-")
        cls.addClassCleanup(cls.folder.cleanup)
        with socket.socket() as listener:
            listener.bind(("127.0.0.1",0))
            port=listener.getsockname()[1]
        password=secrets.token_hex(32)
        # Loopback only, random password and private throwaway directory. Never
        # connect to a configured/shared/live server or persist Redis data.
        cls.server=subprocess.Popen([BIN,"--bind","127.0.0.1","--port",str(port),
            "--protected-mode","yes","--requirepass",password,"--save","",
            "--appendonly","no","--dir",cls.folder.name],
            stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        def stop():
            if cls.server.poll() is None:
                cls.server.terminate()
                try: cls.server.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    cls.server.kill(); cls.server.wait(timeout=5)
        cls.addClassCleanup(stop)
        cls.client=redis.Redis(host="127.0.0.1",port=port,password=password,
                               socket_timeout=2,socket_connect_timeout=2)
        cls.addClassCleanup(cls.client.close)
        for _ in range(100):
            if cls.server.poll() is not None:
                raise RuntimeError("Local Redis-compatible server exited")
            try:
                if cls.client.ping(): break
            except redis.RedisError:
                time.sleep(.04)
        else:
            raise RuntimeError("Local Redis-compatible server not ready")

    def setUp(self):
        self.geo=RedisGeoPresence(self.client,scope="rg_test_"+uuid4().hex)
        self.authority={}
        self.auth=lambda driver,version:self.authority.get(driver)==version

    def put(self,driver,version=1,**kw):
        self.authority[driver]=version
        row=observation(driver,self.geo.scope,**kw)
        return row,self.geo.update(row,version=version,authorize=self.auth)

    def nearby(self,limit=20,authorize=None):
        return self.geo.nearby(lat=29.76,lon=-95.37,radius_m=3000,limit=limit,
                               authorize=authorize or self.auth)

    def test_nearest_baseline_and_scope(self):
        rows=[]
        for driver,lat,lon in (("near",29.76,-95.37),("second",29.765,-95.37),
                               ("third",29.77,-95.37),("far",30.0,-95.37)):
            row,status=self.put(driver,lat=lat,lon=lon)
            self.assertEqual(status,"UPDATED"); rows.append(row)
        now=datetime.now(timezone.utc)
        baseline=CandidateIndex(rows,scope=self.geo.scope,now=now,enabled=False)
        expected=baseline.query(scope=self.geo.scope,lat=29.76,lon=-95.37,
            radius_m=3000,now=now,authorize=lambda name:name in self.authority)
        self.assertEqual(set(self.nearby().drivers),set(expected.drivers))
        self.assertEqual(self.nearby().drivers,("near","second","third"))
        self.assertEqual(self.nearby(limit=1).drivers,("near",))
        self.assertTrue(self.nearby(limit=1).truncated)
        foreign=RedisGeoPresence(self.client,scope="rg_test_"+uuid4().hex)
        isolated=foreign.nearby(lat=29.76,lon=-95.37,radius_m=3000,
            limit=10,authorize=lambda *_:True)
        self.assertEqual((isolated.drivers,isolated.source),((),"REDIS_UNAVAILABLE"))

    def test_optional_h3_grid_and_redis_discovery_are_independent(self):
        try:
            import h3
        except ImportError:
            if REQUIRED:
                self.fail("Install pinned h3 dependency for mandatory grid comparison")
            self.skipTest("Optional H3 comparison dependency absent")
        from backend.h3_dispatch_grid import H3DispatchGrid, DemandObservation
        rows = []
        for driver in ("grid-a","grid-b","grid-c"):
            obs,status = self.put(driver)
            self.assertEqual(status,"UPDATED")
            rows.append(obs)
        now=datetime.now(timezone.utc)
        demand=[DemandObservation(str(i),self.geo.scope,29.76,-95.37,
                                  now-timedelta(seconds=1)) for i in range(3)]
        args=dict(scope=self.geo.scope,now=now,window_start=now-timedelta(minutes=1),
                  window_end=now,authorize_supply=lambda d:self.auth(d,1),
                  authorize_request=lambda _:True)
        baseline=self.nearby()
        self.assertEqual(set(baseline.drivers),{"grid-a","grid-b","grid-c"})
        keys_before=set(self.client.scan_iter())
        data_before={k:self.client.dump(k) for k in keys_before}
        self.assertEqual(H3DispatchGrid.from_env({}).aggregate(rows,demand,**args).status,
                         "DISABLED")
        grid=H3DispatchGrid.from_env({"RIDEGURU_H3_ENABLED":"1"})
        result=grid.aggregate(rows,demand,**args)
        self.assertEqual(result.status,"H3_OK")
        parent=h3.cell_to_parent(h3.latlng_to_cell(29.76,-95.37,8),7)
        self.assertEqual([(x.cell,x.available_supply,x.request_count) for x in result.cells],
                         [(parent,3,3)])
        index=grid.proximity(rows,scope=self.geo.scope,now=now)
        hint=index.query(scope=self.geo.scope,now=now,lat=29.76,lon=-95.37,
                         radius_m=3000,authorize=args["authorize_supply"])
        self.assertEqual(hint.source,"H3")
        self.assertEqual(set(hint.drivers),set(baseline.drivers))
        # Grid functions don't touch Redis, even when enabled.
        self.assertEqual(set(self.client.scan_iter()),keys_before)
        self.assertEqual({k:self.client.dump(k) for k in keys_before},data_before)
        self.assertEqual(self.nearby().drivers,baseline.drivers)
        self.authority.pop("grid-a")
        result=grid.aggregate(rows,demand,**args)
        self.assertEqual([(x.available_supply,x.request_count) for x in result.cells],[(None,3)])
        self.assertEqual(set(self.nearby().drivers),{"grid-b","grid-c"})

    def test_paired_advisory_benchmark_smoke(self):
        try:
            import h3
        except ImportError:
            if REQUIRED:
                self.fail("Install pinned h3 dependency for mandatory benchmark smoke")
            self.skipTest("Optional H3 benchmark dependency absent")
        from backend.postgres_dispatch_presence import RADIUS_M
        from scripts.benchmark_h3_candidates import benchmark_advisory
        keys = set(self.client.scan_iter())
        for dispatch_radius, drivers, radii in ((False, 100, [1000, 2000, 5000]),
                                                  (True, 400, [RADIUS_M])):
            with self.subTest(dispatch_radius=dispatch_radius):
                result = benchmark_advisory(self.client, drivers=drivers, queries=30, seed=209,
                                            dispatch_radius=dispatch_radius)
                self.assertEqual(result["h3_version"], "4.3.1")
                self.assertEqual(result["query_radii_m"], radii)
                self.assertEqual(result["redis_eval_by_mode"], {"redis_only": 30, "redis_plus_h3": 30})
                self.assertEqual(result["advisory_changed_redis_results"], 0)
                self.assertEqual(result["h3_oracle_mismatches"], 0)
                self.assertGreaterEqual(result["redis_refresh_writes"], drivers)
                self.assertGreater(result["redis_namespace_peak_bytes"], 0)
                self.assertGreater(result["h3_index_peak_python_allocated_bytes"], 0)
                self.assertGreater(result["redis_matched_hints"], 0)
                if dispatch_radius:
                    self.assertGreater(result["redis_truncated_queries"], 0)
                self.assertTrue(set(self.client.scan_iter()) <= keys)

    def test_h3_and_redis_agree_on_interior_fixture(self):
        try:
            import h3
        except ImportError:
            if REQUIRED:
                self.fail("Install pinned h3 comparison dependency for mandatory tests")
            self.skipTest("Optional H3 comparison dependency absent")
        rows=[]
        for name,lat,lon in (("near",29.76,-95.37),("east",29.76,-95.35),
                             ("south",29.744,-95.37),("far",29.93,-95.37)):
            row,status=self.put(name,lat=lat,lon=lon)
            self.assertEqual(status,"UPDATED"); rows.append(row)
        now=datetime.now(timezone.utc)
        h3_index=CandidateIndex(rows,scope=self.geo.scope,now=now,enabled=True,adapter=h3)
        h3_result=h3_index.query(scope=self.geo.scope,lat=29.76,lon=-95.37,
            radius_m=3000,now=now,authorize=lambda name:name in self.authority)
        self.assertEqual(h3_result.source,"H3")
        self.assertEqual(set(h3_result.drivers),set(self.nearby().drivers))

    def test_atomic_assignment_races_delayed_location(self):
        self.put("racing",version=1,offset=-3)
        delayed=observation("racing",self.geo.scope,offset=-1)
        barrier=threading.Barrier(2)
        def update():
            barrier.wait(timeout=3)
            return self.geo.update(delayed,version=1,authorize=lambda *_:True)
        def assign():
            barrier.wait(timeout=3)
            return self.geo.remove("racing",version=2)
        with ThreadPoolExecutor(max_workers=2) as pool:
            a,b=pool.submit(update),pool.submit(assign)
            self.assertIn(a.result(timeout=5),("UPDATED","STALE"))
            self.assertEqual(b.result(timeout=5),"REMOVED")
        self.assertIsNone(self.client.zscore(self.geo.keys[0],"racing"))
        self.assertEqual(self.nearby(authorize=lambda *_:True).drivers,())

    def test_bound_capacity_and_watermark_cleanup(self):
        # Inject bounded synthetic metadata fixtures in this disposable Redis
        # namespace to exercise the real Lua limit and cleanup, no live data.
        now=int(time.time()*1000)
        ids={f"fixture_{i}":f"1:{now}:0" for i in range(10000)}
        self.client.hset(self.geo.keys[2],mapping=ids)
        self.client.zadd(self.geo.keys[3],{key:now+120000 for key in ids})
        self.assertEqual(self.put("extra")[1],"CAPACITY")
        self.client.zadd(self.geo.keys[3],{"fixture_0":now-1})
        self.assertEqual(self.put("extra")[1],"UPDATED")
        self.assertEqual(self.client.hlen(self.geo.keys[2]),10000)

    def test_out_of_order_revocation_and_reentry(self):
        first,status=self.put("driver",offset=-3)
        self.assertEqual(status,"UPDATED")
        self.assertEqual(self.geo.update(first,version=1,authorize=self.auth),"STALE")
        old=observation("driver",self.geo.scope,offset=-6)
        self.assertEqual(self.geo.update(old,version=1,authorize=self.auth),"STALE")
        # Assignment invalidates available presence. Delayed old event cannot
        # restore it, even if the cache still has the same availability epoch.
        self.assertEqual(self.geo.remove("driver",version=2),"REMOVED")
        self.assertEqual(self.geo.update(first,version=1,authorize=lambda *_:True),"STALE")
        self.assertEqual(self.geo.update(observation("driver",self.geo.scope),
            version=2,authorize=lambda *_:True),"STALE")
        self.assertEqual(self.nearby().drivers,())
        self.assertEqual(self.put("driver",version=3)[1],"UPDATED")
        self.assertEqual(self.geo.remove("driver",version=2),"STALE")
        self.assertEqual(self.nearby().drivers,("driver",))
        # Authority revoked before a cache cleanup: read fails closed immediately.
        self.authority.clear()
        self.assertEqual(self.nearby().drivers,())
        self.assertEqual(self.geo.update(observation("driver",self.geo.scope),
                                        version=3,authorize=self.auth),"NOT_AUTHORIZED")

    def test_real_expiry_and_bounded_watermark(self):
        _,status=self.put("expire",consent=.8)
        self.assertEqual(status,"UPDATED")
        self.assertEqual(self.nearby().drivers,("expire",))
        for key in self.geo.keys:
            self.assertGreater(self.client.pttl(key),0)
            self.assertLessEqual(self.client.pttl(key),300_000)
        time.sleep(.9)
        self.assertEqual(self.nearby().drivers,())
        self.assertIsNone(self.client.zscore(self.geo.keys[0],"expire"))
        self.assertIsNotNone(self.client.hget(self.geo.keys[2],"expire"))
        self.assertEqual(self.put("stale",offset=-70)[1],"EXPIRED")
        self.assertEqual(self.put("future",offset=30)[1],"EXPIRED")

    def test_authority_error_never_partial_and_restart_empty(self):
        self.put("first"); self.put("second",lat=29.761)
        def fail(driver,version):
            if driver=="second": raise RuntimeError("authority down")
            return True
        r=self.nearby(authorize=fail)
        self.assertEqual((r.drivers,r.source),((),"REDIS_UNAVAILABLE"))
        # Simulate eviction/cache restart in our private namespace only.
        self.client.delete(self.geo.keys[0])
        partially_evicted=self.nearby()
        self.assertEqual((partially_evicted.drivers,partially_evicted.source),
                         ((),"REDIS_UNAVAILABLE"))
        self.client.delete(*self.geo.keys)
        missing=self.nearby()
        self.assertEqual((missing.drivers,missing.source),((),"REDIS_UNAVAILABLE"))
        self.authority.clear()
        self.assertEqual(self.geo.update(observation("first",self.geo.scope),
            version=1,authorize=self.auth),"NOT_AUTHORIZED")

    def test_synthetic_workload_and_phase_operation_budget(self):
        start=time.perf_counter()
        before=self.client.info("commandstats").get("cmdstat_eval",{}).get("calls",0)
        for i in range(1000):
            lat=29.70+(i%40)*.004
            lon=-95.45+(i//40)*.004
            self.assertEqual(self.put("sim_"+str(i),lat=lat,lon=lon)[1],"UPDATED")
        samples=[]
        for i in range(2000):
            t=time.perf_counter()
            r=self.geo.nearby(lat=29.70+(i%40)*.004,lon=-95.45+(i%25)*.004,
                              radius_m=3000,limit=12,authorize=self.auth)
            samples.append((time.perf_counter()-t)*1000)
            self.assertEqual(r.source,"REDIS_GEO")
            self.assertLessEqual(len(r.drivers),12)
        after=self.client.info("commandstats").get("cmdstat_eval",{}).get("calls",0)
        self.assertEqual(after-before,3000)
        self.assertEqual(self.client.zcard(self.geo.keys[0]),1000)
        # Assignment/removal is one script, then no discovery/route polling
        # in the synthetic IN_PROGRESS policy (actual app wiring pending).
        self.authority.pop("sim_0")
        self.assertEqual(self.geo.remove("sim_0",version=2),"REMOVED")
        before_trip=self.client.info("commandstats").get("cmdstat_eval",{}).get("calls",0)
        policy=map_budget("IN_PROGRESS")
        for _ in range(30):
            if policy.discover: self.nearby()
            self.assertFalse(policy.route_refresh)
        after_trip=self.client.info("commandstats").get("cmdstat_eval",{}).get("calls",0)
        self.assertEqual(after_trip-before_trip,0)
        self.assertIsNone(self.client.zscore(self.geo.keys[0],"sim_0"))
        p95=sorted(samples)[int(len(samples)*.95)-1]
        print(f"\nSynthetic Redis workload: 1000 writes + 2000 sequential queries; "
              f"3000 EVAL calls, p95 query {p95:.3f} ms, elapsed {time.perf_counter()-start:.2f}s; "
              f"server used_memory={self.client.info('memory')['used_memory']} bytes; "
              "not concurrent end-to-end capacity.",flush=True)


    def test_real_service_dispatch_prefetch_and_phase_budget(self):
        clock,market,ride = dispatch_fixture()
        now=clock[0]
        lat,lon=POINTS["Katy"]
        row,status=self.put("driver-a",lat=lat,lon=lon,offset=-1,consent=20)
        self.assertEqual(status,"UPDATED")
        consents={"driver-a":DiscoveryConsent(self.geo.scope,1,now+timedelta(seconds=30))}
        baseline=market._invitation_candidates(ride,1)
        before=self.client.info("commandstats").get("cmdstat_eval",{}).get("calls",0)
        snap=RedisDispatchProximity.prepare(self.geo,ride,now=now,
                   availability=market._availability,consents=consents)
        self.assertEqual(len(snap.leases),1)
        self.assertEqual(snap.leases[0].driver,"driver-a")
        self.assertLessEqual(snap.leases[0].expires_ms,int(row.consent_until.timestamp()*1000))
        market._install_redis_dispatch_snapshot(snap)
        self.assertEqual(market._invitation_candidates(ride,1),baseline)
        self.assertEqual(market._dispatch_proximity_result["nearby_count"],1)
        consents.clear()
        self.assertEqual(market._invitation_candidates(ride,1),baseline)
        self.assertEqual(market._dispatch_proximity_result["nearby_count"],0)
        for phase in ("ASSIGNED","IN_PROGRESS","COMPLETED"):
            skip=RedisDispatchProximity.prepare(self.geo,{**ride,"status":phase},now=now,
                   availability=market._availability,consents=consents)
            self.assertEqual(skip.source,"REDIS_PHASE_SKIPPED")
        after=self.client.info("commandstats").get("cmdstat_eval",{}).get("calls",0)
        self.assertEqual(after-before,1)
