# SPDX-License-Identifier: AGPL-3.0-only
"""Staff console (#228) in Chromium against the actual protected PostgreSQL/Redis runtime.

Real staging server, real staff fixtures and real ride, support, hold and ledger rows; no mocks.
Checks role isolation both ways: the console hides views a role lacks, and the server refuses them
even when the page's own request path is used directly.
"""
from datetime import datetime, timedelta, timezone
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import re
import secrets
from threading import Thread
import time
import unittest

import test_pg_redis_preview_http as preview
from backend.postgres_protected_preview import STAFF_FIXTURE_ROLES, _GARAGE_STAFF_FIELDS, _STAFF_FIELDS
from staging import Config, StagingServer

uid = preview.uid
PAGE = Path(__file__).resolve().parents[1] / "web" / "admin-pg.html"
LAYOUTS = {"desktop": {"width": 1280, "height": 800}, "mobile": {"width": 390, "height": 844}}
TABS = ["Overview", "Rides", "Drivers & riders", "Support", "Compliance", "Finance", "Team & audit"]
LEAD_TABS = TABS[:5] + ["Vehicle review"] + TABS[5:]          # drivers.verify: the #234 review queue


class StaticConsoleContract(unittest.TestCase):
    def test_console_calls_only_staff_contract_actions_and_keeps_no_secrets(self):
        text = PAGE.read_text()
        self.assertIn("SPDX-License-Identifier: AGPL-3.0-only", text)
        used = set(re.findall(r'api\("([a-z_]+)"', text)) - {"login", "logout"}
        self.assertTrue(used)
        # Staff catalog only: the read-only views plus the #234 vehicle review (the one decision).
        self.assertLessEqual(used, set(_STAFF_FIELDS) | set(_GARAGE_STAFF_FIELDS))
        self.assertEqual(used & set(_GARAGE_STAFF_FIELDS), {"vehicle_reviews", "review_vehicle"})
        for banned in ("localStorage", "sessionStorage", "document.cookie", "innerHTML", "outerHTML",
                       "insertAdjacentHTML", "document.write", "eval(", "new Function", "http://", "https://"):
            self.assertNotIn(banned, text, banned)


