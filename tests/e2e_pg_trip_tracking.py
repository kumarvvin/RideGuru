# SPDX-License-Identifier: AGPL-3.0-only
"""#249 assigned-driver live location in Chromium on real PostgreSQL 16 and Redis 7.

A real booking with exact places on the SYNTHETIC fixture streets. The driver's browser shares an
emulated device location (Playwright geolocation: synthetic test coordinates, set by this test; the
app never moves the car itself). The passenger's labels change on their own as new fixes arrive.
Arrival and start stay the driver's actions. Completing the trip ends sharing on both pages and
deletes the location. No request leaves the origin. Desktop and 390 px.
"""
from datetime import datetime, timedelta, timezone
from http.client import HTTPConnection
import json
import re
import unittest
import uuid

from e2e_pg_admin_console import LAYOUTS
from e2e_pg_passenger_map import PassengerMapBrowser
from test_pg_redis_passenger_map import NORTH, WEST

uid = lambda: str(uuid.uuid4())


class TripTrackingBrowser(PassengerMapBrowser):
    def http(self, host, port, action, body, session=None):
        headers = {"Host": host, "Origin": "http://" + host, "Content-Type": "application/json"}
        if session:
            headers.update({"Cookie": session[0], "Authorization": "Bearer " + session[1]})
        conn = HTTPConnection("127.0.0.1", port, timeout=10)
        try:
            conn.request("POST", "/pg-preview/" + action, json.dumps(body), headers)
            r = conn.getresponse()
            data = json.loads(r.read())
            self.assertEqual(r.status, 200, (action, data))
            return data, r.getheader("Set-Cookie")
        finally:
            conn.close()

    def book(self, host, port, pw):
        """rider_one's ride NORTH -> WEST, booked and assigned to driver_one, through the protected HTTP API."""
        def login(name):
            data, cookie = self.http(host, port, "login", {"username": name, "password": pw[name]})
            return cookie.split(";")[0], data["csrf"]
        rider, driver = login("rider_one"), login("driver_one")
        run = lambda a, b, s: self.http(host, port, a, b, s)[0]
        start = datetime.now(timezone.utc) + timedelta(seconds=20)
        ride = run("request", {"key": uid(), "start": start.isoformat(),
                               "end": (start + timedelta(hours=1)).isoformat(), "seats": 2}, rider)["ride_id"]
        ctx = {"ride_id": ride, "version": 1}
        run("set_pickup", {**ctx, "pickup": "IAH", "mode": "NEARBY"}, rider)
        run("set_dropoff", {**ctx, "key": uid(), "dropoff": "Katy"}, rider)
        run("set_places", {**ctx, "pickup": NORTH, "dropoff": WEST}, rider)
        lease = run("enable", {"consent_seconds": 120, "online_seconds": 60}, driver)
        run("publish_catalog", {"location": "IAH", "epoch": lease["epoch"]}, driver)
        run("discover", {**ctx, "limit": 1}, rider)
        offer = run("offer", {**ctx, "key": uid(), "fare_cents": 7600}, driver)["offer_id"]
        run("reserve", {**ctx, "key": uid(), "offer_id": offer}, rider)
        vehicle = run("driver_vehicles", {}, driver)["vehicles"][0]["vehicle_id"]
        run("assign", {**ctx, "version": 2, "key": uid(), "vehicle_id": vehicle}, driver)
        return ride, start

    def test_driver_shares_location_and_passenger_follows_until_trip_end(self):
        from playwright.sync_api import sync_playwright, expect
        self.fixture_map()
        runtime, host, port, pw = self.runtime()
        origin = "http://" + host
        tracking = runtime.preview._tracking
        with sync_playwright() as p:
            for layout in ("desktop", "mobile"):
                with self.subTest(layout=layout):
                    ride, start = self.book(host, port, pw)
                    pas, outside, errors = self.browse(p, host, layout)
                    # The driver's own browser: location permission granted, a synthetic position 1.4 mi north.
                    drv_ctx = self._browser.new_context(viewport=LAYOUTS[layout], service_workers="block",
                                                        permissions=["geolocation"],
                                                        geolocation={"latitude": NORTH["lat"] + .02,
                                                                     "longitude": NORTH["lon"], "accuracy": 9})
                    drv_out = []
                    drv_ctx.on("request", lambda r: not r.url.startswith(origin + "/") and drv_out.append(r.url))
                    drv = drv_ctx.new_page()
                    drv.on("pageerror", lambda e: errors.append(str(e)))
                    drv.goto(origin + "/driver")
                    drv.select_option("#username", "driver_one")
                    drv.fill("#password", pw["driver_one"])
                    drv.click("button[type=submit]")
                    expect(drv.locator("#ride-state")).to_have_text("Heading to pickup")
                    expect(drv.locator("#share")).to_be_visible()
                    expect(drv.locator("#share-on")).not_to_be_checked()          # off until the driver opts in

                    self.sign_in_passenger(pas, origin, pw)
                    pas.locator(f'[data-ride="{ride}"]').click()
                    expect(pas.locator("#live-label")).to_have_text("Your driver isn't sharing live location.")
                    expect(pas.locator("[data-marker=car]")).to_have_count(0)

                    drv.check("#share-on")
                    expect(drv.locator("#share-state")).to_contain_text("Sharing with your passenger", timeout=15000)
                    # The passenger's page updates by itself (it polls; nothing is clicked).
                    expect(pas.locator("#live-label")).to_have_text(
                        "Your driver is about 1.4 mi away (straight line).", timeout=15000)
                    expect(pas.locator("[data-marker=car]")).to_have_count(1)
                    expect(pas.locator("#live-age")).to_contain_text("±9 m")
                    self.shot(pas, f"{layout}-track-01-approaching")
                    self.shot(drv, f"{layout}-track-01-driver-sharing")
                    # The device reports the car at the pickup.
                    drv_ctx.set_geolocation({"latitude": NORTH["lat"] + .0003, "longitude": NORTH["lon"], "accuracy": 9})
                    expect(pas.locator("#live-label")).to_have_text("Your driver is at your pickup.", timeout=20000)
                    self.shot(pas, f"{layout}-track-02-at-pickup")
                    # Arrival is the driver's confirmation; the PIN start is the passenger's and the driver's.
                    drv.click("#arrive")
                    expect(drv.locator("#ride-state")).to_have_text("At pickup")
                    expect(pas.locator("#ride-status")).to_have_text("Your driver is here", timeout=10000)
                    pas.click("#issue-pin")
                    expect(pas.locator("#pin-output")).to_have_text(re.compile(r"^\d{6}$"))
                    pin = pas.locator("#pin-output").inner_text()
                    pas.wait_for_timeout(max(0, (start - datetime.now(timezone.utc)).total_seconds() * 1000) + 200)
                    drv.fill("#pin", pin)
                    drv.click("#start")
                    expect(drv.locator("#ride-state")).to_have_text("Trip in progress")
                    drv_ctx.set_geolocation({"latitude": WEST["lat"] + .01, "longitude": WEST["lon"], "accuracy": 9})
                    expect(pas.locator("#live-label")).to_have_text("0.7 mi to your drop-off (straight line).",
                                                                    timeout=20000)
                    self.shot(pas, f"{layout}-track-03-to-dropoff")
                    # Completing the trip ends sharing on both pages and deletes the location.
                    drv.click("#complete")
                    expect(drv.locator("#ride-state")).to_have_text("Trip completed")
                    expect(drv.locator("#share")).to_be_hidden()
                    expect(drv.locator("#share-state")).to_have_text("Trip ended. Location sharing stopped.")
                    expect(pas.locator("#ride-status")).to_have_text("You've arrived", timeout=10000)
                    expect(pas.locator("#live-box")).to_be_hidden()
                    expect(pas.locator("[data-marker=car]")).to_have_count(0)
                    self.assertEqual(sum(runtime._client.exists(k) for k in tracking._keys(ride)), 0)
                    self.shot(pas, f"{layout}-track-04-ended")
                    self.assertEqual(outside, [])
                    self.assertEqual(drv_out, [])
                    self.assertEqual(errors, [])
                    self._browser.close()


def load_tests(loader, tests, pattern):
    return unittest.TestSuite([TripTrackingBrowser("test_driver_shares_location_and_passenger_follows_until_trip_end")])


if __name__ == "__main__":
    unittest.main()
