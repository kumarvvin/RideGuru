# SPDX-License-Identifier: AGPL-3.0-only
"""End-to-end browser journeys for the rider and driver app at /app.

These drive a real local server with headless Chromium on a phone-sized
screen, the way a rider and a driver would. Synthetic data only; every run
uses a fresh temporary database.

Setup (developer machines only, not a runtime dependency):
    python -m pip install playwright
    python -m playwright install chromium     # or set RIDEGURU_CHROME to a Chrome binary

Run:
    python scripts/app_e2e.py              # every journey (about 10 minutes)
    python scripts/app_e2e.py --list
    python scripts/app_e2e.py city_retry   # one journey

Journeys that start a trip wait for the real pickup time, because the
backend only allows a start from the pickup time.
"""
import argparse
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None

REVIEWER = ("reviewer-one", "synthetic-review-pass-1")
PASSWORD = "synthetic-pass-0001"


class JourneyFailed(AssertionError):
    pass


def check(condition, message):
    if not condition:
        raise JourneyFailed(message)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@contextmanager
def server(pilot):
    """Start community_local.py (demo) or pilot_local.py (signed in) on a temp database."""
    folder = tempfile.TemporaryDirectory()
    db = str(Path(folder.name) / "e2e.sqlite3")
    port = free_port()
    env = {**os.environ, "AERO_COMMUNITY_TICK_SECONDS": "5"}
    if pilot:
        from backend.community_store import SQLiteMarket
        SQLiteMarket(db, mode="pilot").bootstrap_reviewer(*REVIEWER)
        env.update(AERO_PILOT_PORT=str(port), AERO_PILOT_DB=db)
        script = "pilot_local.py"
    else:
        env.update(AERO_COMMUNITY_PORT=str(port), AERO_COMMUNITY_DB=db)
        script = "community_local.py"
    proc = subprocess.Popen(
        [sys.executable, "-B", script],
        cwd=ROOT,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    base = f"http://127.0.0.1:{port}"
    try:
        for _ in range(100):
            try:
                urllib.request.urlopen(base + "/health", timeout=1)
                break
            except OSError:
                time.sleep(0.1)
        else:
            raise RuntimeError("Server did not start")
        yield base
    finally:
        proc.terminate()
        proc.wait(timeout=5)
        errors = proc.stderr.read().decode(errors="replace")
        folder.cleanup()
        if "Traceback" in errors:
            raise JourneyFailed("Server error:\n" + errors[-1500:])


def api(base, path, body=None, token=None):
    """Reviewer-side calls the app doesn't make (approvals, flight observations)."""
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(base + path, data=data, headers=headers, method="POST" if body is not None else "GET")
    try:
        with urllib.request.urlopen(request) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as e:
        raise JourneyFailed(f"{path}: HTTP {e.code} {e.read()[:200]!r}")


class Screen:
    """One person's phone: a browser context plus small helpers."""

    def __init__(self, browser, base, name):
        self.name = name
        self.errors = []
        context = browser.new_context(viewport={"width": 390, "height": 844})
        self.page = context.new_page()
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))
        self.page.on("dialog", lambda d: d.accept())
        self.page.goto(base + "/app")
        self.page.wait_for_selector("h1")

    def tap(self, label):
        self.page.get_by_role("button", name=re.compile(re.escape(label))).first.click()
        time.sleep(1.3)

    def tab(self, label):
        self.page.click(f'nav.tabs button:has-text("{label}")')
        time.sleep(1.3)

    def text(self):
        return re.sub(r"\s*\n\s*", " | ", self.page.inner_text("#view"))

    def toast(self):
        box = self.page.locator("#toast")
        return box.inner_text() if box.is_visible() else ""

    def as_demo(self, label):
        self.page.click("#who")
        self.page.click(f'.choice:has-text("{label}")')
        time.sleep(1.3)

    def sign_up(self, username, driver=False):
        self.tap("Create a test account")
        if driver:
            self.tap("I'm a driver")
        self.page.fill("#username", username)
        self.page.fill("#password", PASSWORD)
        self.tap("Create account")

    def set_time(self, selector, minutes_from_now):
        self.page.evaluate(
            """([sel, m]) => {
              const d = new Date(Date.now() + m * 60000);
              d.setSeconds(0, 0);
              d.setMinutes(d.getMinutes() - d.getTimezoneOffset());
              const input = document.querySelector(sel);
              input.value = d.toISOString().slice(0, 16);
              input.dispatchEvent(new Event("change"));
            }""",
            [selector, minutes_from_now],
        )