class StaffConsoleBrowser(preview.PreviewCompositionTests):
    def runtime(self):
        env = self._startup_env()
        staff = {name: secrets.token_hex(24) for name in STAFF_FIXTURE_ROLES}
        env["STAGING_PG_STAFF_TEST_PASSWORDS"] = json.dumps(staff)
        runtime = preview.open_preview_runtime(env)
        self.addCleanup(runtime.close)
        server = StagingServer(Config(0, "local", "127.0.0.1"), None, ".", pg_runtime=runtime)
        host = "127.0.0.1:" + str(server.server_port)
        server.config = Config(server.server_port, "local", host)
        Thread(target=server.serve_forever, daemon=True).start()

        def stop():
            server.shutdown()
            server.server_close()
        self.addCleanup(stop)
        return runtime, host, server.server_port, {**json.loads(env["STAGING_PG_TEST_PASSWORDS"]), **staff}

    def seed(self, runtime, host, port, pw):
        """One completed, captured ride, one passenger support case and one driver hold: all real rows."""
        def http(action, body, session=None):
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

        def login(name):
            status, data, cookie = http("login", {"username": name, "password": pw[name]})
            self.assertEqual(status, 200, data)
            return cookie.split(";")[0], data["csrf"]

        def run(action, body, session):
            status, data, _ = http(action, body, session)
            self.assertEqual(status, 200, (action, data))
            return data

        rider, driver = login("rider_one"), login("driver_one")
        start = datetime.now(timezone.utc) + timedelta(seconds=6)
        ride = run("request", {"key": uid(), "start": start.isoformat(),
                               "end": (start + timedelta(hours=1)).isoformat(), "seats": 2}, rider)["ride_id"]
        ctx = {"ride_id": ride, "version": 1}
        run("set_pickup", {**ctx, "pickup": "IAH", "mode": "NEARBY"}, rider)
        lease = run("enable", {"consent_seconds": 120, "online_seconds": 60}, driver)
        run("publish_catalog", {"location": "IAH", "epoch": lease["epoch"]}, driver)
        run("discover", {**ctx, "limit": 1}, rider)
        offer = run("offer", {**ctx, "key": uid(), "fare_cents": 7500}, driver)["offer_id"]
        run("reserve", {**ctx, "key": uid(), "offer_id": offer}, rider)
        vehicle = run("driver_vehicles", {}, driver)["vehicles"][0]["vehicle_id"]
        run("assign", {**ctx, "version": 2, "key": uid(), "vehicle_id": vehicle}, driver)
        run("arrive", {**ctx, "version": 3, "key": uid()}, driver)
        pin = run("issue_pickup_pin", {**ctx, "version": 4, "key": uid()}, rider)["pin"]
        time.sleep(max(0, (start - datetime.now(timezone.utc)).total_seconds()) + .05)
        run("start_ride", {**ctx, "version": 4, "key": uid(), "pin": pin}, driver)
        run("complete_ride", {**ctx, "version": 5, "key": uid()}, driver)
        case = runtime.preview._support.open_case(rider[0].split("=", 1)[1], uid(), "SERVICE", ride,
                                                  "Synthetic help with a lost umbrella")
        lead = login("staff_lead")
        holder = run("ops_ride", {"ride_id": ride}, lead)["assignments"][0]["driver_id"]
        runtime.preview._support.place_hold(lead[0].split("=", 1)[1], uid(), holder, "SAFETY_REVIEW", vehicle=vehicle)
        run("logout", {}, lead)
        return ride, case["case_id"]

    def sign_in(self, page, name, password):
        from playwright.sync_api import expect
        page.select_option("#username", name)
        page.fill("#password", password)
        page.click("button[type=submit]")
        expect(page.locator("#app")).to_have_attribute("data-ready", "true")

    def visible_tabs(self, page):
        return [t for t in page.locator("nav.tabs button:visible").all_inner_texts()]

    def refused(self, page, action, body):
        # The console's own request path, used directly: the server must refuse what the role lacks.
        return page.evaluate("([a,b])=>api(a,b).then(()=>'allowed',e=>e.message)", [action, body])

    def no_overflow(self, page):
        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), LAYOUTS["mobile"]["width"])

    def test_staff_console_roles_desktop_and_phone(self):
        from playwright.sync_api import sync_playwright, expect
        runtime, host, port, pw = self.runtime()
        ride, case_id = self.seed(runtime, host, port, pw)
        base = "http://" + host
        shots = os.environ.get("RIDEGURU_E2E_SHOTS")
        with sync_playwright() as p:
            browser = p.chromium.launch()

            def open_page(layout):
                page = browser.new_page(viewport=LAYOUTS[layout], device_scale_factor=1)
                outside = []
                page.on("request", lambda r: r.url.startswith("http") and not r.url.startswith(base + "/")
                        and outside.append(r.url))
                page.goto(base + "/admin")
                return page, outside

            def check(page, name):
                if shots:
                    Path(shots).mkdir(parents=True, exist_ok=True)
                    page.screenshot(path=f"{shots}/admin-{name}.png", full_page=True)

            # A ride account is refused by the console.
            page, outside = open_page("desktop")
            page.select_option("#username", "staff_lead")
            page.evaluate("document.querySelector('#username').add(new Option('rider_two','rider_two'))")
            page.select_option("#username", "rider_two")
            page.fill("#password", pw["rider_two"])
            page.click("button[type=submit]")
            expect(page.locator("#message")).to_contain_text("This is the staff console")
            expect(page.locator("#app")).to_be_hidden()

            # Lead, desktop: every view, real rows.
            self.sign_in(page, "staff_lead", pw["staff_lead"])
            expect(page.locator("#role-label")).to_have_text("Operations lead")
            self.assertEqual(self.visible_tabs(page), LEAD_TABS)
            expect(page.locator("#mode-pill")).to_have_text("Read-only · vehicle review")
            expect(page.locator("#ov-tiles")).to_contain_text("Rides1")
            expect(page.locator("#ov-tiles")).to_contain_text("Held reservations0")   # completed: no held seats
            # The seeded hold is on driver_one's only vehicle: compliance hold counted, driver not dispatchable.
            expect(page.locator("#ov-tiles")).to_contain_text("Compliance holds1 on 1 driver")
            expect(page.locator("#ov-tiles")).to_contain_text("Drivers eligible now1 of 2")
            expect(page.locator("#ov-phases")).to_contain_text("Completed")
            check(page, "desktop-overview")
            page.click("nav.tabs >> text=Rides")
            expect(page.locator("#rides li")).to_have_count(1)
            expect(page.locator("#rides-summary")).to_have_text("Showing 1 of 1, newest first.")
            page.locator("#rides li button").click()
            detail = page.locator("#ride-detail")
            expect(detail).to_contain_text("Completed")
            expect(detail).to_contain_text("$75.00")
            expect(detail).to_contain_text("completed test")
            page.select_option("#ride-status", "REQUESTED")
            page.click("#ride-search")
            expect(page.locator("#rides")).to_contain_text("No rides match.")
            page.click("nav.tabs >> text=Drivers & riders")
            expect(page.locator("#drivers li")).to_have_count(2)
            expect(page.locator("#drivers")).to_contain_text("not dispatchable now")
            expect(page.locator("#drivers")).to_contain_text("0/1 vehicles dispatchable · 1 compliance hold · 0 held reservations")
            expect(page.locator("#drivers")).to_contain_text("dispatchable now")
            expect(page.locator("#riders li")).to_have_count(2)
            page.click("nav.tabs >> text=Support")
            expect(page.locator("#cases li")).to_have_count(1)
            page.locator("#cases li button").click()
            expect(page.locator("#case-detail")).to_contain_text("Synthetic help with a lost umbrella")
            page.click("nav.tabs >> text=Compliance")
            expect(page.locator("#holds")).to_contain_text("safety review")
            page.click("nav.tabs >> text=Finance")
            expect(page.locator("#fin-tiles")).to_contain_text("Collected (gross)$75.00")
            expect(page.locator("#fin-journal")).to_contain_text("Journal balanced")
            expect(page.locator("#fin-rides li")).to_have_count(1)
            expect(page.locator("#fin-rides")).to_contain_text("payout not modelled")
            expect(page.locator("#fin-exceptions")).to_contain_text("No exceptions")
            check(page, "desktop-finance")
            page.click("nav.tabs >> text=Team & audit")
            expect(page.locator("#roster li")).to_have_count(5)
            expect(page.locator("#audit")).to_contain_text("staff.hold")
            # Session ends elsewhere (sign-out from this cookie): the next view asks to sign in again.
            page.evaluate("fetch('/pg-preview/logout',{method:'POST',credentials:'same-origin',"
                          "headers:{'Content-Type':'application/json',Authorization:'Bearer '+csrf},body:'{}'})")
            page.click("nav.tabs >> text=Overview")
            expect(page.locator("#message")).to_contain_text("Your session ended")
            expect(page.locator("#signin")).to_be_visible()
            self.assertEqual(outside, [])

            # Operations, phone: operations views only; finance/support/holds/audit refused by the server.
            page, outside = open_page("mobile")
            self.sign_in(page, "staff_operations", pw["staff_operations"])
            self.assertEqual(self.visible_tabs(page), TABS[:3])
            expect(page.locator("#ov-tiles")).to_contain_text("Rides1")
            self.no_overflow(page)
            check(page, "mobile-operations")
            for action, body in (("finance_summary", {"query": {}}), ("support_queue", {"filters": {}, "limit": 5, "offset": 0}),
                                 ("compliance_holds", {"driver": None, "active_only": True, "limit": 5}),
                                 ("staff_audit", {"limit": 5, "before": None, "target": None})):
                self.assertEqual(self.refused(page, action, body), "Your role can't see this view.", action)
            self.assertEqual(self.refused(page, "support_detail", {"case_id": case_id}), "That case isn't visible to your role.")
            page.click("nav.tabs >> text=Rides")
            page.locator("#rides li button").click()
            expect(page.locator("#ride-detail")).to_contain_text("$75.00")
            self.no_overflow(page)
            self.assertEqual(outside, [])

            # Treasurer, phone: finance and the support queue (finance escalations), not other cases or holds.
            page, outside = open_page("mobile")
            self.sign_in(page, "staff_treasurer", pw["staff_treasurer"])
            self.assertEqual(self.visible_tabs(page), ["Overview", "Rides", "Drivers & riders", "Support", "Finance"])
            # Quick taps: Support chosen while Finance is still loading opens next, not dropped.
            page.click("nav.tabs >> text=Finance")
            page.click("nav.tabs >> text=Support")
            expect(page.locator("#cases")).to_have_text("No cases match.")   # only finance escalations
            expect(page.locator("[data-view=support]")).to_be_visible()
            page.click("nav.tabs >> text=Finance")
            expect(page.locator("#fin-tiles")).to_contain_text("$75.00")
            self.no_overflow(page)
            check(page, "mobile-finance")
            page.click("nav.tabs >> text=Support")
            expect(page.locator("#cases")).to_have_text("No cases match.")
            expect(page.locator("#case-detail")).to_be_hidden()
            self.assertEqual(self.refused(page, "support_detail", {"case_id": case_id}), "That case isn't visible to your role.")
            self.assertEqual(self.refused(page, "staff_roster", {"limit": 5, "after": None}), "Your role can't see this view.")

            # Support agent: cases yes; finance, holds and team no.
            page, outside = open_page("desktop")
            self.sign_in(page, "staff_support", pw["staff_support"])
            self.assertEqual(self.visible_tabs(page), ["Overview", "Rides", "Drivers & riders", "Support"])
            page.click("nav.tabs >> text=Support")
            page.locator("#cases li button").click()
            expect(page.locator("#case-detail")).to_contain_text("lost umbrella")
            self.assertEqual(self.refused(page, "finance_summary", {"query": {}}), "Your role can't see this view.")

            # Auditor: every view, read-only.
            page, outside = open_page("mobile")
            self.sign_in(page, "staff_auditor", pw["staff_auditor"])
            self.assertEqual(self.visible_tabs(page), TABS)
            expect(page.locator("#mode-pill")).to_have_text("Read-only")
            self.assertEqual(self.refused(page, "vehicle_reviews", {"limit": 5}), "Your role can't see this view.")
            page.click("nav.tabs >> text=Team & audit")
            expect(page.locator("#audit")).to_contain_text("staff.hold")
            self.no_overflow(page)
            self.assertEqual(outside, [])

    def test_admin_page_served_only_with_staff_mode(self):
        runtime, host, port, _ = self.runtime()
        conn = HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("GET", "/admin", headers={"Host": host})
        r = conn.getresponse()
        body = r.read()
        conn.close()
        self.assertEqual(r.status, 200)
        self.assertIn(b"Staff console", body)
        conn = HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("GET", "/admin", headers={"Host": "wrong.invalid"})
        self.assertEqual(conn.getresponse().status, 403)
        conn.close()


def load_tests(loader, tests, pattern):
    # Only this module's tests, not the inherited runtime tests of the base class.
    suite = unittest.TestSuite(StaffConsoleBrowser(n) for n in sorted(vars(StaffConsoleBrowser)) if n.startswith("test_"))
    suite.addTests(loader.loadTestsFromTestCase(StaticConsoleContract))
    return suite


if __name__ == "__main__":
    unittest.main()
