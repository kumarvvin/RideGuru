# SPDX-License-Identifier: AGPL-3.0-only
"""#243 map-first passenger app in Chromium on real PostgreSQL 16 and Redis 7.

The streets are the SYNTHETIC fixture (tests/map_fixture.py) built and served by the real pipeline:
vector tiles, glyphs, search, reverse lookup and road routing all come from this runtime's own
origin. Every other request is aborted and fails the test. Desktop and 390px.
"""
from http.client import HTTPConnection
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

import map_fixture
from backend.houston_map import dataset as map_dataset
from e2e_pg_admin_console import LAYOUTS, StaffConsoleBrowser


class PassengerMapBrowser(StaffConsoleBrowser):
    def map_env(self, folder):
        env = patch.dict(os.environ, {"RIDEGURU_MAP_DATA_DIR": folder})
        env.start()
        self.addCleanup(env.stop)
        map_dataset._current.update(folder=None, dataset=None, error=None)
        self.addCleanup(map_dataset._current.update, folder=None, dataset=None, error=None)

    def fixture_map(self):
        tmp = tempfile.mkdtemp(prefix="rg-map-")
        self.addCleanup(shutil.rmtree, tmp, True)
        map_fixture.dataset(tmp)
        self.map_env(os.path.join(tmp, "data"))

    def browse(self, p, host, layout):
        launch = {"executable_path": os.environ["RIDEGURU_TEST_CHROMIUM_BIN"]} \
            if os.environ.get("RIDEGURU_TEST_CHROMIUM_BIN") else {}
        browser = self._browser = p.chromium.launch(**launch)
        outside, errors = [], []
        context = browser.new_context(viewport=LAYOUTS[layout], service_workers="block")

        def local_only(route):
            u = urlsplit(route.request.url)
            if u.scheme == "http" and u.netloc == host:
                route.continue_()
            else:
                outside.append(route.request.url)
                route.abort()
        context.route("**/*", local_only)
        page = context.new_page()
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("response", lambda r: r.status >= 400 and errors.append(f"HTTP {r.status} {r.url}"))
        page.on("requestfailed", lambda r: "ERR_ABORTED" not in (r.failure or "") and errors.append(f"FAILED {r.url} {r.failure}"))
        page.on("console", lambda m: m.type == "error" and errors.append("console: " + m.text))
        return page, outside, errors

    def shot(self, page, name):
        shots = os.environ.get("RIDEGURU_E2E_SHOTS")
        width = page.evaluate("[document.documentElement.scrollWidth, window.innerWidth]")
        self.assertLessEqual(width[0], width[1], name + ": horizontal overflow")
        if shots:
            Path(shots).mkdir(parents=True, exist_ok=True)
            page.wait_for_timeout(600)
            page.screenshot(path=f"{shots}/{name}.png")

    def sign_in_passenger(self, page, origin, pw):
        page.goto(origin + "/app")
        page.select_option("#username", "rider_one")
        page.fill("#password", pw["rider_one"])
        page.click("#login button")
        from playwright.sync_api import expect
        expect(page.locator("#identity")).to_have_text("rider_one · passenger")
        self.assertTrue(page.evaluate("localStorage.length === 0 && sessionStorage.length === 0"))

    def test_search_pins_route_and_nearby_cars(self):
        from playwright.sync_api import sync_playwright, expect
        self.fixture_map()
        runtime, host, port, pw = self.runtime()
        origin = "http://" + host
        with sync_playwright() as p:
            for layout in ("desktop", "mobile"):
                with self.subTest(layout=layout):
                    page, outside, errors = self.browse(p, host, layout)
                    self.sign_in_passenger(page, origin, pw)
                    expect(page.locator("body")).to_have_attribute("data-map", "ready", timeout=15000)
                    expect(page.locator("#nearby-text")).to_have_text("Choose a pickup to see cars online nearby.")
                    self.shot(page, f"{layout}-map-01-where-to")
                    # Pickup by search, with the keyboard.
                    page.fill("#from-q", "fixture term")
                    expect(page.locator("#results li").first).to_contain_text("Fixture Terminal A")
                    self.shot(page, f"{layout}-map-02-search")
                    page.press("#from-q", "Enter")
                    expect(page.locator("#from-meta")).to_contain_text("IAH area")
                    # No driver has gone online on this new runtime: presence is unknown, and is not shown as zero.
                    expect(page.locator("#nearby-text")).to_have_text("Nearby cars unavailable right now.")
                    # Drop-off by street address.
                    page.fill("#to-q", "120 fixture west street 4")
                    expect(page.locator("#results li").first).to_contain_text("120 Fixture West Street 4")
                    page.locator("#results li").first.dispatch_event("mousedown")
                    expect(page.locator("#to-meta")).to_contain_text("Katy area")
                    expect(page.locator("#trip-distance")).to_have_text("33 mi")
                    expect(page.locator("#trip-basis")).to_contain_text("no live traffic")
                    expect(page.locator("#request")).to_be_enabled()
                    expect(page.locator("[data-marker=pickup]")).to_have_count(1)
                    expect(page.locator("[data-marker=dropoff]")).to_have_count(1)
                    self.shot(page, f"{layout}-map-03-route")
                    # Map pin: move the drop-off with the map centre (the keyboard alternative to dragging).
                    page.click("#to-pin")
                    expect(page.locator("#pin-help")).to_be_visible()
                    page.click("#use-centre")
                    expect(page.locator("#to-meta")).not_to_contain_text("Katy area")
                    self.assertEqual(outside, [])
                    self.assertEqual(errors, [])
                    self._browser.close()

    def test_no_map_data_is_an_honest_unavailable_state(self):
        from playwright.sync_api import sync_playwright, expect
        self.map_env("")
        runtime, host, port, pw = self.runtime()
        origin = "http://" + host
        with sync_playwright() as p:
            for layout in ("desktop", "mobile"):
                with self.subTest(layout=layout):
                    page, outside, errors = self.browse(p, host, layout)
                    self.sign_in_passenger(page, origin, pw)
                    expect(page.locator("body")).to_have_attribute("data-map", "unavailable")
                    expect(page.locator("#map-off-reason")).to_contain_text("No street map data is installed")
                    expect(page.locator("#area-fallback")).to_be_visible()
                    expect(page.locator("#where")).to_be_hidden()
                    expect(page.locator(".maplibregl-canvas")).to_have_count(0)     # no streets drawn at all
                    page.select_option("#pickup", "IAH")
                    page.select_option("#dropoff", "Katy")
                    page.fill("#delay", "20")
                    page.click("#request")
                    expect(page.locator("#ride-status")).to_have_attribute("data-status", "REQUESTED")
                    expect(page.locator("#ride-from")).to_have_text("IAH (service area)")
                    self.shot(page, f"{layout}-map-04-unavailable")
                    self.assertEqual(outside, [])
                    self.assertEqual(errors, [])
                    self._browser.close()


    def test_map_files_are_same_origin_and_bounded(self):
        self.fixture_map()
        runtime, host, port, pw = self.runtime()

        def get(path):
            conn = HTTPConnection("127.0.0.1", port, timeout=5)
            try:
                conn.request("GET", path, headers={"Host": host})
                r = conn.getresponse()
                return r.status, dict(r.getheaders()), r.read()
            finally:
                conn.close()
        x, y = map(int, __import__("backend.houston_map.tiles", fromlist=["x"]).lonlat_to_tile(
            map_fixture.IAH[1], map_fixture.IAH[0], 14))
        status, headers, body = get(f"/map/tiles/14/{x}/{y}.mvt")
        self.assertEqual((status, headers["Content-Type"]), (200, "application/vnd.mapbox-vector-tile"))
        self.assertGreater(len(body), 100)
        self.assertEqual(headers["Cross-Origin-Resource-Policy"], "same-origin")
        status, _, body = get("/map/tiles/14/0/0.mvt")                         # outside the dataset: empty
        self.assertEqual((status, body), (204, b""))
        self.assertEqual(get("/map/tiles/17/0/0.mvt")[0], 404)                      # outside the tile grid
        self.assertEqual(get("/map/tiles/9/512/0.mvt")[0], 404)
        self.assertEqual(get("/map/fonts/Inter-Regular/0-255.pbf")[0], 200)
        status, headers, _ = get("/vendor/maplibre-gl/maplibre-gl-worker.mjs?v=6.23.1")
        self.assertEqual(status, 200)
        self.assertTrue(headers["Content-Security-Policy"].startswith("default-src 'none'"))
        for path in ("/map/fonts/Other/0-255.pbf", "/map/fonts/Inter-Regular/512-767.pbf", "/map/tiles/14/1/2.png",
                     "/map/tiles/../../backend/x.mvt", "/map/fonts/..%2F..%2Fbackend/0-255.pbf", "/map/streets.geojson.bak"):
            self.assertIn(get(path)[0], (400, 403, 404), path)
        for path in ("/vendor/maplibre-gl/maplibre-gl-worker.mjs?v=1", "/map/tiles/14/1/2.mvt?x=1", "/app?q=1"):
            self.assertEqual(get(path)[0], 400, path)
        self.map_env("")
        self.assertEqual(get(f"/map/tiles/14/{x}/{y}.mvt")[0], 503)                  # no data: unavailable, no tile


def load_tests(loader, tests, pattern):
    return unittest.TestSuite(PassengerMapBrowser(n) for n in (
        "test_map_files_are_same_origin_and_bounded", "test_search_pins_route_and_nearby_cars", "test_no_map_data_is_an_honest_unavailable_state"))


if __name__ == "__main__":
    unittest.main()
