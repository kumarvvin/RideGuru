# SPDX-License-Identifier: AGPL-3.0-only
"""V1 integrated acceptance (#215): passenger, driver and staff in three Chromium sessions on ONE runtime.

Real PostgreSQL 16, Redis 7 and Chromium; desktop and 390px. No mocked API, intercepted response,
direct SQL write or test clock: every step is a click in the page that the person in that role uses.

    passenger /app    street search -> road route -> nearby cars -> request -> discover -> fare choice
                      -> reserve -> check car -> coming out -> PIN -> receipt          (#243 map-first app)
    driver    /driver online -> offer -> confirm vehicle -> arrive -> PIN start -> complete -> earnings
    staff     /admin  the same ride completed, captured fare in finance, audit-safe read-only role

Every browser request must stay on the runtime's own origin. The streets are the SYNTHETIC fixture
(tests/map_fixture.py) served by the real local map pipeline.
"""
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import time
import unittest
from urllib.parse import urlsplit

from backend.postgres_console_reads import ride_ref
from e2e_pg_admin_console import LAYOUTS
from e2e_pg_passenger_map import PassengerMapBrowser


class V1Acceptance(PassengerMapBrowser):
    def test_passenger_driver_and_staff_on_one_runtime(self):
        from playwright.sync_api import sync_playwright, expect
        self.fixture_map()
        runtime, host, port, pw = self.runtime()
        origin = "http://" + host
        shots = os.environ.get("RIDEGURU_E2E_SHOTS")
        launch = {"executable_path": os.environ["RIDEGURU_TEST_CHROMIUM_BIN"]} \
            if os.environ.get("RIDEGURU_TEST_CHROMIUM_BIN") else {}
        captured = 0
        tipped = 0

        with sync_playwright() as p:
            browser = p.chromium.launch(**launch)
            for layout in ("desktop", "mobile"):
                with self.subTest(layout=layout):
                    outside, errors, contexts = [], [], []

                    def open_page(path):
                        context = browser.new_context(viewport=LAYOUTS[layout], service_workers="block")
                        contexts.append(context)

                        def local_only(route):
                            u = urlsplit(route.request.url)
                            if u.scheme == "http" and u.netloc == host:
                                route.continue_()
                            else:
                                outside.append(route.request.url)
                                route.abort()
                        context.route("**/*", local_only)
                        page = context.new_page()
                        page.on("pageerror", lambda e: errors.append(f"{path}: {e}"))
                        page.goto(origin + path)
                        return page

                    def check(page, name):
                        width = page.evaluate("[document.documentElement.scrollWidth, window.innerWidth]")
                        self.assertLessEqual(width[0], width[1], f"{layout} {name}: horizontal overflow")
                        if shots:
                            Path(shots).mkdir(parents=True, exist_ok=True)
                            page.screenshot(path=f"{shots}/{layout}-{name}.png", full_page=True)

                    rider, driver, staff = open_page("/app"), open_page("/driver"), open_page("/admin")

                    # Sign-in: each app takes only its own role, and keeps nothing in browser storage.
                    rider.select_option("#username", "rider_one")
                    rider.fill("#password", pw["rider_one"])
                    rider.click("#login button")
                    expect(rider.locator("#identity")).to_have_text("rider_one · passenger")
                    expect(rider.locator("#sheet")).to_have_attribute("aria-busy", "false")
                    expect(rider.locator("#plan")).to_be_visible()
                    expect(rider.locator("body")).to_have_attribute("data-map", "ready", timeout=15000)
                    self.assertEqual(rider.locator("#assign, #offer, #go-online").count(), 0)   # no driver controls
                    driver.select_option("#username", "driver_one")
                    driver.fill("#password", pw["driver_one"])
                    driver.click("button[type=submit]")
                    expect(driver.locator("#app")).to_have_attribute("data-ready", "true")
                    self.sign_in(staff, "staff_lead", pw["staff_lead"])
                    for page in (rider, driver, staff):
                        self.assertTrue(page.evaluate("localStorage.length === 0 && sessionStorage.length === 0"))

                    # 1. Driver goes online at IAH (real Redis presence).
                    driver.select_option("#location", "IAH")
                    driver.click("#go-online")
                    expect(driver.locator("#online-pill")).to_have_text("Online")

                    # 2. Passenger finds the terminal and a Katy street address, sees the road route and the
                    #    one eligible car near the pickup, and requests a minute from now.
                    rider.fill("#from-q", "fixture terminal")
                    expect(rider.locator("#results li").first).to_contain_text("Fixture Terminal A")
                    rider.press("#from-q", "Enter")
                    expect(rider.locator("#from-meta")).to_contain_text("IAH area")
                    expect(rider.locator("#nearby-text")).to_have_text("1 car online near your pickup")
                    expect(rider.locator("#nearby-eta")).to_contain_text("from the IAH area centre")
                    rider.fill("#to-q", "120 fixture west street 4")
                    expect(rider.locator("#results li").first).to_contain_text("120 Fixture West Street 4")
                    rider.press("#to-q", "Enter")
                    expect(rider.locator("#to-meta")).to_contain_text("Katy area")
                    expect(rider.locator("#trip-distance")).to_have_text("33 mi")
                    expect(rider.locator("#trip-basis")).to_contain_text("no live traffic")
                    check(rider, "00-passenger-route")
                    rider.fill("#delay", "1")
                    requested_at = datetime.now(timezone.utc)
                    rider.click("#request")
                    expect(rider.locator("#ride-status")).to_have_attribute("data-status", "REQUESTED")
                    expect(rider.locator("#ride-from")).to_have_text("Fixture Terminal A")
                    expect(rider.locator("#ride-to")).to_have_text("120 Fixture West Street 4")
                    ride = rider.locator("#ride-id").input_value()
                    self.assertTrue(ride)
                    check(rider, "01-passenger-requested")

                    # The passenger's discovery invites that driver, who sees only the service areas.
                    rider.click("#discover")
                    expect(rider.locator("#discover-result")).to_have_text("Sent to 1 driver near your pickup.")
                    driver.click("#refresh-invites")
                    card = driver.locator(f".invite[data-ride='{ride}']")
                    expect(card).to_contain_text("Drop-off: Katy")
                    expect(card).not_to_contain_text("Fixture")               # no exact place before assignment
                    card.locator(".fare").fill("76.00")
                    card.locator(".offer").click()
                    expect(driver.locator("#ride-state")).to_have_text("Offer sent")
                    check(driver, "02-driver-offer")

                    # 3. Passenger chooses that driver's offer and reserves (synthetic authorization).
                    rider.click("#refresh")
                    offer = rider.locator("#offer-list .offer")
                    expect(offer).to_have_count(1)
                    expect(offer).to_contain_text("$76.00")
                    expect(offer).to_contain_text("per mile")
                    expect(rider.locator("#reserve")).to_be_disabled()        # nothing chosen for the passenger
                    offer.click()
                    expect(rider.locator("#reserve")).to_have_text("Book for $76.00")
                    check(rider, "02-passenger-offers")
                    rider.click("#reserve")
                    expect(rider.locator("#payment-status")).to_have_text("AUTHORIZED_TEST")
                    check(rider, "03-passenger-reserved")

                    # 4. Driver confirms the vehicle; the passenger sees it and says they are coming out.
                    driver.click("#refresh-ride")
                    expect(driver.locator("#ride-state")).to_have_text("Booked by passenger")
                    driver.click("#assign")
                    expect(driver.locator("#ride-state")).to_have_text("Heading to pickup")
                    expect(driver.locator("#nav-exact")).to_have_text("Pickup: Fixture Terminal A")
                    expect(driver.locator("#nav-note")).to_be_visible()      # optional, tap-only handoff
                    self.assertTrue(driver.locator("#nav-google").get_attribute("href")
                                    .startswith("https://www.google.com/maps/dir/?api=1&destination=29.99"))
                    rider.click("#refresh")
                    expect(rider.locator("#vehicle-box")).to_be_visible()
                    expect(rider.locator("#ride-vehicle")).to_have_text("4-seat test vehicle (details unavailable)")
                    expect(rider.locator("#ready-box")).to_be_visible()
                    expect(rider.locator("#safety-box")).to_contain_text("call 911")
                    rider.click("#coming-out")
                    expect(rider.locator("#readiness-state")).to_contain_text("Coming out")
                    driver.click("#refresh-ride")
                    expect(driver.locator("#ride-readiness")).to_contain_text("Coming out")

                    # 5. Arrival, PIN from the passenger's page into the driver's, start at the booked time.
                    driver.click("#arrive")
                    expect(driver.locator("#ride-state")).to_have_text("At pickup")
                    rider.click("#refresh")
                    expect(rider.locator("#ride-status")).to_have_attribute("data-status", "ARRIVED_TEST")
                    rider.click("#issue-pin")
                    expect(rider.locator("#pin-output")).to_be_visible()
                    pin = rider.locator("#pin-output").text_content().strip()
                    self.assertRegex(pin, r"^\d{6}$")
                    start = requested_at + timedelta(minutes=1)
                    time.sleep(max(0, (start - datetime.now(timezone.utc)).total_seconds()) + 2)
                    driver.fill("#pin", pin)
                    driver.click("#start")
                    expect(driver.locator("#ride-state")).to_have_text("Trip in progress")
                    expect(driver.locator("#nav-label")).to_have_text("Next stop: drop-off · Katy (test area).")
                    expect(driver.locator("#nav-exact")).to_have_text("Drop-off: 120 Fixture West Street 4")
                    check(driver, "04-driver-trip")
                    driver.click("#complete")
                    expect(driver.locator("#ride-state")).to_have_text("Trip completed")
                    expect(driver.locator("#receipt-fare")).to_have_text("You earned $76.00")
                    captured += 7600

                    # 6. Passenger's persisted receipt.
                    rider.click("#refresh")
                    expect(rider.locator("#ride-status")).to_have_attribute("data-status", "COMPLETED_TEST")
                    rider.click("#receipt")
                    expect(rider.locator("#receipt-amount")).to_have_text("$76.00 USD")
                    expect(rider.locator("#receipt-payment")).to_have_text("CAPTURED_TEST")
                    expect(rider.locator("#receipt-note")).to_contain_text("Simulated payment recorded")
                    expect(rider.locator("#receipt-distance")).to_have_text("33 mi (planned road route)")
                    # 6b. Rating and synthetic tip (#246): desktop tips 15%, mobile tips a typed $2.50.
                    expect(rider.locator("#rate-send")).to_be_disabled()
                    rider.click("#stars [data-stars='4']")
                    rider.click("#rate-tags [data-tag='ON_TIME']")
                    rider.click("#rate-tags [data-tag='SAFE_DRIVING']")
                    rider.click("#rate-send")
                    expect(rider.locator("#rated")).to_contain_text("(4 of 5) · On time, Safe driving")
                    expect(rider.locator("#rate-box")).to_be_hidden()
                    expect(rider.locator("#tip-box")).to_contain_text("Test tip, no real payment")
                    expect(rider.locator("#tip-send")).to_be_disabled()
                    if layout == "desktop":
                        rider.click("#tip-seg [data-choice='PERCENT_15']")
                        tip = 1140
                    else:
                        rider.click("#tip-seg [data-choice='OTHER']")
                        rider.fill("#tip-other", "2.5")
                        tip = 250
                    expect(rider.locator("#tip-preview")).to_contain_text(f"total ${(7600 + tip) / 100:,.2f}")
                    rider.click("#tip-send")
                    expect(rider.locator("#tipped")).to_contain_text(f"Test tip ${tip / 100:,.2f} added")
                    expect(rider.locator("#tip-box")).to_be_hidden()
                    expect(rider.locator("#receipt-amount")).to_have_text(f"${(7600 + tip) / 100:,.2f} USD")
                    expect(rider.locator("#receipt-fare")).to_have_text("$76.00")
                    tipped += tip
                    check(rider, "05-passenger-receipt")
                    # The driver sees the tip on their statement, never this ride's rating.
                    driver.click("#st-show")
                    expect(driver.locator("#st-totals")).to_contain_text("Tips (test)")
                    expect(driver.locator("#st-totals")).to_contain_text(f"${tipped / 100:,.2f}")
                    expect(driver.locator("#st-items")).to_contain_text(f"+ ${tip / 100:,.2f} tip (test)")
                    expect(driver.locator("#st-rating")).to_contain_text("appears after 3 rated rides")
                    self.assertNotIn("4 of 5", driver.locator("body").inner_text())

                    # 7. Staff see the same ride and the captured fare; the lead's console is read-only.
                    staff.click("nav.tabs >> text=Rides")
                    row = staff.locator("#rides li", has_text=ride_ref(ride))
                    expect(row).to_contain_text("Completed")
                    row.locator("button").click()                # closed bookings show their fare in detail
                    expect(staff.locator("#ride-detail")).to_contain_text("$76.00")
                    expect(staff.locator("#ride-detail")).to_contain_text(f"Rating: 4 of 5 · on time, safe driving · Tip: ${tip / 100:,.2f} (test")
                    staff.click("nav.tabs >> text=Finance")
                    expect(staff.locator("#fin-tiles")).to_contain_text(f"${captured / 100:,.2f}")
                    expect(staff.locator("#fin-tiles")).to_contain_text(f"Tips (test)${tipped / 100:,.2f}")
                    expect(staff.locator("#fin-tips")).to_contain_text("Test tip journal balanced, separate from fares")
                    check(staff, "06-staff-finance")
                    self.assertNotEqual(self.refused(staff, "complete_ride",
                                                     {"ride_id": ride, "version": 5, "key": ride}), "allowed")

                    # 8. The passenger and driver are refused each other's actions by the server.
                    for page, action, body in ((rider, "driver_dashboard", {}),
                                               (driver, "passenger_ride", {"ride_id": ride})):
                        self.assertNotEqual(self.refused(page, action, body), "allowed")

                    self.assertEqual(outside, [])
                    self.assertEqual(errors, [])
                    for context in contexts:
                        context.close()
            browser.close()

        with runtime.preview._db.transaction() as c:
            # Two rides, each with exactly one offer, completion and balanced capture.
            self.assertEqual(c.execute("SELECT count(*) FROM ride WHERE status='COMPLETED_TEST'").fetchone(), (2,))
            self.assertEqual(c.execute("SELECT count(*) FROM trip_completion").fetchone(), (2,))
            # Both rides carry the exact places and the server-computed road route (#243).
            self.assertEqual(c.execute("SELECT route_source, pickup_area, dropoff_area, count(*) FROM ride_place"
                                       " GROUP BY 1, 2, 3").fetchall(), [("LOCAL_OSM_ROUTER", "IAH", "Katy", 2)])
            self.assertEqual(c.execute("SELECT side, sum(cents) FROM capture_journal_entry GROUP BY side ORDER BY side")
                             .fetchall(), [("CREDIT", captured), ("DEBIT", captured)])
            # Tips post to their own balanced journal and never change fares or the capture journal (#246).
            self.assertEqual(c.execute("SELECT account, side, sum(cents) FROM tip_journal_entry GROUP BY 1, 2 ORDER BY 2")
                             .fetchall(), [("DRIVER_TIPS_PAYABLE_TEST", "CREDIT", tipped),
                                           ("PROCESSOR_RECEIVABLE", "DEBIT", tipped)])
            self.assertEqual(c.execute("SELECT count(*), sum(stars) FROM trip_rating").fetchone(), (2, 8))
            self.assertEqual(c.execute("SELECT count(*) FROM reservation WHERE fare_cents <> 7600").fetchone(), (0,))


def load_tests(loader, tests, pattern):
    return unittest.TestSuite([V1Acceptance("test_passenger_driver_and_staff_on_one_runtime")])


if __name__ == "__main__":
    unittest.main()