def wait_until_start_allowed(driver, timeout_s=600):
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        driver.tab("Today")
        driver.tab("Rides")
        if not driver.page.get_by_role("button", name=re.compile("Start trip")).first.is_disabled():
            return
        time.sleep(10)
    raise JourneyFailed("Start trip never became available")


# ---------------------------------------------------------------- journeys


def demo_ride(browser, log):
    """Demo identities: book, offer, accept, en route, arrive, PIN, start, complete, earnings."""
    with server(pilot=False) as base:
        app = Screen(browser, base, "demo")
        app.set_time("#pickup", 3)
        app.tap("Request offers")
        check("Ride requested" in app.toast(), "booking toast")
        app.as_demo("Driver A")
        app.page.fill("input[id^=fare-]", "55")
        app.tap("Send offer")
        check("Your offer: $55.00" in app.text(), "driver sees own offer")
        app.as_demo("Rider A")
        app.tab("Trips")
        app.tap("Accept for $63.65")
        app.as_demo("Driver A")
        app.tab("Rides")
        app.tap("Start driving to pickup")
        app.tap("I've arrived")
        app.as_demo("Rider A")
        app.tab("Trips")
        app.tap("The car matches")
        pin = app.page.inner_text(".pin strong")
        check(re.fullmatch(r"[0-9]{6}", pin), "six-digit PIN")
        app.as_demo("Driver A")
        app.tab("Rides")
        wait_until_start_allowed(app)
        app.page.fill("input[id^=pin-]", pin)
        app.tap("Start trip")
        app.tap("Complete trip")
        app.tab("Earnings")
        check("$55.00" in app.text(), "earnings show the fare")
        app.as_demo("Rider A")
        app.tab("Trips")
        check("Completed" in app.text() and "$63.65" in app.text(), "rider past ride")
        check(not app.errors, app.errors)
        log("full demo ride completed; rider paid $63.65, driver earned $55.00")


def city_retry(browser, log):
    """City round trip whose first response is lost, then a page reload: exactly two rides."""
    with server(pilot=False) as base:
        app = Screen(browser, base, "city")

        def fill():
            app.tap("City ride")
            app.page.select_option("#from-area", "Katy")
            time.sleep(0.5)
            app.page.select_option("#to-area", "Downtown")
            time.sleep(0.5)
            app.set_time("#pickup", 2 * 24 * 60)
            app.tap("Round trip")
            app.set_time("#back", 2 * 24 * 60 + 8 * 60)

        fill()

        def lose(route):
            route.fetch()
            route.abort()

        app.page.route("**/itineraries", lose)
        app.page.get_by_role("button", name=re.compile("Request offers")).first.click()
        try:
            app.page.wait_for_function(
                "() => { const t = document.getElementById(\"toast\"); return !t.hidden && t.textContent.includes(\"couldn't confirm\"); }", timeout=10000)
        except Exception:
            raise JourneyFailed("uncertain result message not shown; toast was: " + app.toast())
        app.page.unroute("**/itineraries")
        app.page.reload()
        app.page.wait_for_selector("h1")
        fill()
        app.tap("Request offers for both rides")
        rides = app.page.evaluate("""async () => (await (await fetch("/requests",
            { headers: { "X-Demo-Actor": "rider-a" } })).json()).length""")
        check(rides == 2, f"expected 2 rides after a lost response and reload, got {rides}")
        check(not app.errors, app.errors)
        log("lost response + reload created exactly 2 rides")


