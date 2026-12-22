# SPDX-License-Identifier: AGPL-3.0-only
"""Place search through our server (backend/geocoding.py) and road distance (backend/road_routing.py).

Every provider here is a fake HTTP server on 127.0.0.1: no request leaves the
machine. Addresses are made up ("Example Pine Court" does not exist) or public
places; no home addresses.
"""
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

from backend import geocoding, places_geo, road_routing
from backend.app import Problem
from backend.community_market import DEMO_ACTORS, CommunityMarket

ROOT = Path(__file__).resolve().parents[1]
STREET = "Example Pine Court"               # fictional
QUERY = "12345 Example Pine Court, Katy"    # house number only the full-address provider knows
KATY_MALL = {"lat": 29.7714, "lon": -95.8113, "label": "Katy Mills"}
IAH = {"lat": 29.9844, "lon": -95.3414, "label": "Bush Intercontinental Terminal D"}


class FakeProviders(BaseHTTPRequestHandler):
    """Photon at /api/ and /reverse, Nominatim at /nominatim/search and /nominatim/reverse, OSRM at /route/v1/driving/.

    server.mode[name] is "ok", "down" (HTTP 500), "junk" (not JSON) or "noroute" (OSRM only).
    server.calls lists (name, query) for every request.
    """

    def log_message(self, *args):
        pass

    def do_GET(self):
        url = urlsplit(self.path)
        args = {k: v[0] for k, v in parse_qs(url.query).items()}
        name = {"/api/": "photon", "/reverse": "photon_reverse", "/nominatim/search": "nominatim",
                "/nominatim/reverse": "nominatim_reverse"}.get(url.path)
        if url.path.startswith("/route/v1/driving/"):
            name = "osrm"
        self.server.calls.append((name, args))
        self.server.paths.append(url.path)
        mode = self.server.mode.get(name, "ok")
        if mode == "down" or name is None:
            self.send_response(500)
            self.end_headers()
            return
        if mode == "junk":
            body = b"<html>busy</html>"
        else:
            body = json.dumps(self.answer(name, args, mode)).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def answer(self, name, args, mode):
        if name == "photon":
            # Photon finds the street but not the house number (the problem that started this).
            return {"features": [{"geometry": {"coordinates": [-95.8001, 29.7802]},
                                  "properties": {"street": STREET, "city": "Katy", "state": "Texas", "postcode": "77494"}},
                                 {"geometry": {"coordinates": [-95.8113, 29.7714]},
                                  "properties": {"name": "Katy Mills", "street": "Katy Mills Circle", "housenumber": "5000",
                                                 "city": "Katy", "state": "Texas"}}]}
        if name == "photon_reverse":
            return {"features": [{"geometry": {"coordinates": [-95.3698, 29.7604]},
                                  "properties": {"name": "Discovery Green", "street": "McKinney Street", "city": "Houston",
                                                 "state": "Texas"}}]}
        if name == "nominatim":
            return {"features": [{"geometry": {"coordinates": [-95.80012, 29.78034]},
                                  "properties": {"name": "", "address": {"house_number": "12345", "road": STREET, "town": "Katy",
                                                                         "state": "Texas", "postcode": "77494"}}}]}
        if name == "nominatim_reverse":
            return {"features": []}
        if mode == "noroute":
            return {"code": "NoRoute", "routes": []}
        # 75 km and 50 minutes of driving.
        return {"code": "Ok", "routes": [{"distance": 75000.0, "duration": 3000.0}]}


class Fakes:
    def __enter__(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeProviders)
        self.server.calls, self.server.paths, self.server.mode = [], [], {}
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.server.server_port}"

    def asked(self, name):
        return [args for n, args in self.server.calls if n == name]

    def env(self, **more):
        return {"RIDEGURU_PHOTON_URL": self.url, "RIDEGURU_NOMINATIM_URL": self.url + "/nominatim", **more}


def reset():
    geocoding._cache.clear()
    geocoding._clients.clear()
    road_routing._cache.clear()


