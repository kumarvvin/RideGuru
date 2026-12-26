# SPDX-License-Identifier: AGPL-3.0-only
"""#243 map-first passenger app on the REAL Houston OpenStreetMap dataset (opt-in).

Runs only when RIDEGURU_REAL_MAP_DATA_DIR names a dataset built by scripts/build_houston_map.py from
a Geofabrik Texas extract; the dataset itself is never committed. Real PostgreSQL 16, Redis 7 and
Chromium, every request same-origin. Public places only (airport terminals and public street
addresses from OpenStreetMap). The one car is this test's synthetic driver; no traffic is claimed.
"""
import os
import re
import time
import unittest

from backend import postgres_protected_preview as preview_module
from e2e_pg_passenger_map import PassengerMapBrowser
from e2e_pg_admin_console import LAYOUTS

REAL = os.environ.get("RIDEGURU_REAL_MAP_DATA_DIR", "")

# (name, pickup query, pickup title, its area, drop-off query, drop-off title, its area, plausible miles)
JOURNEYS = (
    ("iah-katy", "bush iah terminal c", "Bush IAH Terminal C", "IAH",
     "25115 katy freeway", "Comfort Suites at Katy Mills", "Katy", (38, 55)),
    ("hou-downtown", "hobby arrivals", "William P. Hobby Arrivals Passenger Pick-up", "HOU",
     "1000 main street", "1000 Main", "Downtown", (8, 15)),
    ("downtown-iah", "1000 main street", "1000 Main", "Downtown",
     "george bush intercontinental airport", "George Bush Intercontinental Airport - Houston", "IAH", (18, 28)),
    ("address-address", "5009 north main", "5009 North Main Street", "Downtown",
     "11070 katy freeway", "11070 Katy Freeway", "West Houston", (10, 20)),
)


@unittest.skipUnless(REAL, "set RIDEGURU_REAL_MAP_DATA_DIR to a built Houston dataset")
class RealHoustonMap(PassengerMapBrowser):
    def pick(self, page, field, query, title, timings, label):
        from playwright.sync_api import expect
        t = time.monotonic()
        page.fill(f"#{field}-q", query)
        hit = page.locator("#results li").filter(has=page.locator(".t", has_text=re.compile("^" + re.escape(title) + "$"))).first
        expect(hit).to_be_visible(timeout=20000)
        timings[label + " search s"] = round(time.monotonic() - t, 1)
        hit.dispatch_event("mousedown")

    def test_real_houston_journeys(self):
        from playwright.sync_api import sync_playwright, expect
        self.map_env(REAL)
        started = time.monotonic()
        runtime, host, port, pw = self.runtime()
        origin = "http://" + host
        # Measured, then waited for: on a cold server the city-wide tiles (z9-z12) are still being cut.
        self.assertTrue(preview_module.map_warm.wait(900), "map warm-up did not finish")
        timings = {"warm-up s": round(time.monotonic() - started, 1)}
        with sync_playwright() as p:
            for layout in ("desktop", "mobile"):
                with self.subTest(layout=layout):
                    page, outside, errors = self.browse(p, host, layout)
                    driver = self._browser.new_context(viewport=LAYOUTS[layout], service_workers="block").new_page()
                    driver.goto(origin + "/driver")
                    driver.select_option("#username", "driver_one")
                    driver.fill("#password", pw["driver_one"])
                    driver.click("button[type=submit]")
                    expect(driver.locator("#app")).to_have_attribute("data-ready", "true")
                    started = time.monotonic()
                    self.sign_in_passenger(page, origin, pw)
                    expect(page.locator("body")).to_have_attribute("data-map", "ready", timeout=30000)
                    page.wait_for_function("() => document.querySelector('#map').dataset.map === 'ready'")
                    timings[layout + " map ready s"] = round(time.monotonic() - started, 1)
                    page.wait_for_selector("#map[data-idle='1']", timeout=30000)
                    self.shot(page, f"real-{layout}-00-houston")
                    for name, fq, ft, fa, tq, tt, ta, (low, high) in JOURNEYS:
                        if name == "iah-katy":
                            driver.select_option("#location", "IAH")
                            if driver.locator("#go-online").is_visible():
                                driver.click("#go-online")
                            expect(driver.locator("#online-pill")).to_have_text("Online")
                        page.fill("#to-q", "")                   # a new trip: clear the last drop-off first
                        self.pick(page, "from", fq, ft, timings, f"{layout} {name} pickup")
                        expect(page.locator("#from-meta")).to_contain_text(f"{fa} area")
                        t = time.monotonic()
                        self.pick(page, "to", tq, tt, timings, f"{layout} {name} drop-off")
                        expect(page.locator("#to-meta")).to_contain_text(f"{ta} area")
                        try:
                            expect(page.locator("#trip-distance")).to_have_text(re.compile(r"^\d+ mi$"), timeout=15000)
                        except AssertionError:
                            self.fail(f"{name}: " + str(page.evaluate(
                                "['toast','trip-basis','from-meta','to-meta'].map(i => document.getElementById(i).textContent)")))
                        timings[f"{layout} {name} route s"] = round(time.monotonic() - t, 1)
                        miles = int(page.locator("#trip-distance").inner_text().split()[0])
                        self.assertTrue(low <= miles <= high, f"{name}: {miles} mi " + str(page.evaluate(
                            "['from-q','to-q','from-meta','to-meta'].map(i => document.getElementById(i).value ?? document.getElementById(i).textContent)")))
                        expect(page.locator("#trip-basis")).to_contain_text("no live traffic")
                        expect(page.locator("[data-marker=pickup]")).to_have_count(1)
                        expect(page.locator("[data-marker=dropoff]")).to_have_count(1)
                        # The drawn line is the server's road route: many points, ends at both pins.
                        self.assertGreater(int(page.locator("#map").get_attribute("data-route-points") or 0), 30, name)
                        if fa == "IAH":
                            expect(page.locator("#nearby-text")).to_have_text("1 car online near your pickup")
                            expect(page.locator("#nearby-eta")).to_contain_text("from the IAH area centre")
                        elif fa == "HOU":                        # the car is at IAH, over 30 km away
                            expect(page.locator("#nearby-text")).not_to_contain_text("1 car")
                        page.wait_for_timeout(300)
                        page.wait_for_selector("#map[data-idle='1']", timeout=30000)
                        self.shot(page, f"real-{layout}-{name}")
                    self.assertEqual(outside, [])
                    self.assertEqual(errors, [])
                    self._browser.close()
        print("timings", timings)


def load_tests(loader, tests, pattern):
    return unittest.TestSuite([RealHoustonMap("test_real_houston_journeys")])


if __name__ == "__main__":
    unittest.main()