def ride_back_confirmation(browser, log):
    """After a completed drop-off, finding a ride back needs a fresh 'still at the airport'."""
    with server(pilot=False) as base:
        app = Screen(browser, base, "ride-back")
        app.set_time("#pickup", 3)
        app.tap("Request offers")
        app.as_demo("Driver A")
        app.page.fill("input[id^=fare-]", "55")
        app.tap("Send offer")
        app.as_demo("Rider A")
        app.tab("Trips")
        app.tap("Accept for")
        app.as_demo("Driver A")
        app.tab("Rides")
        app.tap("Start driving to pickup")
        app.tap("I've arrived")
        app.as_demo("Rider A")
        app.tab("Trips")
        app.tap("The car matches")
        pin = app.page.inner_text(".pin strong")
        app.as_demo("Driver A")
        wait_until_start_allowed(app)
        app.page.fill("input[id^=pin-]", pin)
        app.tap("Start trip")
        app.tap("Complete trip")
        app.tab("Today")
        app.tab("Rides")
        app.page.click('summary:has-text("Find a ride back")')
        time.sleep(0.5)
        box = app.page.locator("input[id^=ret-here-]")
        button = app.page.get_by_role("button", name="Check return rides")
        check(box.count() == 1 and not box.is_checked(), "confirmation shown unticked")
        check(button.is_disabled(), "check disabled until confirmed")
        sent = []
        app.page.on("request", lambda r: sent.append(json.loads(r.post_data)) if r.url.endswith("/return-plan") else None)
        box.check()
        time.sleep(1.3)
        app.page.get_by_role("button", name="Check return rides").click()
        time.sleep(1.5)
        check(sent and sent[-1]["at_airport_if_completed"] is True, "confirmation sent only after ticking")
        check(not app.errors, app.errors)
        log("completed drop-off required an explicit 'still at the airport'")


