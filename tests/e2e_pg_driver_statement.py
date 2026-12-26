# SPDX-License-Identifier: AGPL-3.0-only
"""#235 driver earnings statement on real PostgreSQL 16, Redis 7 and Chromium (desktop and 390px).

The seeded ride is a real completed, captured test ride. The statement shows booked fare, captured
test gross and not-yet-captured from canonical evidence, and says deductions, net and settlement are
not recorded rather than inventing them. Other roles and drivers get nothing.
"""
import os
from pathlib import Path
import unittest

from e2e_pg_admin_console import LAYOUTS, StaffConsoleBrowser


class DriverStatementBrowser(StaffConsoleBrowser):
    def test_statement_figures_states_and_isolation(self):
        from playwright.sync_api import sync_playwright, expect
        runtime, host, port, pw = self.runtime()
        self.seed(runtime, host, port, pw)
        base = "http://" + host
        shots = os.environ.get("RIDEGURU_E2E_SHOTS")
        with sync_playwright() as p:
            browser = p.chromium.launch()
            for layout in ("desktop", "mobile"):
                page = browser.new_page(viewport=LAYOUTS[layout], device_scale_factor=1)
                outside = []
                page.on("request", lambda r: r.url.startswith("http") and not r.url.startswith(base + "/")
                        and outside.append(r.url))
                page.goto(base + "/driver")
                page.select_option("#username", "driver_one")
                page.fill("#password", pw["driver_one"])
                page.click("button[type=submit]")
                expect(page.locator("#app")).to_have_attribute("data-ready", "true")
                totals = page.locator("#st-totals")
                expect(page.locator("#st-period")).to_contain_text("(Houston) · 1 completed ride.")
                for text in ("Booked fares (gross)$75.00", "Captured (test)$75.00", "Not yet captured$0.00",
                             "DeductionsNot recorded", "NetUnavailable", "SettlementNo payout recorded"):
                    expect(totals).to_contain_text(text)
                expect(page.locator("#st-items li")).to_have_count(1)
                expect(page.locator("#st-items li")).to_have_attribute("data-state", "CAPTURED_TEST")
                expect(page.locator("#st-items")).to_contain_text("captured (test)")
                expect(page.locator("#st-items")).to_contain_text("$75.00")
                # A future-only period has no rides; a reversed period is refused with a plain message.
                page.fill("#st-from", "2099-01-01")
                page.fill("#st-to", "2099-01-02")
                page.click("#st-show")
                expect(page.locator("#st-items")).to_have_text("No completed rides in this period.")
                expect(totals).to_contain_text("Booked fares (gross)$0.00")
                page.fill("#st-from", "2099-01-03")
                page.click("#st-show")
                expect(page.locator("#message")).to_contain_text("Choose a valid period")
                if layout == "mobile":
                    self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), LAYOUTS["mobile"]["width"])
                if shots:
                    Path(shots).mkdir(parents=True, exist_ok=True)
                    page.fill("#st-from", "")
                    page.fill("#st-to", "")
                    page.click("#st-show")
                    expect(page.locator("#st-items li")).to_have_count(1)
                    page.locator("[data-screen=statement]").screenshot(path=f"{shots}/statement-{layout}.png")
                self.assertEqual(outside, [])
                page.close()

            # Isolation through the same request path: another driver sees none of it; a rider is refused.
            page = browser.new_page()
            page.goto(base + "/driver")
            page.select_option("#username", "driver_two")
            page.fill("#password", pw["driver_two"])
            page.click("button[type=submit]")
            expect(page.locator("#app")).to_have_attribute("data-ready", "true")
            expect(page.locator("#st-items")).to_have_text("No completed rides in this period.")
            expect(page.locator("#st-totals")).to_contain_text("Captured (test)$0.00")
            for name in ("rider_one",):
                result = page.evaluate("""async ([n,p])=>{await fetch('/pg-preview/logout',{method:'POST',credentials:'same-origin',
                    headers:{'Content-Type':'application/json',Authorization:'Bearer '+csrf},body:'{}'});
                    const l=await (await fetch('/pg-preview/login',{method:'POST',credentials:'same-origin',
                    headers:{'Content-Type':'application/json'},body:JSON.stringify({username:n,password:p})})).json();
                    const r=await fetch('/pg-preview/driver_statement',{method:'POST',credentials:'same-origin',
                    headers:{'Content-Type':'application/json',Authorization:'Bearer '+l.csrf},
                    body:JSON.stringify({from:null,to:null,limit:5,before:null})});return r.status;}""", [name, pw[name]])
                self.assertEqual(result, 403)


def load_tests(loader, tests, pattern):
    return unittest.TestSuite([DriverStatementBrowser("test_statement_figures_states_and_isolation")])


if __name__ == "__main__":
    unittest.main()