class GeoTestCase(unittest.TestCase):
    def setUp(self):
        reset()
        self.fakes = Fakes().__enter__()
        self.addCleanup(self.fakes.__exit__)
        clean = {k: v for k, v in os.environ.items() if not k.startswith("RIDEGURU_") and k != "AERO_PILOT_OSRM_PORT"}
        patcher = mock.patch.dict(os.environ, {**clean, **self.fakes.env()}, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(reset)

    def search(self, q=QUERY, client="rider-device"):
        return geocoding.handle("/geo/api/?" + urllib.parse.urlencode({"q": q}), client)


class PlaceSearch(GeoTestCase):
    def test_house_number_found_by_the_nominatim_fallback(self):
        status, body = self.search()
        self.assertEqual(status, 200)
        first = body["features"][0]
        self.assertEqual(first["properties"]["housenumber"], "12345")
        self.assertEqual(first["properties"]["street"], STREET)
        self.assertEqual(first["properties"]["city"], "Katy")
        self.assertEqual(first["properties"]["state"], "TX")
        self.assertEqual(first["properties"]["source"], "nominatim")
        self.assertEqual(first["geometry"], {"type": "Point", "coordinates": [-95.80012, 29.78034]})
        # Photon was asked first, with the Houston bias; then Nominatim, limited to the Houston box.
        self.assertEqual([n for n, _ in self.fakes.server.calls], ["photon", "nominatim"])
        photon = self.fakes.asked("photon")[0]
        self.assertEqual((photon["lat"], photon["lon"]), ("29.76", "-95.37"))
        nominatim = self.fakes.asked("nominatim")[0]
        self.assertEqual((nominatim["bounded"], nominatim["countrycodes"]), ("1", "us"))
        # Photon's street-only answer is still offered after the exact match.
        self.assertIn(STREET, [f["properties"].get("street") for f in body["features"][1:]])

    def test_a_house_missing_from_map_data_is_offered_on_its_street(self):
        # Neither provider knows 67890, but the street is known: the rider can still pick their house.
        status, body = self.search("67890 Example Pine Court, Katy")
        self.assertEqual(status, 200)
        first = body["features"][0]["properties"]
        self.assertEqual((first["housenumber"], first["street"], first["approximate"]), ("67890", STREET, True))
        self.assertEqual(body["features"][0]["geometry"]["coordinates"], [-95.8001, 29.7802])
        # An exact match is never marked approximate.
        self.assertNotIn("approximate", self.search()[1]["features"][0]["properties"])

    def test_no_approximate_house_on_a_street_the_rider_did_not_type(self):
        features = self.search("67890 Nowhere Road, Katy")[1]["features"]
        self.assertFalse([f for f in features if f["properties"].get("approximate")])

    def test_nominatim_is_not_asked_when_it_cannot_help(self):
        # No house number typed: a search-as-you-type provider is enough.
        self.assertEqual(self.search("Katy Mills")[0], 200)
        # Photon already has the house number.
        self.assertEqual(self.search("5000 Katy Mills Circle")[1]["features"][0]["properties"]["housenumber"], "5000")
        self.assertEqual(self.fakes.asked("nominatim"), [])

    def test_nominatim_alone_still_searches(self):
        os.environ["RIDEGURU_GEOCODERS"] = "nominatim"
        status, body = self.search("Katy Mills")
        self.assertEqual(status, 200)
        self.assertEqual([n for n, _ in self.fakes.server.calls], ["nominatim"])

    def test_every_provider_down_is_a_502(self):
        self.fakes.server.mode.update(photon="down", nominatim="down")
        status, body = self.search()
        self.assertEqual(status, 502)
        self.assertIn("busy", body["error"])

    def test_photon_down_without_a_house_number_is_a_502_not_an_empty_list(self):
        # Nominatim is skipped (no house number), so Photon was the only provider asked.
        self.fakes.server.mode["photon"] = "down"
        self.assertEqual(self.search("Katy Mills")[0], 502)

    def test_a_junk_answer_counts_as_a_failure(self):
        self.fakes.server.mode.update(photon="junk", nominatim="junk")
        self.assertEqual(self.search()[0], 502)

    def test_photon_down_nominatim_still_finds_the_house(self):
        self.fakes.server.mode["photon"] = "down"
        status, body = self.search()
        self.assertEqual(status, 200)
        self.assertEqual(body["features"][0]["properties"]["housenumber"], "12345")

    def test_repeat_searches_come_from_the_cache(self):
        self.search()
        asked = len(self.fakes.server.calls)
        status, body = self.search("  12345   example pine court, KATY ")
        self.assertEqual(status, 200)
        self.assertEqual(body["features"][0]["properties"]["housenumber"], "12345")
        self.assertEqual(len(self.fakes.server.calls), asked, "no provider asked again")

    def test_cache_forgets_after_a_day(self):
        self.search()
        asked = len(self.fakes.server.calls)
        later = time.monotonic() + geocoding.CACHE_SECONDS + 1
        with mock.patch.object(geocoding.time, "monotonic", return_value=later):
            self.search()
        self.assertGreater(len(self.fakes.server.calls), asked)

    def test_a_failed_search_is_not_cached(self):
        self.fakes.server.mode["photon"] = "down"
        self.assertEqual(self.search("Katy Mills")[0], 502)
        self.fakes.server.mode["photon"] = "ok"
        status, body = self.search("Katy Mills")
        self.assertEqual(status, 200)
        self.assertTrue(body["features"])

    def test_a_partly_failed_search_is_not_cached(self):
        # Photon down, Nominatim found the house: answer now, but ask Photon again next time.
        self.fakes.server.mode["photon"] = "down"
        self.assertEqual(self.search()[0], 200)
        self.fakes.server.mode["photon"] = "ok"
        self.search()
        self.assertEqual(len(self.fakes.asked("photon")), 2)

    def test_cache_is_bounded(self):
        with mock.patch.object(geocoding, "CACHE_SIZE", 3):
            for street in ("Alpha", "Bravo", "Charlie", "Delta", "Echo"):
                self.search(f"{street} Example Street")
            self.assertEqual(len(geocoding._cache), 3)

    def test_each_device_is_rate_limited(self):
        for _ in range(geocoding.CLIENT_BURST):
            self.assertEqual(self.search(client="busy-device")[0], 200)
        status, body = self.search(client="busy-device")
        self.assertEqual(status, 429)
        self.assertIn("Too many", body["error"])
        # Another device is not affected, and the first is let back in after a minute.
        self.assertEqual(self.search(client="other-device")[0], 200)
        later = time.monotonic() + 61
        with mock.patch.object(geocoding.time, "monotonic", return_value=later):
            self.assertEqual(self.search(client="busy-device")[0], 200)

    def test_short_or_empty_searches_ask_nobody(self):
        for q in ("", "ab", "   "):
            self.assertEqual(self.search(q), (200, {"type": "FeatureCollection", "features": []}))
        self.assertEqual(self.fakes.server.calls, [])

    def test_long_searches_are_cut_to_120_characters(self):
        self.search("Example " * 40)
        self.assertLessEqual(len(self.fakes.asked("photon")[0]["q"]), 120)

    def test_reverse(self):
        status, body = geocoding.handle("/geo/reverse?lat=29.7604&lon=-95.3698", "rider-device")
        self.assertEqual(status, 200)
        self.assertEqual(len(body["features"]), 1)
        self.assertEqual(body["features"][0]["properties"]["name"], "Discovery Green")
        self.assertEqual(geocoding.handle("/geo/reverse?lat=x&lon=1", "rider-device")[0], 400)
        self.assertEqual(geocoding.handle("/geo/reverse?lat=95&lon=1", "rider-device")[0], 400)
        self.assertEqual(geocoding.handle("/geo/reverse", "rider-device")[0], 400)

    def test_reverse_with_every_provider_down_is_a_502(self):
        self.fakes.server.mode.update(photon_reverse="down", nominatim_reverse="down")
        self.assertEqual(geocoding.handle("/geo/reverse?lat=29.76&lon=-95.37", "rider-device")[0], 502)

    def test_unknown_geo_path_is_404(self):
        self.assertEqual(geocoding.handle("/geo/elsewhere", "rider-device")[0], 404)

    def test_keyed_providers_are_skipped_without_a_key(self):
        os.environ["RIDEGURU_GEOCODERS"] = "tomtom, here, photon, nominatim, madeup"
        self.assertEqual(geocoding.providers(), ["photon", "nominatim"])
        os.environ["RIDEGURU_TOMTOM_KEY"] = "test-not-a-key"
        self.assertEqual(geocoding.providers(), ["tomtom", "photon", "nominatim"])
        os.environ["RIDEGURU_GEOCODERS"] = "madeup"
        self.assertEqual(geocoding.providers(), ["photon"])

    def test_keyed_provider_answers_are_reshaped(self):
        tomtom = {"results": [{"position": {"lat": 29.78, "lon": -95.80},
                               "address": {"streetNumber": "12345", "streetName": STREET, "municipality": "Katy",
                                           "countrySubdivision": "TX", "postalCode": "77494"}}]}
        here = {"items": [{"resultType": "houseNumber", "title": "x", "position": {"lat": 29.78, "lng": -95.80},
                           "address": {"houseNumber": "12345", "street": STREET, "city": "Katy", "stateCode": "TX"}}]}
        os.environ.update(RIDEGURU_TOMTOM_KEY="test-not-a-key", RIDEGURU_HERE_KEY="test-not-a-key")
        for fn, data in ((geocoding._tomtom, tomtom), (geocoding._here, here)):
            with mock.patch.object(geocoding, "_get_json", return_value=data) as get:
                f = fn(q=QUERY)[0]
            self.assertEqual((f["properties"]["housenumber"], f["properties"]["street"], f["properties"]["state"]),
                             ("12345", STREET, "TX"))
            self.assertEqual(f["geometry"]["coordinates"], [-95.8, 29.78])
            self.assertIn("test-not-a-key", get.call_args[0][0])   # the key goes to the provider only
        self.assertNotIn("test-not-a-key", json.dumps(f))

    def test_public_nominatim_is_asked_at_most_once_a_second(self):
        os.environ["RIDEGURU_NOMINATIM_URL"] = "https://nominatim.openstreetmap.org"
        sleeps = []
        geocoding._nominatim_last[0] = time.monotonic()
        with mock.patch.object(geocoding, "_get_json", return_value={"features": []}), \
                mock.patch.object(geocoding.time, "sleep", side_effect=sleeps.append):
            geocoding._nominatim(q=QUERY)
        self.assertEqual(len(sleeps), 1)
        self.assertGreater(sleeps[0], 1.0)


class RoadDistance(GeoTestCase):
    def quote(self):
        market = CommunityMarket(lambda: datetime(2026, 12, 19, 12, tzinfo=timezone.utc))
        return market.dispatch("POST", "/quotes", DEMO_ACTORS["rider-a"],
                               {"pickup": KATY_MALL, "dropoff": IAH, "pickup_at": None})[1]

    def test_no_route_planner_means_straight_line(self):
        self.assertIsNone(road_routing.osrm_url())
        self.assertIsNone(road_routing.road(KATY_MALL, IAH))
        q = self.quote()
        self.assertEqual(q["distance_source"], "STRAIGHT_LINE")
        self.assertIn("straight-line", q["notice"])
        self.assertEqual(self.fakes.asked("osrm"), [])

    def test_katy_to_iah_by_road(self):
        os.environ["RIDEGURU_OSRM_URL"] = self.fakes.url + "/"
        straight = places_geo.miles_between((KATY_MALL["lat"], KATY_MALL["lon"]), (IAH["lat"], IAH["lon"]))
        self.assertEqual(road_routing.road(KATY_MALL, IAH), (467, 55))   # 75 km = 46.6 mi; 50 min + 5 to get going
        q = self.quote()
        self.assertEqual(q["distance_source"], "ROAD")
        self.assertEqual((q["distance_miles10"], q["duration_min"]), (467, 55))
        self.assertGreater(q["distance_miles10"], straight * 10)
        self.assertIn("road route", q["notice"])
        self.assertEqual(len(self.fakes.asked("osrm")), 1, "the quote reused the cached route")
        # OSRM takes lon,lat order.
        self.assertEqual(self.fakes.server.paths[0], "/route/v1/driving/-95.8113,29.7714;-95.3414,29.9844")

    def test_pilot_osrm_port_also_works(self):
        os.environ["AERO_PILOT_OSRM_PORT"] = str(self.fakes.server.server_port)
        self.assertEqual(self.quote()["distance_source"], "ROAD")
        os.environ["AERO_PILOT_OSRM_PORT"] = "not-a-port"
        road_routing._cache.clear()
        self.assertEqual(self.quote()["distance_source"], "STRAIGHT_LINE")

    def test_route_planner_trouble_falls_back_to_straight_line(self):
        os.environ["RIDEGURU_OSRM_URL"] = self.fakes.url
        for mode in ("down", "junk", "noroute"):
            with self.subTest(mode=mode):
                road_routing._cache.clear()
                self.fakes.server.mode["osrm"] = mode
                self.assertEqual(self.quote()["distance_source"], "STRAIGHT_LINE")
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            closed = s.getsockname()[1]
        os.environ["RIDEGURU_OSRM_URL"] = f"http://127.0.0.1:{closed}"
        self.assertEqual(self.quote()["distance_source"], "STRAIGHT_LINE")

    def test_a_failure_is_not_cached(self):
        os.environ["RIDEGURU_OSRM_URL"] = self.fakes.url
        self.fakes.server.mode["osrm"] = "down"
        self.assertIsNone(road_routing.road(KATY_MALL, IAH))
        self.fakes.server.mode["osrm"] = "ok"
        self.assertIsNotNone(road_routing.road(KATY_MALL, IAH))

    def test_too_close_is_still_refused(self):
        os.environ["RIDEGURU_OSRM_URL"] = self.fakes.url
        with self.assertRaises(Problem):
            places_geo.route_estimate(KATY_MALL, dict(KATY_MALL, lat=KATY_MALL["lat"] + 0.0001))
        self.assertEqual(self.fakes.asked("osrm"), [])


class BothServersAnswerPlaceSearch(unittest.TestCase):
    """community_local.py and pilot_local.py both start and answer GET /geo/api/ (the pilot import was missing)."""

    def test_both_servers(self):
        with Fakes() as fakes, tempfile.TemporaryDirectory() as tmp:
            for script, port_var, db_var in (("community_local.py", "AERO_COMMUNITY_PORT", "AERO_COMMUNITY_DB"),
                                             ("pilot_local.py", "AERO_PILOT_PORT", "AERO_PILOT_DB")):
                with self.subTest(script=script):
                    with socket.socket() as s:
                        s.bind(("127.0.0.1", 0))
                        port = s.getsockname()[1]
                    env = {k: v for k, v in os.environ.items() if not k.startswith("RIDEGURU_")}
                    env.update(fakes.env(), AERO_COMMUNITY_TICK_SECONDS="0",
                               **{port_var: str(port), db_var: str(Path(tmp) / (script + ".sqlite3"))})
                    proc = subprocess.Popen([sys.executable, script], cwd=ROOT, env=env,
                                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
                    try:
                        body = None
                        for _ in range(50):
                            try:
                                url = f"http://127.0.0.1:{port}/geo/api/?" + urllib.parse.urlencode({"q": QUERY})
                                with urllib.request.urlopen(url, timeout=5) as res:
                                    body = json.loads(res.read())
                                break
                            except HTTPError:
                                raise
                            except OSError:
                                if proc.poll() is not None:
                                    self.fail(script + " exited: " + proc.stderr.read().decode()[-500:])
                                time.sleep(0.1)
                        self.assertIsNotNone(body, script + " did not start")
                        self.assertEqual(body["features"][0]["properties"]["housenumber"], "12345")
                        with self.assertRaises(HTTPError) as bad:
                            urllib.request.urlopen(f"http://127.0.0.1:{port}/geo/reverse?lat=x&lon=1", timeout=5)
                        self.assertEqual(bad.exception.code, 400)
                    finally:
                        proc.terminate()
                        proc.wait(timeout=5)
                        proc.stderr.close()


if __name__ == "__main__":
    unittest.main()