def signed_in_requirements_and_delay(browser, log):
    """Signed in: XL + child seat + wheelchair + stop reach the driver; a flight delay needs driver ack."""
    with server(pilot=True) as base:
        rider = Screen(browser, base, "rider")
        driver = Screen(browser, base, "driver")
        driver.sign_up("driver-xl", driver=True)
        driver.page.select_option("#ob-vehicle", "XL")
        time.sleep(0.5)
        driver.tap("More child seats")
        driver.page.check("#ob-wheel")
        driver.tap("Submit test documents")
        reviewer = api(base, "/auth/login", {"username": REVIEWER[0], "password": REVIEWER[1]})["token"]
        queued = api(base, "/onboarding-queue", token=reviewer)[0]
        api(base, f"/onboarding/{queued['driver_id']}/decision", {
            "request_id": "e2e-approve-0001", "expected_version": queued["version"],
            "decision": "APPROVE", "reason": "SYNTHETIC_DOCUMENT_CHECKED"}, reviewer)
        time.sleep(6)
        driver.page.get_by_role("switch").click()
        time.sleep(1.3)

        rider.sign_up("rider-xl")
        rider.page.select_option("#vehicle", "XL")
        time.sleep(0.6)
        rider.tap("More riders")
        rider.page.click('summary:has-text("Extras")')
        time.sleep(0.4)
        rider.tap("More child seats")
        rider.page.check("#wheelchair")
        time.sleep(0.6)
        rider.tap("Add a stop on the way")
        rider.page.select_option("#stop-min-0", "15")
        rider.set_time("#pickup", 120)
        rider.tap("Request offers")
        time.sleep(6)
        shown = driver.text()
        for need in ("XL", "1 child seat", "Wheelchair accessible", "Food stop · 15 min"):
            check(need in shown, f"driver invitation missing {need!r}")
        driver.page.fill("input[id^=fare-]", "80")
        driver.tap("Send offer")
        rider.tab("Trips")
        rider.tap("Accept and pay")
        log("driver saw XL, child seat, wheelchair and food stop before offering")

        rider.tab("Book")
        rider.tap("From airport")
        rider.page.select_option("#vehicle", "XL")
        time.sleep(0.4)
        rider.set_time("#pickup", 4)
        rider.tap("Request offers")
        driver.tab("Today")
        time.sleep(5)
        driver.tab("Today")
        driver.page.locator("input[id^=fare-]").first.fill("50")
        driver.tap("Send offer")
        rider.tab("Trips")
        rider.page.get_by_role("button", name=re.compile("Accept and pay")).first.click()
        time.sleep(1.5)
        rider.page.locator('summary:has-text("Add your flight")').first.click()
        time.sleep(0.4)
        rider.page.locator("input[id^=flight-ref-]").first.fill("TEST-1234")
        rider.set_time("input[id^=flight-at-]", -25)
        rider.page.locator("select[id^=flight-buffer-]").first.select_option("15")
        rider.tap("Save flight")
        plan = api(base, "/flight-plans", token=reviewer)[0]
        now = datetime.now(timezone.utc)
        api(base, f"/requests/{plan['ride_id']}/flight-observation", {
            "request_id": "e2e-observation-1", "expected_version": plan["generation"],
            "flight_ref": plan["flight_ref"], "airport": plan["airport"],
            "scheduled_at": plan["scheduled_at"], "generation": plan["generation"],
            "observed_at": (now - timedelta(minutes=1)).isoformat(), "status": "DELAYED",
            "estimated_at": (now - timedelta(minutes=8)).isoformat()}, reviewer)
        rider.page.reload()
        rider.page.wait_for_selector("h1")
        rider.tab("Trips")
        rider.tap("Move pickup to")
        check("Waiting for your driver to confirm" in rider.text(), "rider waits for driver")
        check("Show my PIN" not in rider.text(), "no PIN before driver confirms")
        driver.tab("Today")
        driver.tab("Rides")
        check("pickup moved" in driver.text(), "driver sees the change")
        check("Start driving" not in driver.text(), "approach hidden until confirmed")
        driver.tap("I can make")
        driver.tap("Start driving to pickup")
        driver.tap("I've arrived")
        rider.tab("Book")
        rider.tab("Trips")
        rider.tap("The car matches")
        pin = rider.page.inner_text(".pin strong")
        wait_until_start_allowed(driver)
        driver.page.locator("input[id^=pin-]").first.fill(pin)
        driver.tap("Start trip")
        driver.tap("Complete trip")
        check("Trip complete" in driver.toast(), "trip completed")
        check(not rider.errors and not driver.errors, rider.errors + driver.errors)
        log("flight delay -> later pickup -> driver ack -> PIN -> start -> complete")


JOURNEYS = {
    "city_retry": city_retry,
    "demo_ride": demo_ride,
    "ride_back_confirmation": ride_back_confirmation,
    "signed_in": signed_in_requirements_and_delay,
}


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("names", nargs="*", help="journeys to run (default: all)")
    parser.add_argument("--list", action="store_true")
    args = parser.parse_args()
    if args.list:
        for name, fn in JOURNEYS.items():
            print(f"{name}: {fn.__doc__}")
        return 0
    if sync_playwright is None:
        print("Playwright isn't installed. See the setup notes at the top of this file.")
        return 2
    unknown = [n for n in args.names if n not in JOURNEYS]
    if unknown:
        parser.error("unknown journey: " + ", ".join(unknown))
    failed = 0
    with sync_playwright() as p:
        chrome = os.environ.get("RIDEGURU_CHROME")
        browser = p.chromium.launch(executable_path=chrome) if chrome else p.chromium.launch()
        for name in args.names or JOURNEYS:
            started = time.time()
            try:
                JOURNEYS[name](browser, lambda msg: print(f"  {msg}"))
                print(f"PASS {name} ({time.time() - started:.0f}s)")
            except Exception as e:
                failed += 1
                print(f"FAIL {name}: {e}")
        browser.close()
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
