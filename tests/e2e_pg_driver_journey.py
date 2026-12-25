# SPDX-License-Identifier: AGPL-3.0-only
"""#210 browser journey: the driver page on the real staging.py PostgreSQL/Redis profile.

Not collected by CI's test_postgres*/test_pg_redis* patterns, because the database job has
no browser. Run explicitly with the same service variables as the integration suites:

    python -m unittest discover -s tests -p "e2e_pg_driver_journey.py" -v

Set RIDEGURU_E2E_SHOTS=<dir> to keep screenshots. The passenger side uses HTTP; the driver
uses Chromium at desktop (1280x800) and narrow phone (390x844) sizes.
"""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import unittest

import test_pg_redis_preview_http as preview
from test_pg_redis_driver_app import DriverClient

uid = preview.uid
ROOT = Path(__file__).resolve().parents[1]
LAYOUTS = {"desktop": {"width": 1280, "height": 800}, "mobile": {"width": 390, "height": 844}}


class DriverBrowserJourney(preview.PreviewCompositionTests):
    def staging(self):
        env = self._startup_env()
        proc_env = {k: v for k, v in os.environ.items()
                    if not k.startswith(("STAGING_", "PG")) and k not in ("RIDEGURU_MODE", "PORT")}
        proc_env.update(env)
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        host = "127.0.0.1:" + str(port)
        proc_env.update(PORT=str(port), STAGING_HOST=host)
        proc = subprocess.Popen([sys.executable, str(ROOT / "staging.py")], cwd=ROOT, env=proc_env,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        def stop():
            proc.terminate()
            try:
                proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                proc.kill()
        self.addCleanup(stop)
        client = DriverClient(port, host)
        for _ in range(200):
            try:
                if client.http("/health")[0] == 200:
                    return client, json.loads(env["STAGING_PG_TEST_PASSWORDS"]), env["STAGING_PG_SCHEMA"]
            except OSError:
                pass
            time.sleep(.1)
        self.fail("staging.py did not become ready")

    def relogin(self, page, driver_name, password, latency_ms=0):
        # A reload drops all page memory (CSRF marker, keys, ride list); sign in again. With latency_ms the
        # sign-in runs on a slow network (Chromium emulation, real responses) and the test does NOT wait for
        # the ready marker: it acts on the first visible control, as a person would.
        from playwright.sync_api import expect
        page.reload()
        cdp = None
        if latency_ms:
            cdp = page.context.new_cdp_session(page)
            cdp.send("Network.enable")
            cdp.send("Network.emulateNetworkConditions", {"offline": False, "latency": latency_ms,
                                                          "downloadThroughput": -1, "uploadThroughput": -1})
        page.select_option("#username", driver_name)
        page.fill("#password", password)
        page.click("button[type=submit]")
        expect(page.locator("#app")).to_be_visible()
        expect(page.locator("#recover-note")).to_contain_text("Read from the server")
        if not latency_ms:
            expect(page.locator("#app")).to_have_attribute("data-ready", "true")
        return cdp

    def journey(self, layout, driver_name, unconfirmed_capture=False):
        from playwright.sync_api import sync_playwright, expect
        client, pw, schema = self.staging()
        rider = client.login("rider_one", pw["rider_one"])
        shots = os.environ.get("RIDEGURU_E2E_SHOTS")
        base = "http://" + client.host
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page(viewport=LAYOUTS[layout], device_scale_factor=1)
            outside = []   # every request must stay on the runtime's own origin: no map provider, CDN or telemetry
            page.on("request", lambda r: r.url.startswith("http") and not r.url.startswith("http://" + client.host + "/")
                    and outside.append(r.url))
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.clock.install()   # real time flows; fast_forward only for the lease-expiry check at the end
            completions = []
            if unconfirmed_capture:
                # Fault injection in the test only: report the first completion's capture as
                # unconfirmed, and its completion record as merely authorized, so the page's
                # retry path is exercised against the real server.
                def complete_route(route):
                    completions.append(json.loads(route.request.post_data)["key"])
                    response = route.fetch()
                    body = response.json()
                    if len(completions) == 1:
                        body["payment_status"] = "UNCONFIRMED_TEST"
                    route.fulfill(response=response, json=body)

                def status_route(route):
                    response = route.fetch()
                    body = response.json()
                    if len(completions) == 1:
                        body["payment_status"] = "AUTHORIZED_TEST"
                    route.fulfill(response=response, json=body)
                def dashboard_route(route):
                    response = route.fetch()
                    body = response.json()
                    if len(completions) == 1:
                        for row in body["closed"]:
                            row.update(payment_status="AUTHORIZED_TEST", captured_gross_cents=None)
                    route.fulfill(response=response, json=body)
                page.route("**/pg-preview/complete_ride", complete_route)
                page.route("**/pg-preview/driver_dashboard", dashboard_route)
                page.route("**/pg-preview/completion_status", status_route)

            def check(name):
                width = page.evaluate("[document.documentElement.scrollWidth, window.innerWidth]")
                self.assertLessEqual(width[0], width[1], f"{layout} {name}: horizontal overflow {width}")
                if shots:
                    Path(shots).mkdir(parents=True, exist_ok=True)
                    page.screenshot(path=f"{shots}/{layout}-{name}.png", full_page=True)

            page.goto(base + "/driver")
            check("01-signin")
            # A passenger account is refused by the driver app (rider_two: a login rotates that
            # account's session, and rider_one is the HTTP passenger below).
            page.evaluate("document.querySelector('#username').add(new Option('rider_two','rider_two'))")
            page.select_option("#username", "rider_two")
            page.fill("#password", pw["rider_two"])
            page.click("button[type=submit]")
            expect(page.locator("#message")).to_contain_text("This is the driver app")
            # 1. Driver signs in: verified vehicle and availability.
            page.select_option("#username", driver_name)
            page.fill("#password", pw[driver_name])
            page.click("button[type=submit]")
            expect(page.locator("#app")).to_be_visible()
            # Sign-in reveals the app before driver_vehicles returns: wait for the real loaded option.
            expect(page.locator("#vehicles option")).to_have_count(1)
            expect(page.locator("#vehicle-some")).to_be_visible()
            expect(page.locator("#vehicle-none")).to_be_hidden()
            expect(page.locator("#go-online")).to_be_enabled()
            expect(page.locator("#message")).to_contain_text("Signed in.")
            # Dashboard (#221): read-only vehicle and driver verification, empty history.
            expect(page.locator("#vehicle-status li")).to_have_count(1)
            expect(page.locator("#vehicle-status")).to_contain_text("Verified to")
            expect(page.locator("#driver-status")).to_contain_text("eligible for rides")
            expect(page.locator("#history-summary")).to_have_text("No closed bookings yet.")
            expect(page.locator("#earned")).to_have_text("$0.00")
            page.select_option("#location", "IAH")
            page.click("#go-online")
            expect(page.locator("#online-pill")).to_have_text("Online")
            # The status never names an area: the server doesn't return the published one, so changing the
            # selector must not change what the driver is told.
            page.select_option("#location", "Katy")
            page.click("#check-online")
            expect(page.locator("#message")).to_have_text("Status: Online.")
            expect(page.locator("#lease")).to_contain_text("confirmed by the server")
            expect(page.locator("#lease")).not_to_contain_text("Katy")
            expect(page.locator("#lease")).not_to_contain_text("IAH")
            page.select_option("#location", "IAH")
            check("02-online")
            # Passenger (HTTP) requests a ride at IAH and runs discovery.
            start = datetime.now(timezone.utc) + timedelta(seconds=40)
            ride = client.run("request", {"key": uid(), "start": start.isoformat(),
                                          "end": (start + timedelta(hours=1)).isoformat(), "seats": 2},
                              rider)["ride_id"]
            client.run("set_pickup", {"ride_id": ride, "version": 1, "pickup": "IAH", "mode": "NEARBY"}, rider)
            client.run("set_dropoff", {"ride_id": ride, "version": 1, "key": uid(), "dropoff": "Katy"}, rider)
            # A second request the driver declines (#229 A).
            unwanted = client.run("request", {"key": uid(), "start": start.isoformat(),
                                              "end": (start + timedelta(hours=1)).isoformat(), "seats": 1},
                                  rider)["ride_id"]
            client.run("set_pickup", {"ride_id": unwanted, "version": 1, "pickup": "IAH", "mode": "NEARBY"}, rider)
            for r in (ride, unwanted):
                self.assertGreaterEqual(client.run("discover", {"ride_id": r, "version": 1, "limit": 2},
                                                   rider)["created"], 1)
            # 2. Invitations: decline one for real; offer on the other.
            page.click("#refresh-invites")
            card = page.locator(f".invite[data-ride='{ride}']")
            expect(card).to_be_visible()
            expect(card).to_contain_text("Drop-off: Katy")
            no = page.locator(f".invite[data-ride='{unwanted}']")
            expect(no).to_contain_text("Drop-off: not recorded")
            check("03-request")
            no.locator(".decline").click()
            expect(page.locator("#message")).to_have_text("Request declined.")
            expect(no).to_have_count(0)
            page.click("#refresh-invites")                      # the server no longer lists it
            expect(page.locator("#message")).to_have_text("1 ride request.")   # the refresh has finished
            expect(page.locator(".invite")).to_have_count(1)
            expect(card).to_be_visible()
            card.locator(".fare").fill("76.00")
            card.locator(".offer").click()
            expect(page.locator("#ride-state")).to_have_text("Offer sent")
            expect(page.locator("#ride-fare")).to_have_text("$76.00")
            expect(card.locator(".decline")).to_have_count(0)          # no Decline once an offer is sent
            page.click("#refresh-invites")                             # and the request is no longer actionable
            expect(page.locator("#message")).to_have_text("0 ride requests.")
            expect(page.locator(".invite")).to_have_count(0)
            # Re-login recovers the pending offer and own fare from PostgreSQL, not page memory.
            # Slow network (Codex's 450 ms reproduction): the visible controls must already be usable.
            cdp = self.relogin(page, driver_name, pw[driver_name], latency_ms=450)
            expect(page.locator("#ride-state")).to_have_text("Offer sent")
            expect(page.locator("#ride-fare")).to_have_text("$76.00")
            expect(page.locator("#app")).to_have_attribute("data-ready", "true")   # shown only once ready
            page.click("#refresh-invites")                             # after re-login: still not actionable
            expect(page.locator("#message")).to_have_text("0 ride requests.")
            expect(page.locator(".invite .decline")).to_have_count(0)
            expect(page.locator("#online-pill")).to_have_text("Online")   # read from the server after sign-in
            offer = client.run("passenger_ride", {"ride_id": ride}, rider)["offers"][0]
            self.assertEqual(offer["fare_cents"], 7600)
            client.run("reserve", {"ride_id": ride, "version": 1, "key": uid(), "offer_id": offer["offer_id"]}, rider)
            # 3. Booked: no navigation or passenger context until the driver confirms the vehicle.
            page.click("#refresh-ride")                         # one real Refresh click, still at 450 ms
            expect(page.locator("#ride-state")).to_have_text("Booked by passenger")
            cdp.send("Network.emulateNetworkConditions", {"offline": False, "latency": 0,
                                                          "downloadThroughput": -1, "uploadThroughput": -1})
            cdp.detach()
            expect(page.locator("#ride-dropoff")).to_have_text("Katy")
            expect(page.locator("#nav-label")).to_be_hidden()          # no server target while only booked
            expect(page.locator("#fact-passenger")).to_be_hidden()
            # #219 optional pickup handoff is unchanged: tap-only, public centre of the pickup test area.
            google = page.locator("#nav-google")
            expect(google).to_be_visible()
            self.assertIn("destination=29.9902,-95.3368", google.get_attribute("href"))
            self.assertEqual((google.get_attribute("target"), google.get_attribute("rel")),
                             ("_blank", "noopener noreferrer"))
            check("04-booked")
            page.click("#assign")
            expect(page.locator("#ride-state")).to_have_text("Heading to pickup")
            expect(page.locator("#ride-fare")).to_have_text("$76.00")
            # Heading to pickup: server pickup target, permitted contact alias, readiness from the passenger.
            expect(page.locator("#nav-label")).to_have_text("Next stop: pickup · IAH (test area).")
            expect(page.locator("#ride-passenger")).to_have_text("Test passenger (no contact relay)")
            expect(page.locator("#contact-note")).to_be_visible()
            expect(page.locator("#ride-readiness")).to_have_text("Not confirmed yet")
            client.run("set_readiness", {"ride_id": ride, "version": 3, "key": uid(), "state": "COMING_OUT"}, rider)
            page.click("#refresh-ride")
            expect(page.locator("#ride-readiness")).to_contain_text("Coming out")
            # Re-login while holding the ride: it comes back first, with its state and fare.
            self.relogin(page, driver_name, pw[driver_name])
            expect(page.locator("#ride-state")).to_have_text("Heading to pickup")
            expect(page.locator("#ride-fare")).to_have_text("$76.00")
            expect(page.locator("#ride-readiness")).to_contain_text("Coming out")
            expect(page.locator("#online-pill")).to_have_text("On a trip")      # BUSY while holding a ride
            expect(page.locator("#act-arrive")).to_be_visible()
            expect(page.locator("#schedule li")).to_have_count(1)
            expect(page.locator("#schedule")).to_contain_text("Heading to pickup")
            expect(page.locator("#schedule")).to_contain_text("$76.00")
            check("04b-recovered")
            # 4. Arrive, wrong PIN, right PIN, start and complete.
            page.click("#arrive")
            expect(page.locator("#ride-state")).to_have_text("At pickup")
            expect(page.locator("#nav-label")).to_be_hidden()          # the server gives no target at pickup
            expect(page.locator("#ride-readiness")).to_have_text("Not confirmed yet")   # new version: reset
            time.sleep(max(0, (start - timedelta(seconds=100) - datetime.now(timezone.utc)).total_seconds()))
            pin = client.run("issue_pickup_pin", {"ride_id": ride, "version": 4, "key": uid()}, rider)["pin"]
            time.sleep(max(0, (start - datetime.now(timezone.utc)).total_seconds()) + .2)
            page.fill("#pin", "000000" if pin != "000000" else "111111")
            page.click("#start")
            expect(page.locator("#message")).to_contain_text("didn't match")
            expect(page.locator("#message")).to_be_in_viewport()   # feedback visible next to the PIN, even on a phone
            expect(page.locator("#ride-state")).to_have_text("At pickup")
            check("05-pin")
            page.fill("#pin", pin)
            page.click("#start")
            expect(page.locator("#ride-state")).to_have_text("Trip in progress")
            # In the trip: drop-off target only, no passenger contact or readiness.
            expect(page.locator("#nav-label")).to_have_text("Next stop: drop-off · Katy (test area).")
            expect(page.locator("#nav")).to_be_hidden()                # a local handoff: no map link for it
            self.assertIsNone(page.locator("#nav-google").get_attribute("href"))
            self.assertIsNone(page.locator("#nav-apple").get_attribute("href"))
            expect(page.locator("#fact-passenger")).to_be_hidden()
            expect(page.locator("#fact-readiness")).to_be_hidden()
            page.click("#complete")
            expect(page.locator("#ride-state")).to_have_text("Trip completed")
            if unconfirmed_capture:
                # Unconfirmed: no "You earned", no total, and a retry of the *same* command.
                expect(page.locator("#receipt-fare")).to_have_text("Fare $76.00")
                expect(page.locator("#earned")).to_have_text("$0.00")
                expect(page.locator("#trips")).to_contain_text("payment authorized, not captured")
                expect(page.locator("#pay-note")).to_contain_text("Retry resends the same completion")
                expect(page.locator("#act-retry")).to_be_visible()
                expect(page.locator("#act-complete")).to_be_hidden()
                check("06a-unconfirmed")
                page.click("#retry-complete")
                expect(page.locator("#act-retry")).to_be_hidden()
                self.assertEqual(len(completions), 2)
                self.assertEqual(completions[0], completions[1], "retry must reuse the idempotency key")
            # 5. Earnings from the completion record.
            expect(page.locator("#earned")).to_have_text("$76.00")
            expect(page.locator("#trips li")).to_have_count(1)
            expect(page.locator("#trips")).to_contain_text("Completed")
            expect(page.locator("#trips")).to_contain_text("payment captured (test)")
            expect(page.locator("#history-summary")).to_have_text("Showing 1 of 1 closed booking, newest first.")
            expect(page.locator("#schedule")).to_contain_text("No booked rides")
            expect(page.locator("#receipt-fare")).to_have_text("You earned $76.00")
            expect(page.locator("#nav")).to_be_hidden()
            expect(page.locator("#pay-note")).to_be_hidden()
            check("06-completed")
            # The Online badge ends with the lease, without a server read.
            page.click("#go-online")
            expect(page.locator("#online-pill")).to_have_text("Online")
            page.clock.fast_forward(61_000)
            expect(page.locator("#online-pill")).to_have_text("Offline")
            expect(page.locator("#lease")).to_contain_text("Your online time ended")
            page.click("#go-offline")
            expect(page.locator("#online-pill")).to_have_text("Offline")
            self.assertEqual(errors, [])
            browser.close()
        with self.db.transaction(setup=True) as c:
            self.assertEqual(c.execute(f'SELECT status FROM "{schema}".ride WHERE id=%s', (ride,)).fetchone(),
                             ("COMPLETED_TEST",))
            self.assertEqual(c.execute(f'''SELECT p.attempts FROM "{schema}".pickup_pin p
                JOIN "{schema}".reservation r ON r.id=p.reservation_id WHERE r.ride_id=%s''', (ride,)).fetchone(), (1,))
            # The decline is persisted for this driver and ride version; the trip kept its catalog drop-off.
            self.assertEqual(c.execute(f'SELECT count(*) FROM "{schema}".invitation_decline WHERE ride_id=%s',
                                       (unwanted,)).fetchone(), (1,))
            self.assertEqual(c.execute(f'SELECT dropoff_catalog FROM "{schema}".fixture_ride_itinerary WHERE ride_id=%s',
                                       (ride,)).fetchone(), ("Katy",))
            self.assertEqual(outside, [])
            # One offer, one completion and one capture, despite re-logins and any retry.
            for table, alias in (("offer", "o"), ("trip_completion", "t"), ("capture_journal", "t")):
                where = ("o.ride_id=%s" if alias == "o" else
                         f'r.ride_id=%s AND r.id=t.reservation_id')
                frm = f'"{schema}".{table} {alias}' + ("" if alias == "o" else f', "{schema}".reservation r')
                self.assertEqual(c.execute(f"SELECT count(*) FROM {frm} WHERE {where}", (ride,)).fetchone(),
                                 (1,), table)

    def test_session_role_and_access_controls(self):
        """#223 security acceptance for the driver UI: revocation, role/owner isolation, CSRF/Origin."""
        from playwright.sync_api import sync_playwright, expect
        client, pw, _ = self.staging()
        base = "http://" + client.host
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page(viewport=LAYOUTS["mobile"], device_scale_factor=1)
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))

            def call(action, body, csrf):
                # Same-origin fetch with the page's own cookie; optionally without the CSRF marker.
                return page.evaluate("""async ([a, b, c]) => { const h = {"Content-Type": "application/json"};
                    if (c) h.Authorization = "Bearer " + c; const r = await fetch("/pg-preview/" + a,
                    {method: "POST", headers: h, body: JSON.stringify(b), credentials: "same-origin"});
                    return [r.status, await r.json()]; }""", [action, body, csrf])

            def sign_in(name):
                page.select_option("#username", name)
                page.fill("#password", pw[name])
                page.click("button[type=submit]")
                expect(page.locator("#message")).to_contain_text("Signed in.")
                return page.evaluate("csrf")

            page.goto(base + "/driver")
            marker = sign_in("driver_one")
            expect(page.locator("#vehicle-status li")).to_have_count(1)
            # Role isolation: a driver session can't use passenger reads; nothing the page stores is secret.
            self.assertEqual(call("history", {"limit": 5}, marker)[0], 403)
            self.assertEqual(call("passenger_ride", {"ride_id": uid()}, marker)[0], 403)
            self.assertEqual(page.evaluate("[localStorage.length, sessionStorage.length, document.cookie]"), [0, 0, ""])
            # Ownership: another driver's or an unknown ride is not readable.
            self.assertEqual(call("driver_ride", {"ride_id": uid()}, marker)[0], 404)
            # CSRF: the HttpOnly cookie alone is not enough.
            self.assertIn(call("driver_dashboard", {"closed_limit": 10, "closed_before": None}, None)[0], (401, 403))
            # Unknown action or extra field: refused, not ignored.
            self.assertEqual(call("driver_earnings", {}, marker)[0], 404)
            self.assertEqual(call("driver_dashboard", {"closed_limit": 10, "closed_before": None, "driver_id": uid()},
                                  marker)[0], 400)
            # Cross-origin request with the cookie: refused by the Origin check.
            self.assertEqual(client.http("/pg-preview/driver_dashboard", {"closed_limit": 10, "closed_before": None},
                                         client.login("driver_two", pw["driver_two"]),
                                         headers={"Origin": "http://evil.example"})[0], 403)
            # Revocation: the same driver signing in elsewhere rotates this session. The next action
            # returns the page to sign-in, says why, and clears every driver panel.
            client.login("driver_one", pw["driver_one"])
            page.click("#refresh-dash")
            expect(page.locator("#signin")).to_be_visible()
            expect(page.locator("#app")).to_be_hidden()
            expect(page.locator("#message")).to_contain_text("Your session ended")
            for panel in ("#vehicle-status li", "#trips li", "#schedule li", "#invites .invite"):
                expect(page.locator(panel)).to_have_count(0)
            self.assertEqual(call("driver_dashboard", {"closed_limit": 10, "closed_before": None}, marker)[0], 401)
            # Sign-out revokes too: the old marker and cookie stop working.
            marker = sign_in("driver_one")
            page.click("#logout")
            expect(page.locator("#signin")).to_be_visible()
            self.assertEqual(call("driver_vehicles", {}, marker)[0], 401)
            self.assertEqual(errors, [])
            browser.close()

    def business(self, layout, driver_name):
        """#221 B screens: settings, invite code, customers, proposals, duplicates refused, real PG rows."""
        from playwright.sync_api import sync_playwright, expect
        from zoneinfo import ZoneInfo
        client, pw, schema = self.staging()
        rider = client.login("rider_one", pw["rider_one"])
        shots = os.environ.get("RIDEGURU_E2E_SHOTS")
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page(viewport=LAYOUTS[layout], device_scale_factor=1, timezone_id="Europe/London")
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("dialog", lambda d: d.accept())

            def check(name):
                width = page.evaluate("[document.documentElement.scrollWidth, window.innerWidth]")
                self.assertLessEqual(width[0], width[1], f"{layout} {name}: horizontal overflow {width}")
                # Row text stays readable next to its button (no one-character-wide columns).
                narrow = page.evaluate("""Math.min(1e9, ...[...document.querySelectorAll('ul.plain li > span')]
                    .filter(e => e.offsetParent).map(e => e.getBoundingClientRect().width))""")
                self.assertGreater(narrow, 120, f"{layout} {name}: squeezed list text ({narrow}px)")
                if shots:
                    Path(shots).mkdir(parents=True, exist_ok=True)
                    page.screenshot(path=f"{shots}/{layout}-biz-{name}.png", full_page=True)

            page.goto("http://" + client.host + "/driver")
            page.select_option("#username", driver_name)
            page.fill("#password", pw[driver_name])
            page.click("button[type=submit]")
            expect(page.locator("#biz-pill")).to_have_text("Not set up")
            expect(page.locator("#biz-more")).to_be_hidden()
            # Settings: every day, the whole day, own customers only.
            page.fill("#biz-name", "Synthetic Airport Rides")
            for box in page.locator("#biz-workdays input").all():
                box.check()
            page.fill("#biz-start", "00:00")
            page.fill("#biz-end", "23:59")
            page.select_option("#biz-market", "OWN_ONLY")
            page.click("#biz-save")
            expect(page.locator("#biz-pill")).to_have_text("Active")
            expect(page.locator("#biz-summary")).to_contain_text("0 active customers · own customers only")
            # Invite code: shown once, then used by the passenger (HTTP, explicit consent).
            page.click("#issue-code")
            expect(page.locator("#invite-code")).to_be_visible()
            code = page.inner_text("#invite-code")
            expect(page.locator("#invite-note")).to_contain_text("Shown once")
            client.run("join", {"key": uid(), "code": code, "consent": True}, rider)
            page.click("#refresh-biz")
            expect(page.locator("#customers li[data-rider]")).to_have_count(1)
            row = page.locator("#customers li[data-rider]")
            row.locator(".note").fill("Airport regular")
            row.locator(".save-note").click()
            expect(page.locator("#message")).to_have_text("Note saved.")
            expect(page.locator("#prop-rider")).to_contain_text("Airport regular")
            check("01-customers")
            # Proposal for tomorrow 10:00 Houston, entered from a browser in London time.
            day = (datetime.now(ZoneInfo("America/Chicago")).date() + timedelta(days=1)).isoformat()
            page.fill("#prop-start", day + "T10:00")
            page.fill("#prop-fare", "45.00")
            page.locator("#propose").dblclick()               # a double tap sends one command
            expect(page.locator("#proposals li[data-proposal]")).to_have_count(1)
            page.click("#propose")                            # the identical form again replays, never duplicates
            expect(page.locator("#message")).to_have_text("Already sent: this proposal exists.")
            expect(page.locator("#proposals li[data-proposal]")).to_have_count(1)
            expect(page.locator("#proposals")).to_contain_text("Waiting for customer")
            expect(page.locator("#proposals")).to_contain_text("10:00 AM")   # shown in Houston time
            expect(page.locator("#proposals")).to_contain_text("$45.00")
            check("02-proposed")
            # The passenger accepts: the page shows a requested ride, not a booking or payment.
            proposal = client.run("passenger_proposals", {}, rider)
            proposal = (proposal if isinstance(proposal, list) else proposal["proposals"])[0]
            client.run("answer", {"key": uid(), "proposal": proposal["proposal_id"], "version": proposal["version"],
                                  "accept": True}, rider)
            page.click("#refresh-biz")
            expect(page.locator("#proposals")).to_contain_text("Accepted · ride requested")
            expect(page.locator("#proposals button")).to_have_count(0)
            expect(page.locator("#upcoming")).to_contain_text("you only")
            expect(page.locator("#upcoming")).to_contain_text("requested, not booked yet")
            # A second proposal, withdrawn.
            page.fill("#prop-start", day + "T15:00")
            page.click("#propose")
            expect(page.locator("#proposals li[data-proposal]")).to_have_count(2)
            page.locator("#proposals button", has_text="Withdraw").click()
            expect(page.locator("#proposals")).to_contain_text("Withdrawn")
            check("03-answered")
            # Remove the customer (confirmed in a dialog).
            page.locator("#customers li[data-rider] .remove").click()
            expect(page.locator("#message")).to_have_text("Customer removed.")
            expect(page.locator("#biz-summary")).to_contain_text("0 active customers")
            self.assertEqual(errors, [])
            browser.close()
        with self.db.transaction(setup=True) as c:
            rows = c.execute(f'SELECT status, fare_cents, window_start FROM "{schema}".business_proposal ORDER BY window_start').fetchall()
            self.assertEqual([(r[0], r[1]) for r in rows], [("CONFIRMED", 4500), ("WITHDRAWN", 4500)])
            self.assertEqual(rows[0][2].astimezone(ZoneInfo("America/Chicago")).hour, 10)
            self.assertEqual(c.execute(f'SELECT note, status FROM "{schema}".business_customer').fetchall(),
                             [("Airport regular", "REMOVED")])
            self.assertEqual(c.execute(f'SELECT count(*) FROM "{schema}".business_invite_code').fetchone(), (1,))

    def test_desktop_business_screens(self):
        self.business("desktop", "driver_one")

    def test_mobile_business_screens(self):
        self.business("mobile", "driver_two")

    def test_desktop_driver_journey(self):
        self.journey("desktop", "driver_one", unconfirmed_capture=True)

    def test_mobile_driver_journey(self):
        self.journey("mobile", "driver_two")


def load_tests(loader, tests, pattern):
    return unittest.TestSuite(DriverBrowserJourney(n) for n in sorted(vars(DriverBrowserJourney))
                              if n.startswith("test_"))
