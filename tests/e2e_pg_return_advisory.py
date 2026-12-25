# SPDX-License-Identifier: AGPL-3.0-only
"""#236 return advisor in Chromium (desktop and 390px) on real PostgreSQL 16 and Redis 7.

driver_one completes a real ride to IAH, goes online there and is invited to two real requests
back. The advisor shows the server's advice, books nothing, and opens a request only when the
driver asks; the bid stays an explicit ride-panel action.
"""
from datetime import datetime, timedelta, timezone
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import time
import unittest

import test_pg_redis_preview_http as preview
from e2e_pg_admin_console import LAYOUTS, StaffConsoleBrowser

uid = preview.uid


class ReturnAdvisorBrowser(StaffConsoleBrowser):
    def test_advisor_shows_advice_and_requires_an_explicit_bid(self):
        from playwright.sync_api import sync_playwright, expect
        runtime, host, port, pw = self.runtime()
        base = "http://" + host

        def http(action, body, session=None):
            headers = {"Host": host, "Origin": base, "Content-Type": "application/json"}
            if session:
                headers.update({"Cookie": session[0], "Authorization": "Bearer " + session[1]})
            conn = HTTPConnection("127.0.0.1", port, timeout=5)
            try:
                conn.request("POST", "/pg-preview/" + action, json.dumps(body), headers)
                r = conn.getresponse()
                return r.status, json.loads(r.read()), r.getheader("Set-Cookie")
            finally:
                conn.close()

        def login(name):
            status, data, cookie = http("login", {"username": name, "password": pw[name]})
            self.assertEqual(status, 200, data)
            return cookie.split(";")[0], data["csrf"]

        def run(action, body, session):
            status, data, _ = http(action, body, session)
            self.assertEqual(status, 200, (action, data))
            return data

        def request(session, start, pickup, dropoff):
            ride = run("request", {"key": uid(), "start": start.isoformat(),
                                   "end": (start + timedelta(hours=1)).isoformat(), "seats": 2}, session)["ride_id"]
            run("set_pickup", {"ride_id": ride, "version": 1, "pickup": pickup, "mode": "NEARBY"}, session)
            run("set_dropoff", {"ride_id": ride, "version": 1, "key": uid(), "dropoff": dropoff}, session)
            return ride

        def online(at):
            lease = run("enable", {"consent_seconds": 120, "online_seconds": 60}, driver)
            run("publish_catalog", {"location": at, "epoch": lease["epoch"]}, driver)

        # A real completed ride Katy -> IAH, then two real requests back from IAH.
        rider, other, driver = login("rider_one"), login("rider_two"), login("driver_one")
        start = datetime.now(timezone.utc) + timedelta(seconds=5)
        out = request(rider, start, "Katy", "IAH")
        ctx = {"ride_id": out, "version": 1}
        online("Katy")
        self.assertEqual(run("discover", {**ctx, "limit": 1}, rider)["created"], 1)
        offer = run("offer", {**ctx, "key": uid(), "fare_cents": 6000}, driver)["offer_id"]
        run("reserve", {**ctx, "key": uid(), "offer_id": offer}, rider)
        vehicle = run("driver_vehicles", {}, driver)["vehicles"][0]["vehicle_id"]
        run("assign", {**ctx, "version": 2, "key": uid(), "vehicle_id": vehicle}, driver)
        run("arrive", {**ctx, "version": 3, "key": uid()}, driver)
        pin = run("issue_pickup_pin", {**ctx, "version": 4, "key": uid()}, rider)["pin"]
        time.sleep(max(0, (start - datetime.now(timezone.utc)).total_seconds()) + .05)
        run("start_ride", {**ctx, "version": 4, "key": uid(), "pin": pin}, driver)
        run("complete_ride", {**ctx, "version": 5, "key": uid()}, driver)
        online("IAH")
        later = datetime.now(timezone.utc) + timedelta(minutes=90)
        full = request(other, later, "IAH", "Galveston")
        partial = request(other, later + timedelta(minutes=20), "IAH", "Clear Lake")
        for ride in (full, partial):
            self.assertEqual(run("discover", {"ride_id": ride, "version": 1, "limit": 1}, other)["created"], 1)
        shots = os.environ.get("RIDEGURU_E2E_SHOTS")

        with sync_playwright() as p:
            browser = p.chromium.launch()
            for layout in ("desktop", "mobile"):
                page = browser.new_page(viewport=LAYOUTS[layout], device_scale_factor=1)
                outside, writes = [], []
                page.on("request", lambda r: r.url.startswith("http") and not r.url.startswith(base + "/")
                        and outside.append(r.url))
                page.goto(base + "/driver")
                page.select_option("#username", "driver_one")
                page.fill("#password", pw["driver_one"])
                page.click("button[type=submit]")
                expect(page.locator("#app")).to_have_attribute("data-ready", "true")
                expect(page.locator("#rt-anchor option").first).to_contain_text("Completed")
                # Presence is the driver's word, not tracking: without it there is no advice.
                page.click("#rt-advise")
                expect(page.locator("#rt-decision")).to_contain_text("Confirm you are still at the airport")
                page.check("#rt-here")
                page.fill("#rt-fare", "90")
                page.on("request", lambda r: "/pg-preview/" in r.url and r.url.rsplit("/", 1)[1] in
                        ("offer", "reserve", "assign", "decline_invitation") and writes.append(r.url))
                page.click("#rt-advise")
                expect(page.locator("#rt-decision")).to_have_attribute("data-decision", "CONSIDER_RETURN_OFFER")
                expect(page.locator("#rt-decision")).to_contain_text("Open it and bid yourself")
                options = page.locator("#rt-options li")
                expect(options).to_have_count(3)
                suggested = page.locator("#rt-options li[data-suggested=true]")
                expect(suggested).to_have_attribute("data-kind", "FULL_RETURN")
                expect(suggested).to_contain_text("Suggested: Ride all the way back · drop-off Galveston")
                expect(suggested).to_contain_text("fare $90.00 (at the fare you entered)")
                expect(page.locator("#rt-options li[data-kind=PARTIAL_RETURN]")).to_contain_text("drop-off Clear Lake")
                expect(page.locator("#rt-options li[data-kind=LEAVE_EMPTY]")).to_contain_text("Leave empty now")
                expect(page.locator("#rt-notes")).to_contain_text("No return discount")
                self.assertEqual(writes, [])                         # advice made no offer or booking
                if shots:
                    Path(shots).mkdir(parents=True, exist_ok=True)
                    page.locator("[data-screen=return]").screenshot(path=f"{shots}/return-{layout}.png")
                # Opening the request is the driver's choice; the bid stays a separate ride-panel action.
                suggested.locator("button", has_text="Open request").click()
                expect(page.locator("#message")).to_contain_text("Bid from the ride panel")
                expect(page.locator("#ride")).to_be_visible()
                expect(page.locator("#ride-dropoff")).to_have_text("Galveston")
                self.assertEqual(writes, [])
                if layout == "mobile":
                    self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), LAYOUTS["mobile"]["width"])
                self.assertEqual(outside, [])
                page.close()
        # Nothing was bid or booked by the advice: both requests are still open.
        for ride in (full, partial):
            self.assertEqual(run("passenger_ride", {"ride_id": ride}, other)["status"], "REQUESTED")


def load_tests(loader, tests, pattern):
    return unittest.TestSuite([ReturnAdvisorBrowser("test_advisor_shows_advice_and_requires_an_explicit_bid")])


if __name__ == "__main__":
    unittest.main()
