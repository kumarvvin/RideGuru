# SPDX-License-Identifier: AGPL-3.0-only
"""#234 vehicle garage, end to end on real PostgreSQL 16, Redis 7 and Chromium.

A driver adds a test vehicle (desktop), staff review it in the console (390px phone), the driver sees
it approved and requests a renewal (390px), a reviewer rejects the renewal, and the passenger of a
ride booked with that vehicle sees the label captured at assignment. Foreign and unauthorized access
is refused by the server.
"""
from datetime import datetime, timedelta, timezone
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import unittest

import test_pg_redis_preview_http as preview
from e2e_pg_admin_console import LAYOUTS, StaffConsoleBrowser

uid = preview.uid


class VehicleGarageBrowser(StaffConsoleBrowser):

    def http(self, host, port, action, body, session=None):
        headers = {"Host": host, "Origin": "http://" + host, "Content-Type": "application/json"}
        if session:
            headers.update({"Cookie": session[0], "Authorization": "Bearer " + session[1]})
        conn = HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            conn.request("POST", "/pg-preview/" + action, json.dumps(body), headers)
            r = conn.getresponse()
            return r.status, json.loads(r.read()), r.getheader("Set-Cookie")
        finally:
            conn.close()

    def test_garage_review_renewal_and_booked_label(self):
        from playwright.sync_api import sync_playwright, expect
        runtime, host, port, pw = self.runtime()
        base = "http://" + host
        shots = os.environ.get("RIDEGURU_E2E_SHOTS")

        def login(name):
            status, data, cookie = self.http(host, port, "login", {"username": name, "password": pw[name]})
            self.assertEqual(status, 200, data)
            return cookie.split(";")[0], data["csrf"]

        def run(action, body, session, expect_status=200):
            status, data, _ = self.http(host, port, action, body, session)
            self.assertEqual(status, expect_status, (action, data))
            return data

        with sync_playwright() as p:
            browser = p.chromium.launch()

            def open_page(layout, path):
                page = browser.new_page(viewport=LAYOUTS[layout], device_scale_factor=1)
                outside = []
                page.on("request", lambda r: r.url.startswith("http") and not r.url.startswith(base + "/")
                        and outside.append(r.url))
                page.goto(base + path)
                return page, outside

            def shot(page, name):
                if shots:
                    Path(shots).mkdir(parents=True, exist_ok=True)
                    page.screenshot(path=f"{shots}/garage-{name}.png", full_page=True)

            def driver_sign_in(page):
                page.select_option("#username", "driver_one")
                page.fill("#password", pw["driver_one"])
                page.click("button[type=submit]")
                expect(page.locator("#app")).to_have_attribute("data-ready", "true")

            # 1. Driver, desktop: the seeded vehicle has no garage details; add a new one for review.
            drv, drv_out = open_page("desktop", "/driver")
            driver_sign_in(drv)
            expect(drv.locator("#garage li")).to_have_count(1)
            expect(drv.locator("#garage")).to_contain_text("details unavailable")
            drv.fill("#veh-make", "Testcar")
            drv.fill("#veh-model", "Sedan")
            drv.fill("#veh-plate", "abc123")
            drv.click("#add-vehicle")
            expect(drv.locator("#message")).to_contain_text("Use a test plate")
            drv.fill("#veh-plate", "test77")
            drv.click("#add-vehicle")
            expect(drv.locator("#message")).to_contain_text("Submitted TEST77 for review")
            expect(drv.locator("#registrations")).to_contain_text("TESTCAR Sedan · TEST77 — Waiting for review")
            expect(drv.locator("#vehicles option")).to_have_count(1)        # pending is not drivable
            shot(drv, "desktop-submitted")

            # 2. Foreign and unauthorized access, refused by the server. (The driver's own session is the
            # browser's: a second sign-in would end it.)
            def browser_session(page):
                c = next(c for c in page.context.cookies() if c["httpOnly"])
                return c["name"] + "=" + c["value"], page.evaluate("csrf")
            driver_session = browser_session(drv)
            other, rider = login("driver_two"), login("rider_one")
            self.assertEqual(run("garage", {}, other)["registrations"], [])
            mine = run("garage", {}, driver_session)
            seeded = mine["vehicles"][0]["vehicle_id"]
            run("renew_vehicle", {"key": uid(), "vehicle_id": seeded}, other, 404)
            run("garage", {}, rider, 403)
            reg = mine["registrations"][0]["registration_id"]
            body = {"key": uid(), "kind": "REGISTRATION", "subject_id": reg, "evidence_version": 1,
                    "decision": "APPROVED", "reason": "Not a reviewer"}
            run("review_vehicle", body, rider, 403)
            run("review_vehicle", body, other, 403)
            run("review_vehicle", body, login("staff_auditor"), 403)
            run("vehicle_reviews", {"limit": 5}, login("staff_operations"), 403)
            run("vehicle_reviews", {"limit": 5}, driver_session, 403)

            # 3. Lead, phone: approve from the review queue, with a required reason.
            adm, adm_out = open_page("mobile", "/admin")
            self.sign_in(adm, "staff_lead", pw["staff_lead"])
            expect(adm.locator("#mode-pill")).to_have_text("Read-only · vehicle review")
            adm.click("nav.tabs >> text=Vehicle review")
            expect(adm.locator("#veh-queue li")).to_have_count(1)
            expect(adm.locator("#veh-queue")).to_contain_text("New vehicle · TESTCAR Sedan · TEST77 · 4 seats")
            adm.locator("#veh-queue li button", has_text="Approve").click()
            expect(adm.locator("#message")).to_contain_text("Write a reason")
            adm.fill("#veh-reason-0", "Synthetic plate and seats checked")
            adm.locator("#veh-queue li button", has_text="Approve").click()
            expect(adm.locator("#message")).to_have_text("Approved TEST77.")
            expect(adm.locator("#veh-queue")).to_have_text("Nothing waiting for review.")
            self.assertLessEqual(adm.evaluate("document.documentElement.scrollWidth"), LAYOUTS["mobile"]["width"])
            shot(adm, "mobile-approved")

            # 4. Driver, phone: the approved vehicle is drivable; request its renewal.
            drv2, drv2_out = open_page("mobile", "/driver")
            driver_sign_in(drv2)
            expect(drv2.locator("#vehicles option")).to_have_count(2)
            new = drv2.locator("#garage li", has_text="TEST77")
            expect(new).to_contain_text("TESTCAR Sedan · TEST77 · 4 seats — Verified until")
            expect(new).to_have_attribute("data-state", "dispatchable")
            expect(drv2.locator("#registrations")).to_contain_text("Approved")
            new.locator("button", has_text="Request renewal").click()
            expect(drv2.locator("#message")).to_contain_text("Renewal requested for TESTCAR Sedan · TEST77")
            expect(new).to_contain_text("renewal waiting for review")
            expect(new.locator("button")).to_have_count(0)                  # one pending renewal at a time
            expect(drv2.locator("#vehicles option")).to_have_count(2)       # still valid while pending
            self.assertLessEqual(drv2.evaluate("document.documentElement.scrollWidth"), LAYOUTS["mobile"]["width"])
            shot(drv2, "mobile-renewal-pending")

            # 5. Reviewer rejects the renewal; the driver sees why, and the vehicle keeps its validity.
            adm.click("#veh-refresh")
            expect(adm.locator("#veh-queue")).to_contain_text("Renewal · TESTCAR Sedan · TEST77")
            adm.fill("#veh-reason-0", "Synthetic inspection overdue")
            adm.locator("#veh-queue li button", has_text="Reject").click()
            expect(adm.locator("#message")).to_have_text("Not approved: TEST77.")
            drv2.reload()
            driver_sign_in(drv2)
            new = drv2.locator("#garage li", has_text="TEST77")
            expect(new).to_contain_text("last renewal not approved: Synthetic inspection overdue")
            expect(new).to_have_attribute("data-state", "dispatchable")
            expect(new.locator("button", has_text="Request renewal")).to_have_count(1)
            adm.click("nav.tabs >> text=Team & audit")
            expect(adm.locator("#audit")).to_contain_text("staff.vehicle_review")

            # 6. A ride booked with the approved vehicle: passenger and driver see the captured label.
            driver_session = browser_session(drv2)
            vehicle = next(v["vehicle_id"] for v in run("garage", {}, driver_session)["vehicles"] if v["plate"] == "TEST77")
            start = datetime.now(timezone.utc) + timedelta(hours=1)
            ride = run("request", {"key": uid(), "start": start.isoformat(),
                                   "end": (start + timedelta(hours=1)).isoformat(), "seats": 2}, rider)["ride_id"]
            ctx = {"ride_id": ride, "version": 1}
            run("set_pickup", {**ctx, "pickup": "IAH", "mode": "NEARBY"}, rider)
            lease = run("enable", {"consent_seconds": 120, "online_seconds": 60}, driver_session)
            run("publish_catalog", {"location": "IAH", "epoch": lease["epoch"]}, driver_session)
            run("discover", {**ctx, "limit": 1}, rider)
            offer = run("offer", {**ctx, "key": uid(), "fare_cents": 7500}, driver_session)["offer_id"]
            run("reserve", {**ctx, "key": uid(), "offer_id": offer}, rider)
            run("assign", {**ctx, "version": 2, "key": uid(), "vehicle_id": vehicle}, driver_session)
            label = {"seats": 4, "details_available": True, "make": "TESTCAR", "model": "Sedan", "plate": "TEST77"}
            self.assertEqual(run("passenger_ride", {"ride_id": ride}, rider)["assigned_vehicle"], label)
            self.assertEqual(run("driver_ride", {"ride_id": ride}, driver_session)["assigned_vehicle"], label)
            self.assertIsNone(run("passenger_ride", {"ride_id": ride}, login("rider_two"), 404).get("assigned_vehicle"))
            pas, pas_out = open_page("mobile", "/workbench")      # the passenger workbench (#243 moved "/")
            pas.select_option("#username", "rider_one")
            pas.fill("#password", pw["rider_one"])
            pas.click("button[type=submit]")
            expect(pas.locator("#message")).to_contain_text("Signed in")
            pas.locator("#ride-id").fill(ride)
            pas.locator("#refresh").click()
            expect(pas.locator("#ride-vehicle")).to_have_text("TESTCAR Sedan · plate TEST77 (test)")
            shot(pas, "mobile-passenger-label")
            for out in (drv_out, adm_out, drv2_out, pas_out):
                self.assertEqual(out, [])


def load_tests(loader, tests, pattern):
    # Only this module's journey, not the inherited console and runtime tests.
    return unittest.TestSuite([VehicleGarageBrowser("test_garage_review_renewal_and_booked_label")])


if __name__ == "__main__":
    unittest.main()
