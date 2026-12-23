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

The mobile_* journeys use the phone app's web build: run
`npx expo export --platform web --output-dir dist` in mobile/ first.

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
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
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


class _FakePhoton(BaseHTTPRequestHandler):
    """A local stand-in for the address search, so journeys never depend on the internet."""

    def do_GET(self):
        if self.path.startswith("/route/v1/driving/"):
            # #86: a stand-in road route planner (OSRM's answer shape): an L-shaped route along the synthetic grid.
            (lo1, la1), (lo2, la2) = [tuple(map(float, p.split(","))) for p in self.path.split("/")[4].split("?")[0].split(";")]
            line = [[lo1, la1], [lo1, (la1 + la2) / 2], [lo2, (la1 + la2) / 2], [lo2, la2]]
            meters = (abs(la2 - la1) + abs(lo2 - lo1)) * 111000
            body = json.dumps({"code": "Ok", "routes": [{"distance": meters, "duration": meters / 15, "geometry": {"type": "LineString", "coordinates": line}}]}).encode()
        else:
            body = json.dumps(PHOTON_SAMPLE if "q=" in self.path else {"features": PHOTON_SAMPLE["features"][:1]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


_PHOTON = None


def fake_photon_url():
    global _PHOTON
    if _PHOTON is None:
        _PHOTON = ThreadingHTTPServer(("127.0.0.1", 0), _FakePhoton)
        threading.Thread(target=_PHOTON.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{_PHOTON.server_port}"


@contextmanager
def server(pilot, roads=False):
    """Start community_local.py (demo) or pilot_local.py (signed in) on a temp database.
    roads=True: use the local stand-in road route planner (OSRM answer shape)."""
    folder = tempfile.TemporaryDirectory()
    db = str(Path(folder.name) / "e2e.sqlite3")
    port = free_port()
    env = {**os.environ, "AERO_COMMUNITY_TICK_SECONDS": "5", "RIDEGURU_GEOCODERS": "photon", "RIDEGURU_PHOTON_URL": fake_photon_url()}
    if roads:
        env["RIDEGURU_OSRM_URL"] = fake_photon_url()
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

    def __init__(self, browser, base, name, where_to=False):
        self.name = name
        self.errors = []
        context = browser.new_context(viewport={"width": 390, "height": 844})
        if not where_to:
            # Older journeys book with the test-place form; "Where to?" has its own journey.
            context.add_init_script("try { localStorage.setItem('rg.book', 'places') } catch (e) {}")
        if os.environ.get("RIDEGURU_E2E_MAP") in ("local", "off"):
            # #86: run any journey with the chosen trip map (the default is the plain drawing).
            context.add_init_script("try { localStorage.setItem('rg.map', %r) } catch (e) {}" % os.environ["RIDEGURU_E2E_MAP"])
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
        app.tap("Accept for $61.00")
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
        check("$51.95" in app.text(), "earnings show the fare less the 5% in-app fee")
        check("Your RideGuru subscription" in app.text() and "Free until" in app.text(), "first trip starts the free month")
        app.as_demo("Rider A")
        app.tab("Trips")
        check("Completed" in app.text() and "$61.00" in app.text(), "rider past ride")
        check(not app.errors, app.errors)
        log("full demo ride completed; rider paid $61.00 in the app, driver earned $51.95 after the 5% fee")


def city_retry(browser, log):
    """City round trip whose first response is lost, then a page reload: exactly two rides."""
    with server(pilot=False) as base:
        app = Screen(browser, base, "city")

        def fill():
            app.tap("City ride")
            app.tap("Schedule")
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


# ---------------------------------------------------------------- the phone app (mobile/, web build)

MOBILE_DIST = ROOT / "mobile" / "dist"


@contextmanager
def mobile_app(base):
    """Serve mobile/dist and forward its API calls to the backend at `base`."""
    import threading
    sys.path.insert(0, str(ROOT / "scripts"))
    import mobile_web
    if not (MOBILE_DIST / "index.html").exists():
        raise JourneyFailed("Build it first: cd mobile && npx expo export --platform web --output-dir dist")
    port = free_port()
    srv = mobile_web.serve(MOBILE_DIST, base, port)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        srv.shutdown()


class Phone(Screen):
    """The React Native app's web build: role-based selectors, no ids."""

    def __init__(self, browser, url, name, where_to=False):
        self.name = name
        self.errors = []
        context = browser.new_context(viewport={"width": 390, "height": 844})
        if not where_to:
            context.add_init_script("try { localStorage.setItem('rg.mobile.book', 'places') } catch (e) {}")
        self.page = context.new_page()
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))
        self.page.goto(url)
        self.page.get_by_role("tab").first.wait_for()

    def tap(self, label, exact=False):
        name = label if exact else re.compile(re.escape(label))
        self.page.get_by_role("button", name=name).first.click()
        time.sleep(1.2)

    def tab(self, label):
        self.page.get_by_role("tab", name=label).click()
        time.sleep(1.2)

    def choose(self, group, option):
        self.page.get_by_role("radio", name=f"{group}: {option}").click()
        time.sleep(0.4)

    def text(self):
        return re.sub(r"\s*\n\s*", " | ", self.page.inner_text("body"))

    def toast(self):
        box = self.page.get_by_test_id("toast")
        return box.inner_text() if box.count() else ""

    def be(self, identity):
        self.page.get_by_role("button", name=re.compile("^Account: ")).click()
        time.sleep(0.6)
        self.choose("Demo identity", identity)
        time.sleep(0.8)


def demo_post(base, actor, path, body):
    request = urllib.request.Request(base + path, data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json", "X-Demo-Actor": actor})
    with urllib.request.urlopen(request) as resp:
        return json.loads(resp.read())


def demo_get(base, actor, path):
    request = urllib.request.Request(base + path, headers={"X-Demo-Actor": actor})
    with urllib.request.urlopen(request) as resp:
        return json.loads(resp.read())


def mobile_booking(browser, log):
    """Phone app: book a city round trip from the Book screen; both rides appear in Trips."""
    with server(pilot=False) as base, mobile_app(base) as url:
        phone = Phone(browser, url, "phone")
        phone.page.get_by_role("radio", name="City ride").click()
        phone.choose("From area", "Katy")
        phone.choose("To area", "Downtown")
        phone.page.get_by_role("radio", name="Round trip").click()
        time.sleep(0.5)
        phone.tap("Request offers for both rides")
        check("Both rides requested" in phone.toast(), "booking toast: " + phone.toast())
        rides = demo_get(base, "rider-a", "/requests")
        check(len(rides) == 2 and {r["direction"] for r in rides} == {"CITY"}, f"expected 2 city rides, got {rides}")
        check(phone.text().count("Choose your driver") == 2, "Trips shows both rides")
        check(not phone.errors, phone.errors)
        log("city round trip booked from the phone app: 2 rides")


def mobile_demo_ride(browser, log):
    """Phone app: offer, accept, arrive, PIN, start, complete and earnings, switching identities."""
    with server(pilot=False) as base, mobile_app(base) as url:
        pickup = datetime.now(timezone.utc) + timedelta(minutes=3)
        demo_post(base, "rider-a", "/itineraries", {"request_id": "mobile-e2e-0001", "origin_id": "v1-katy-0",
                  "destination_id": "v1-iah-0", "pickup_at": pickup.isoformat(), "return_at": None,
                  "vehicle": "SEDAN", "seats": 1, "bags": 1})
        phone = Phone(browser, url, "phone")
        phone.be("Driver A")
        phone.tab("Today")
        phone.page.get_by_label(re.compile("^Your price for")).fill("55")
        phone.tap("Send offer")
        check("Your offer: $55.00" in phone.text(), "driver sees own offer")
        phone.page.reload()
        phone.page.get_by_role("tab").first.wait_for()
        time.sleep(1.5)
        check("Your offer: $55.00" in phone.text(), "own offer survives a reload (#40)")
        phone.be("Rider A")
        phone.tab("Trips")
        phone.tap("Accept for $61.00")
        check("Ride confirmed" in phone.text(), "rider sees confirmed ride")
        phone.be("Driver A")
        phone.tab("Rides")
        phone.tap("Start driving to pickup")
        phone.tap("I've arrived")
        phone.be("Rider A")
        phone.tab("Trips")
        phone.tap("The car matches")
        pin = phone.page.get_by_test_id("pin").inner_text()
        check(re.fullmatch(r"[0-9]{6}", pin), "six-digit PIN")
        phone.be("Driver A")
        phone.tab("Rides")
        phone.page.get_by_label("Rider's PIN").fill(pin)
        deadline = time.time() + 300
        while phone.page.get_by_role("button", name="Start trip", exact=True).count() == 0 or \
                phone.page.get_by_role("button", name="Start trip", exact=True).is_disabled():
            check(time.time() < deadline, "Start trip never became available")
            time.sleep(10)
        phone.tap("Start trip", exact=True)
        phone.tap("Complete trip")
        phone.tab("Earnings")
        check("$51.95" in phone.text(), "earnings show the fare less the 5% in-app fee")
        check("Free until" in phone.page.get_by_test_id("subscription-today").inner_text(), "first trip starts the free month")
        phone.be("Rider A")
        phone.tab("Trips")
        check("Completed" in phone.text() and "$61.00" in phone.text(), "rider's past ride")
        check(not phone.errors, phone.errors)
        log("full demo ride in the phone app; rider paid $61.00 in the app, driver earned $51.95 after the 5% fee")


def bearer_call(base, token, path, body=None):
    return api(base, path, body, token)


def phone_sign_up(phone, username, driver=False):
    phone.tab("Account")
    phone.page.get_by_role("radio", name="Test accounts").click()
    time.sleep(0.4)
    phone.tap("Create a test account")
    if driver:
        phone.page.get_by_role("radio", name="I'm a driver").click()
    phone.page.get_by_label("Test username").fill(username)
    phone.page.get_by_label("Test password (12+ characters)").fill(PASSWORD)
    phone.tap("Create account", exact=True)
    check(phone.page.get_by_role("button", name="Sign out").count() == 1, f"{username} signed in")


def phone_token(phone):
    return phone.page.evaluate("JSON.parse(localStorage.getItem('rg.mobile.connection')).session.token")


def mobile_signed_in(browser, log):
    """Phone app, signed in: onboarding, airport ride, flight delay -> later pickup -> driver confirms, help, ratings."""
    with server(pilot=True) as base, mobile_app(base) as url:
        rider, driver = Phone(browser, url, "rider"), Phone(browser, url, "driver")
        phone_sign_up(driver, "phone-driver", driver=True)
        driver.tab("Today")
        driver.tap("Submit test documents")
        check("Application sent" in driver.text(), "application pending")
        reviewer = api(base, "/auth/login", {"username": REVIEWER[0], "password": REVIEWER[1]})["token"]
        queued = api(base, "/onboarding-queue", token=reviewer)[0]
        api(base, f"/onboarding/{queued['driver_id']}/decision", {"request_id": "phone-approve-0001", "expected_version": queued["version"],
            "decision": "APPROVE", "reason": "SYNTHETIC_DOCUMENT_CHECKED"}, reviewer)
        time.sleep(6)
        driver.tap("Go online")
        check("You're available" in driver.text(), "driver online")

        phone_sign_up(rider, "phone-rider")
        rider.tab("Book")
        rider.page.get_by_role("radio", name="From the airport").click()
        time.sleep(0.4)
        rider.tap("Request offers")
        check("Ride requested" in rider.toast(), "booked: " + rider.toast())
        time.sleep(5)
        driver.tab("Today")
        driver.page.get_by_label(re.compile("^Your price for IAH")).fill("60")
        driver.tap("Send offer")
        rider.tab("Trips")
        rider.tap("Accept and pay")
        check("Ride confirmed" in rider.text(), "paid and confirmed")
        log("signed-in onboarding, booking and test payment in the phone app")

        rider.tap("Add your flight (optional)")
        rider.page.get_by_label("Test flight number").fill("TEST-1234")
        rider.tap("Save flight")
        check("Flight TEST-1234" in rider.text(), "flight linked")
        plan = api(base, "/flight-plans", token=reviewer)[0]
        now = datetime.now(timezone.utc)
        api(base, f"/requests/{plan['ride_id']}/flight-observation", {
            "request_id": "phone-observation-1", "expected_version": plan["generation"], "flight_ref": plan["flight_ref"],
            "airport": plan["airport"], "scheduled_at": plan["scheduled_at"], "generation": plan["generation"],
            "observed_at": now.isoformat(), "status": "DELAYED",
            "estimated_at": (datetime.fromisoformat(plan["scheduled_at"]) + timedelta(minutes=60)).isoformat()}, reviewer)
        rider.tab("Book")
        rider.tab("Trips")
        check("running late" in rider.text(), "delay explained")
        check("Show my PIN" not in rider.text(), "no PIN during flight review")
        rider.tap("Move pickup to")
        check("Waiting for your driver to confirm" in rider.text(), "rider waits for driver")
        driver.tab("Rides")
        driver.tap("I can make")
        check("I can make" not in driver.text(), "driver confirmed")
        log("flight delay -> later pickup -> driver confirmed, in the phone app")

        rider.tap("Get help")
        rider.tap("Open a support case")
        check("Support case opened" in rider.toast(), "support case: " + rider.toast())

        # A short second ride, driven through the API, so both sides can rate it in the app.
        rt, dt_ = phone_token(rider), phone_token(driver)
        pickup = datetime.now(timezone.utc) + timedelta(minutes=3)
        two = bearer_call(base, rt, "/itineraries", {"request_id": "phone-ride-0002", "origin_id": "v1-katy-0", "destination_id": "v1-iah-0",
                          "pickup_at": pickup.isoformat(), "return_at": None, "vehicle": "SEDAN", "seats": 1, "bags": 1})["ride_ids"][0]
        time.sleep(5)
        invite = next(i for i in bearer_call(base, dt_, "/invitations") if i["direction"] == "TO_AIRPORT")
        bearer_call(base, dt_, f"/invitations/{invite['invitation_id']}/bid", {"request_id": "phone-bid-0002", "driver_fare_cents": 5000})
        offer = bearer_call(base, rt, f"/requests/{two}/offers")[0]
        bearer_call(base, rt, f"/requests/{two}/checkout", {"request_id": "phone-pay-0002", "offer_id": offer["offer_id"], "scenario": "APPROVE_TEST"})
        version = lambda: next(r for r in bearer_call(base, rt, "/requests") if r["id"] == two)["version"]
        for n, stage in enumerate(("EN_ROUTE", "ARRIVED")):
            bearer_call(base, dt_, f"/requests/{two}/driver-stage", {"request_id": f"phone-stage-000{n}", "expected_version": version(), "stage": stage})
        pin = bearer_call(base, rt, f"/requests/{two}/issue-pin", {"request_id": "phone-pin-0002", "expected_version": version(), "identity_matched": True})["pin"]
        time.sleep(max(0, (pickup - datetime.now(timezone.utc)).total_seconds() + 2))
        bearer_call(base, dt_, f"/requests/{two}/start", {"request_id": "phone-start-0002", "expected_version": version(), "pin": pin})
        bearer_call(base, dt_, f"/requests/{two}/complete", {"request_id": "phone-done-0002", "expected_version": version()})
        rider.tab("Book")
        rider.tab("Trips")
        # The trip-complete card rates inline: stars, what went well, Done.
        rider.page.get_by_role("button", name="5 stars").click()
        rider.page.get_by_role("button", name="On time").click()
        rider.tap("Done", exact=True)
        check("Your rating was recorded" in rider.toast(), "rider rated: " + rider.toast())
        time.sleep(1.5)
        check(rider.page.get_by_role("button", name="Rate", exact=True).count() == 0 and "Rated" in rider.text(), "shows Rated")
        driver.tab("Earnings")
        driver.tap("Rate rider")
        driver.page.get_by_role("radio", name="Rating: 4 ★").click()
        driver.tap("Submit rating")
        check("Your rating was recorded" in driver.toast(), "driver rated")
        check(not rider.errors and not driver.errors, rider.errors + driver.errors)
        log("support case and private ratings from both sides in the phone app")


def mobile_demo_safety(browser, log):
    """Phone app, demo: a rider sends a private safety report from a confirmed ride."""
    with server(pilot=False) as base, mobile_app(base) as url:
        pickup = datetime.now(timezone.utc) + timedelta(hours=2)
        demo_post(base, "rider-a", "/itineraries", {"request_id": "phone-safe-0001", "origin_id": "v1-katy-0", "destination_id": "v1-iah-0",
                  "pickup_at": pickup.isoformat(), "return_at": None, "vehicle": "SEDAN", "seats": 1, "bags": 1})
        invite = demo_get(base, "driver-a", "/invitations")[0]
        demo_post(base, "driver-a", f"/invitations/{invite['invitation_id']}/bid", {"request_id": "phone-safe-0002", "driver_fare_cents": 5500})
        ride = demo_get(base, "rider-a", "/requests")[0]
        offer = demo_get(base, "rider-a", f"/requests/{ride['id']}/offers")[0]
        demo_post(base, "rider-a", f"/requests/{ride['id']}/accept", {"offer_id": offer["offer_id"]})
        phone = Phone(browser, url, "phone")
        phone.tab("Trips")
        phone.tap("Get help")
        check("Call 911" in phone.text(), "911 shown first")
        check("Open a support case" not in phone.text(), "support cases are signed-in only")
        phone.page.get_by_role("radio", name="Safety problem: Unsafe driving").click()
        phone.tap("Send safety report")
        check("Report sent privately" in phone.toast(), "safety report: " + phone.toast())
        cases = demo_get(base, "rider-a", "/safety-cases")
        check(len(cases) == 1 and cases[0]["category"] == "UNSAFE_DRIVING", f"one report: {cases}")
        check(not phone.errors, phone.errors)
        log("private safety report from the phone app")


def mobile_ride_back(browser, log):
    """Phone app, demo: after an airport drop-off, a ride back needs 'still at the airport', then an offer."""
    with server(pilot=False) as base, mobile_app(base) as url:
        pickup = datetime.now(timezone.utc) + timedelta(minutes=3)
        demo_post(base, "rider-a", "/itineraries", {"request_id": "phone-back-0001", "origin_id": "v1-katy-0", "destination_id": "v1-iah-0",
                  "pickup_at": pickup.isoformat(), "return_at": None, "vehicle": "SEDAN", "seats": 1, "bags": 1})
        invite = demo_get(base, "driver-a", "/invitations")[0]
        demo_post(base, "driver-a", f"/invitations/{invite['invitation_id']}/bid", {"request_id": "phone-back-0002", "driver_fare_cents": 5500})
        ride = demo_get(base, "rider-a", "/requests")[0]
        demo_post(base, "rider-a", f"/requests/{ride['id']}/accept", {"offer_id": demo_get(base, "rider-a", f"/requests/{ride['id']}/offers")[0]["offer_id"]})
        version = lambda: demo_get(base, "rider-a", "/requests")[0]["version"]
        for n, stage in enumerate(("EN_ROUTE", "ARRIVED")):
            demo_post(base, "driver-a", f"/requests/{ride['id']}/driver-stage", {"request_id": f"phone-back-st{n}", "expected_version": version(), "stage": stage})
        pin = demo_post(base, "rider-a", f"/requests/{ride['id']}/issue-pin", {"request_id": "phone-back-pin", "expected_version": version(), "identity_matched": True})["pin"]
        time.sleep(max(0, (pickup - datetime.now(timezone.utc)).total_seconds() + 2))
        demo_post(base, "driver-a", f"/requests/{ride['id']}/start", {"request_id": "phone-back-go", "expected_version": version(), "pin": pin})
        demo_post(base, "driver-a", f"/requests/{ride['id']}/complete", {"request_id": "phone-back-end", "expected_version": version()})
        # Drivers see only the pickup hour, and that hour must start after they're ready:
        # use 20 minutes into the next full hour (the one after, if it's under 10 minutes away).
        hour = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
        if hour - datetime.now(timezone.utc) < timedelta(minutes=10):
            hour += timedelta(hours=1)
        demo_post(base, "rider-b", "/itineraries", {"request_id": "phone-back-0003", "origin_id": "v1-iah-0", "destination_id": "v1-katy-0",
                  "pickup_at": (hour + timedelta(minutes=20)).isoformat(), "return_at": None,
                  "vehicle": "SEDAN", "seats": 1, "bags": 1})
        phone = Phone(browser, url, "phone")
        phone.be("Driver A")
        phone.tab("Rides")
        phone.tap("Find a ride back from IAH")
        check_button = phone.page.get_by_role("button", name="Check return rides")
        check(check_button.is_disabled(), "check disabled until the driver confirms they're still at the airport")
        sent = []
        phone.page.on("request", lambda r: sent.append(json.loads(r.post_data)) if r.url.endswith("/return-plan") else None)
        # The pickup hour can end more than two hours from now, so allow the longest wait.
        phone.choose("Longest wait", "180 min")
        phone.page.get_by_role("radio", name="I'm still at IAH").click()
        time.sleep(0.4)
        phone.tap("Check return rides")
        check(sent and sent[-1]["at_airport_if_completed"] is True, "presence sent only after confirming")
        check("A return ride could fit" in phone.text(), "match found: " + phone.text()[-400:])
        phone.tap("Offer $")
        check("Offer sent" in phone.text(), "offer sent")
        offers = demo_get(base, "rider-b", f"/requests/{demo_get(base, 'rider-b', '/requests')[0]['id']}/offers")
        check(len(offers) == 1, f"rider B sees the offer: {offers}")
        # The same drop-off can also be listed as a flash discount for riders who haven't booked yet.
        phone.page.get_by_test_id("flash-open").click()
        time.sleep(0.6)
        check(phone.page.get_by_test_id("flash-post").is_disabled(), "flash listing needs 'still at the airport' first")
        phone.page.get_by_role("radiogroup", name="At the airport").get_by_role("radio", name="I'm still at IAH").click()
        phone.page.get_by_role("radio", name="10% off", exact=True).click()
        time.sleep(0.4)
        phone.page.get_by_test_id("flash-post").click()
        time.sleep(1.2)
        check("Listed. Riders going to" in phone.toast(), "phone driver listed a flash discount: " + phone.toast())
        check(phone.page.get_by_test_id("my-flash-OPEN").count() == 1, "phone driver sees the open listing")
        check([l["discount_percent"] for l in demo_get(base, "rider-a", "/empty-legs")] == [10], "riders see it")
        check(not phone.errors, phone.errors)
        log("ride back after a completed drop-off: confirmed presence, match, offer; then a 10% flash listing")


def fair_fare_steps(browser, log):
    """Web app and phone app: drivers offer with one tap at the suggested fare or a capped raise; riders see the split."""
    with server(pilot=False) as base, mobile_app(base) as url:
        pickup = datetime.now(timezone.utc) + timedelta(hours=2)
        for n, rider in enumerate(("rider-a", "rider-b")):
            demo_post(base, rider, "/itineraries", {"request_id": f"fair-steps-000{n}", "origin_id": "v1-katy-0",
                      "destination_id": "v1-iah-0", "pickup_at": pickup.isoformat(), "return_at": None,
                      "vehicle": "SEDAN", "seats": 1, "bags": 1})
        web = Screen(browser, base, "web")
        web.as_demo("Driver A")
        check("Suggested fare $" in web.text(), "web shows the suggested fare")
        web.page.get_by_role("button", name=re.compile(r"^\+20% \$")).first.click()
        time.sleep(1.3)
        check("Offer sent" in web.toast(), "web quick offer: " + web.toast())
        phone = Phone(browser, url, "phone")
        phone.be("Driver B")
        phone.tab("Today")
        check("Suggested fare $" in phone.text(), "phone shows the suggested fare")
        phone.tap("Suggested $")
        check("Your offer:" in phone.text(), "phone quick offer")
        invite = demo_get(base, "driver-b", "/invitations")[0]
        too_high = f"{(invite['max_fare_cents'] + 100) / 100:.2f}"
        phone.be("Driver B")  # second ride's invitation still open for driver B
        phone.tab("Today")
        fields = phone.page.get_by_label(re.compile("^Your price for"))
        check(fields.count() >= 1, "driver B still has an open invitation to price")
        fields.first.fill(too_high)
        phone.tap("Send offer")
        check("The most you can ask is" in phone.toast(), "cap enforced in the app: " + phone.toast())
        phone.be("Rider A")
        phone.tab("Trips")
        text = phone.text()
        check("(suggested $" in text and "Driver's fare $" in text and "trip insurance $3.00" in text, "rider sees the split: " + text[-500:])
        check(not web.errors and not phone.errors, web.errors + phone.errors)
        log("one-tap fair offers in both apps; cap enforced; rider sees fare, raise and pass-through costs")


def ride_now(browser, log):
    """Web app and phone app: a Local ride now is picked up in about ten minutes and reaches drivers at once."""
    with server(pilot=False) as base, mobile_app(base) as url:
        web = Screen(browser, base, "web")
        web.tap("City ride")
        web.page.select_option("#from-area", "Katy")
        time.sleep(0.4)
        web.page.select_option("#to-area", "West Houston")
        time.sleep(0.4)
        web.tap("Find a driver now")
        check("Ride requested" in web.toast(), "web ride now: " + web.toast())
        phone = Phone(browser, url, "phone")
        phone.be("Rider B")
        phone.tab("Book")
        phone.page.get_by_role("radio", name="City ride").click()
        phone.choose("From area", "Downtown")
        phone.choose("To area", "Cypress")
        phone.tap("Find a driver now")
        check("Ride requested" in phone.toast(), "phone ride now: " + phone.toast())
        now = datetime.now(timezone.utc)
        for rider in ("rider-a", "rider-b"):
            ride = demo_get(base, rider, "/requests")[0]
            minutes = (datetime.fromisoformat(ride["pickup_at"]) - now).total_seconds() / 60
            check(ride["direction"] == "CITY" and 8 <= minutes <= 12, f"{rider} pickup in ~10 min, got {minutes:.1f}")
        check(len(demo_get(base, "driver-a", "/invitations")) == 2, "nearby driver invited to both at once")
        check(not web.errors and not phone.errors, web.errors + phone.errors)
        log("ride now from both apps: pickup in ~10 minutes, drivers invited immediately")


def online_driver(base, token, reviewer, key):
    """Approve a driver who has submitted test documents, then put them online."""
    queued = next(q for q in api(base, "/onboarding-queue", token=reviewer) if q["status"] == "PENDING")
    api(base, f"/onboarding/{queued['driver_id']}/decision", {"request_id": key + "-approve", "expected_version": queued["version"],
        "decision": "APPROVE", "reason": "SYNTHETIC_DOCUMENT_CHECKED"}, reviewer)
    avail = bearer_call(base, token, "/availability")
    bearer_call(base, token, "/availability", {"request_id": key + "-online", "expected_version": avail["version"], "available": True,
                "until": (datetime.now(timezone.utc) + timedelta(hours=12)).isoformat()})


def assigned_ride(base, rider_token, driver_token, key, origin, destination):
    """Book, offer the suggested fare and pay through the API: an assigned ride in 30 minutes."""
    pickup = datetime.now(timezone.utc) + timedelta(minutes=30)
    ride = bearer_call(base, rider_token, "/itineraries", {"request_id": key + "-book", "origin_id": origin, "destination_id": destination,
                       "pickup_at": pickup.isoformat(), "return_at": None, "vehicle": "SEDAN", "seats": 1, "bags": 1})["ride_ids"][0]
    invite = bearer_call(base, driver_token, "/invitations")[0]  # invitations never name the ride
    bearer_call(base, driver_token, f"/invitations/{invite['invitation_id']}/bid", {"request_id": key + "-bid", "driver_fare_cents": invite["suggested_fare_cents"]})
    offer = bearer_call(base, rider_token, f"/requests/{ride}/offers")[0]
    bearer_call(base, rider_token, f"/requests/{ride}/checkout", {"request_id": key + "-pay", "offer_id": offer["offer_id"], "scenario": "APPROVE_TEST"})
    return ride


def live_tracking(browser, log):
    """Signed in: a driver shares live location (test route); the rider sees the car move and an arrival estimate. Both apps, both roles."""
    with server(pilot=True) as base, mobile_app(base) as url:
        reviewer = api(base, "/auth/login", {"username": REVIEWER[0], "password": REVIEWER[1]})["token"]
        web_driver, phone_rider = Screen(browser, base, "web-driver"), Phone(browser, url, "phone-rider")
        web_driver.sign_up("live-web-driver", driver=True)
        web_driver.tap("Submit test documents")
        web_token = lambda screen: screen.page.evaluate("JSON.parse(sessionStorage.getItem('rg.session')).token")
        online_driver(base, web_token(web_driver), reviewer, "live-1")
        phone_sign_up(phone_rider, "live-phone-rider")
        assigned_ride(base, phone_token(phone_rider), web_token(web_driver), "live-1", "v1-katy-0", "v1-iah-0")

        web_driver.tab("Rides")
        web_driver.tap("Share live location (test route)")
        check("Sharing your live location" in web_driver.toast(), "web driver sharing: " + web_driver.toast())
        web_driver.tap("Start driving to pickup")
        time.sleep(6)
        check(web_driver.page.locator("[data-car]").count() == 1, "web driver sees their own car on the map")
        phone_rider.tab("Trips")
        time.sleep(6)
        first = phone_rider.page.get_by_test_id("trip-eta").inner_text()
        check(re.search(r"About \d+ min to your pickup · [\d.]+ mi", first), "phone rider sees an estimate: " + first)
        check(phone_rider.page.get_by_test_id("map-car").count() == 1, "phone rider sees the car on the map")
        time.sleep(12)
        later = phone_rider.page.get_by_test_id("trip-eta").inner_text()
        miles_of = lambda t: float(re.search(r"([\d.]+) mi\b", t).group(1))
        check(miles_of(later) < miles_of(first), f"car got closer: {first!r} -> {later!r}")
        web_driver.tap("Stop sharing live location")
        time.sleep(6)
        check("isn't sharing" in phone_rider.page.get_by_test_id("trip-eta").inner_text(), "rider sees sharing stopped")
        log("web driver shared live location; phone rider saw the car approach")

        phone_driver, web_rider = Phone(browser, url, "phone-driver"), Screen(browser, base, "web-rider")
        phone_sign_up(phone_driver, "live-phone-driver", driver=True)
        phone_driver.tab("Today")
        phone_driver.tap("Submit test documents")
        online_driver(base, phone_token(phone_driver), reviewer, "live-2")
        web_rider.sign_up("live-web-rider")
        assigned_ride(base, web_token(web_rider), phone_token(phone_driver), "live-2", "v1-downtown-0", "v1-hou-0")
        phone_driver.tab("Rides")
        phone_driver.tap("Share live location (test route)")
        phone_driver.tap("Start driving to pickup")
        check(phone_driver.page.get_by_test_id("map-car").count() >= 1, "phone driver sees their own car")
        web_rider.tab("Trips")
        time.sleep(7)
        eta = web_rider.page.locator("[data-eta]")
        check(eta.count() == 1 and re.search(r"About \d+ min to your pickup", eta.inner_text()), "web rider sees an estimate: " + web_rider.text()[:300])
        check(web_rider.page.locator("[data-car]").count() == 1, "web rider sees the car on the map")
        check(not (web_driver.errors + phone_rider.errors + phone_driver.errors + web_rider.errors), "page errors: " + str((web_driver.errors + phone_rider.errors + phone_driver.errors + web_rider.errors)[:3]))
        log("phone driver shared live location; web rider saw the car and estimate")


ENGLISH_LEFTOVERS = re.compile(r"\b(Book a ride|Request offers|Find a driver|Your trips|Choose your driver|Accept|Send offer|"
                               r"Suggested|Earnings|Today|Rides|Trips|Account|pickup|driver|rider|offer)\b")


def spanish(browser, log):
    """Both apps in Spanish: book a ride now, offer, accept; no English left on those screens."""
    with server(pilot=False) as base, mobile_app(base) as url:
        web = Screen(browser, base, "web-es")
        web.page.click("#who")
        web.page.get_by_role("button", name="Español").click()
        time.sleep(1.3)
        check(web.page.evaluate("document.documentElement.lang") == "es", "page language is es")
        check("Reserva un viaje" in web.text(), "Book screen in Spanish: " + web.text()[:200])
        web.tap("Viaje en la ciudad")
        web.tap("Buscar un conductor ahora")
        check(web.toast().startswith("Viaje pedido para el"), "Spanish booking toast: " + web.toast())
        web.tab("Viajes")
        check("Elige a tu conductor" in web.text(), "Trips in Spanish")
        web.as_demo("Conductor A")
        check("Invitaciones de viaje" in web.text() and "Tarifa sugerida" in web.text(), "driver Today in Spanish: " + web.text()[:300])
        web.tap("Sugerido")
        check(web.toast().startswith("Oferta enviada"), "offer toast: " + web.toast())
        web.as_demo("Pasajero A")
        web.tab("Viajes")
        shown = web.text()
        check(("El conductor se queda con los" in shown or "Tarifa del conductor" in shown) and "Pagar en la app" in shown and "hasta ahora" in shown, "offer details in Spanish: " + shown[:400])
        check(not ENGLISH_LEFTOVERS.search(shown), "English left on Trips: " + str(ENGLISH_LEFTOVERS.findall(shown)))
        web.tap("Aceptar por")
        check("Viaje confirmado" in web.toast(), "accept toast: " + web.toast())

        phone = Phone(browser, url, "phone-es")
        phone.tab("Account")
        phone.page.get_by_role("radio", name="Español").click()
        time.sleep(1.0)
        phone.tab("Reservar")
        check("Reserva un viaje" in phone.text() or "Viaje en la ciudad" in phone.text(), "phone Book in Spanish: " + phone.text()[:200])
        phone.page.get_by_role("radio", name="Viaje en la ciudad").click()
        phone.choose("Zona de origen", "Downtown")
        phone.choose("Zona de destino", "Cypress")
        phone.tap("Buscar un conductor ahora")
        check(phone.toast().startswith("Viaje pedido"), "phone booking toast: " + phone.toast())
        phone.tab("Viajes")
        shown = phone.text()
        check(not ENGLISH_LEFTOVERS.search(shown), "English left on phone Trips: " + str(ENGLISH_LEFTOVERS.findall(shown)))
        check(not web.errors and not phone.errors, web.errors + phone.errors)
        log("web and phone apps in Spanish: booked, offered and accepted")


def provider_sign_in(browser, log):
    """Continue with Google / Apple (synthetic test providers): new account, cancel, link Apple, sign back in with Apple."""
    with server(pilot=True) as base:
        web = Screen(browser, base, "web-provider")
        time.sleep(0.8)
        check("Continue with Google" in web.text() and "Continue with Apple" in web.text(), "provider buttons shown")
        web.page.click("[data-provider=google]")
        time.sleep(0.6)
        web.page.click("[data-provider-cancel]")
        time.sleep(0.6)
        check("cancelled" in web.toast(), "cancel signs nobody in: " + web.toast())
        web.page.click("[data-provider=google]")
        time.sleep(0.6)
        web.page.click("[data-test-person=test-rider-1]")
        for _ in range(20):          # the earlier "cancelled" toast can still be showing
            if "Agree to the terms" in web.toast():
                break
            time.sleep(0.2)
        check("Agree to the terms" in web.toast(), "new account needs the terms: " + web.toast())
        web.page.check("#terms")
        web.page.click("[data-provider=google]")
        time.sleep(0.6)
        web.page.click("[data-test-person=test-rider-1]")
        time.sleep(1.2)
        check("Account created. Signed in as Test Rider One." in web.toast(), "account created: " + web.toast())
        web.tap("Account")
        time.sleep(1.2)
        check("Ways to sign in" in web.text(), "methods card: " + web.text()[:300])
        check("Your only way in" in web.text(), "last method protected")
        web.page.click("[data-method=apple] button")
        time.sleep(0.6)
        web.page.click("[data-test-person=test-rider-1]")
        time.sleep(1.2)
        check("Added." in web.toast(), "Apple linked: " + web.toast())
        web.page.click("#who")
        web.tap("Sign out")
        time.sleep(0.8)
        web.page.click("[data-provider=apple]")
        time.sleep(0.6)
        web.page.click("[data-test-person=test-rider-1]")
        time.sleep(1.2)
        check(web.toast() == "Signed in as Test Rider One.", "Apple reaches the same account: " + web.toast())
        log("web: Google created one passenger account, Apple linked and signs in to the same account")


def mobile_provider_sign_in(browser, log):
    """Phone app: Continue with Apple (synthetic), name kept, link Google, sign back in with Google."""
    with server(pilot=True) as base, mobile_app(base) as url:
        phone = Phone(browser, url, "phone-provider")
        phone.tab("Account")
        phone.page.get_by_role("radio", name="Test accounts").click()
        time.sleep(0.8)
        phone.page.get_by_role("radio", name="I agree to the test terms").click()
        phone.tap("Continue with Apple")
        time.sleep(0.5)
        phone.tap("Continue as Test Rider Two")
        time.sleep(1.2)
        check(phone.page.get_by_role("button", name="Sign out").count() == 1, "phone app signed in: " + phone.text()[-300:])
        check("Test Rider Two · Rider" in phone.text(), "Apple name shown: " + phone.text()[-300:])
        check("privaterelay" in phone.text(), "Apple relay address shown as a hint")
        phone.tap("Add Google")
        time.sleep(0.5)
        phone.tap("Continue as Test Rider Two")
        time.sleep(1.2)
        check("Added." in phone.text(), "Google linked: " + phone.text()[-300:])
        phone.tap("Sign out")
        time.sleep(0.8)
        phone.tap("Continue with Google")
        time.sleep(0.5)
        phone.tap("Continue as Test Rider Two")
        time.sleep(1.2)
        check("Test Rider Two · Rider" in phone.text(), "Google reaches the same account: " + phone.text()[-300:])
        check(not phone.errors, phone.errors)
        log("phone app: Apple created the account, Google linked and signs in to it")


def phone_sign_in(browser, log):
    """Signed in with a phone code (sandbox) in both apps: new account, then signing back in to the same one."""
    with server(pilot=True) as base, mobile_app(base) as url:
        web = Screen(browser, base, "web-phone")
        web.page.fill("#phone", "(713) 555-0142")
        web.tap("Text me a code")
        code = web.page.locator("[data-sandbox-code]").get_attribute("data-sandbox-code")
        check(re.fullmatch(r"\d{6}", code or ""), "sandbox code shown")
        wrong = "000000" if code != "000000" else "111111"
        web.page.fill("#code", wrong)
        web.tap("Create account")
        check("isn't right" in web.toast(), "wrong code refused: " + web.toast())
        web.page.fill("#code", code)
        web.tap("I'm a driver")
        web.tap("Create account")
        check("Account created. Signed in as phone-0142-" in web.toast(), "account created: " + web.toast())
        check("Set up your driver account" in web.text(), "new phone account is a driver: " + web.text()[:200])
        name = web.page.evaluate("JSON.parse(sessionStorage.getItem('rg.session')).account.username")
        web.page.click("#who")
        web.tap("Sign out")
        web.page.fill("#phone", "713-555-0142")
        web.tap("Text me a code")
        web.page.fill("#code", web.page.locator("[data-sandbox-code]").get_attribute("data-sandbox-code"))
        web.page.click("form button[type=submit]")  # the header button also says "Sign in"
        time.sleep(1.3)
        check(web.toast() == f"Signed in as {name}.", "signed back in to the same account: " + web.toast())
        log("web: phone code created a driver account and signed back in to it")

        phone = Phone(browser, url, "phone-phone")
        phone.tab("Account")
        phone.page.get_by_role("radio", name="Test accounts").click()
        time.sleep(0.4)
        phone.page.get_by_label("Phone number").fill("281 555 0199")
        phone.tap("Text me a code")
        found = re.search(r"Your code is (\d{6})", phone.text())
        check(found, "phone app shows the sandbox code: " + phone.text()[-300:])
        phone.page.get_by_label("6-digit code").fill(found.group(1))
        phone.tap("Create account", exact=True)
        check(phone.page.get_by_role("button", name="Sign out").count() == 1, "phone app signed in")
        check("phone-0199-" in phone.text(), "phone account name shown")
        check(not web.errors and not phone.errors, web.errors + phone.errors)
        log("phone app: phone code created a rider account")


def pickup_note(browser, log):
    """#91: a note booked with the ride reaches only the assigned driver (phone); the rider edits it on the web."""
    with server(pilot=False) as base, mobile_app(base) as url:
        pickup = datetime.now(timezone.utc) + timedelta(minutes=45)
        demo_post(base, "rider-a", "/itineraries", {"request_id": "note-0001", "origin_id": "v1-katy-0", "destination_id": "v1-iah-0",
                  "pickup_at": pickup.isoformat(), "return_at": None, "vehicle": "SEDAN", "seats": 1, "bags": 1,
                  "pickup_note": "Gate code 1234, blue door"})
        invite = demo_get(base, "driver-a", "/invitations")[0]
        check("Gate code" not in json.dumps(invite), "note never in the invitation")
        demo_post(base, "driver-a", f"/invitations/{invite['invitation_id']}/bid", {"request_id": "note-0002", "driver_fare_cents": invite["suggested_fare_cents"]})
        ride = demo_get(base, "rider-a", "/requests")[0]
        demo_post(base, "rider-a", f"/requests/{ride['id']}/accept", {"offer_id": demo_get(base, "rider-a", f"/requests/{ride['id']}/offers")[0]["offer_id"]})

        phone = Phone(browser, url, "phone-driver-note")
        phone.be("Driver A")
        phone.tab("Rides")
        check("Note from your rider: Gate code 1234, blue door" in phone.text(), "driver sees the note: " + phone.text()[-300:])

        web = Screen(browser, base, "web-rider-note")
        web.tab("Trips")
        check("Note for the driver: Gate code 1234, blue door" in web.text(), "rider sees the note: " + web.text()[-300:])
        web.page.click(f'[data-edit-note="{ride["id"]}"]')
        web.page.fill(f'#note-{ride["id"]}', "Side entrance, call 713-555-0142")
        web.tap("Save note")
        time.sleep(1.0)
        check("Note for the driver: Side entrance, call [number hidden]" in web.text(), "edited and masked: " + web.text()[-300:])
        phone.tab("Today")
        phone.tab("Rides")
        check("Side entrance, call [number hidden]" in phone.text(), "driver sees the change")
        check(not web.errors and not phone.errors, web.errors + phone.errors)
        log("note booked with the ride, seen only by the assigned driver, edited by the rider and masked")


def dropoff_change(browser, log):
    """#93: the rider changes the drop-off on the web and sees the new price; the driver accepts on the phone."""
    with server(pilot=False) as base, mobile_app(base) as url:
        pickup = datetime.now(timezone.utc) + timedelta(minutes=45)
        demo_post(base, "rider-a", "/saved-places", {"request_id": "drop-0000", "kind": "OTHER", "name": "Test office",
                  "point": {"lat": 29.7604, "lon": -95.3698, "label": "Test office, Downtown"}})
        demo_post(base, "rider-a", "/itineraries", {"request_id": "drop-0001", "pickup_at": pickup.isoformat(), "return_at": None,
                  "origin": {"lat": 29.7858, "lon": -95.8244, "label": "Test point, Katy"},
                  "destination": {"lat": 29.76, "lon": -95.62, "label": "Test point, West Houston"},
                  "vehicle": "SEDAN", "seats": 1, "bags": 0})
        invite = demo_get(base, "driver-a", "/invitations")[0]
        demo_post(base, "driver-a", f"/invitations/{invite['invitation_id']}/bid", {"request_id": "drop-0002", "driver_fare_cents": invite["suggested_fare_cents"]})
        ride = demo_get(base, "rider-a", "/requests")[0]
        demo_post(base, "rider-a", f"/requests/{ride['id']}/accept", {"offer_id": demo_get(base, "rider-a", f"/requests/{ride['id']}/offers")[0]["offer_id"]})
        before = demo_get(base, "rider-a", "/requests")[0]["locked_pricing"]["total_cents"]

        web = Screen(browser, base, "web-rider-drop")
        web.tab("Trips")
        web.page.click(f'[data-change-dropoff="{ride["id"]}"]')
        web.tap("Test office, Downtown")
        time.sleep(1.0)
        preview = web.page.locator(f'[data-dropoff-preview="{ride["id"]}"]')
        check(preview.count() == 1 and "new total" in preview.inner_text(), "rider sees the new price first")
        web.tap("Send to driver")
        time.sleep(1.0)
        check("Waiting for your driver to accept" in web.text(), "pending shown: " + web.text()[-300:])

        phone = Phone(browser, url, "phone-driver-drop")
        phone.be("Driver A")
        phone.tab("Rides")
        check("New drop-off requested: Test office, Downtown" in phone.text(), "driver asked: " + phone.text()[-300:])
        phone.tap("Accept", exact=True)
        after = demo_get(base, "rider-a", "/requests")[0]
        check(after["dropoff_point"]["label"] == "Test office, Downtown" and after["locked_pricing"]["total_cents"] > before, "route and price changed")
        web.tab("Account")
        web.tab("Trips")
        check("Drop-off changed to Test office, Downtown" in web.text(), "rider told")
        check(not web.errors and not phone.errors, web.errors + phone.errors)
        log("rider previewed and sent a new drop-off; driver accepted on the phone; route and price changed")


def sos(browser, log):
    """#90: rider saves a contact on the web, presses SOS, staff see the alert, rider taps I'm safe."""
    with server(pilot=False) as base:
        pickup = datetime.now(timezone.utc) + timedelta(minutes=45)
        demo_post(base, "rider-a", "/itineraries", {"request_id": "sos-0001", "origin_id": "v1-katy-0", "destination_id": "v1-iah-0",
                  "pickup_at": pickup.isoformat(), "return_at": None, "vehicle": "SEDAN", "seats": 1, "bags": 1})
        invite = demo_get(base, "driver-a", "/invitations")[0]
        demo_post(base, "driver-a", f"/invitations/{invite['invitation_id']}/bid", {"request_id": "sos-0002", "driver_fare_cents": invite["suggested_fare_cents"]})
        ride = demo_get(base, "rider-a", "/requests")[0]
        demo_post(base, "rider-a", f"/requests/{ride['id']}/accept", {"offer_id": demo_get(base, "rider-a", f"/requests/{ride['id']}/offers")[0]["offer_id"]})

        web = Screen(browser, base, "web-rider-sos")
        web.tab("Account")
        web.page.fill("#ec-name", "Test Contact A")
        web.page.fill("#ec-number", "713-555-0142")
        web.tap("Add contact")
        time.sleep(1.0)
        check("Test Contact A · •••-0142" in web.text(), "contact saved: " + web.text()[-300:])
        web.tab("Trips")
        web.tap("Get help")
        check(web.page.locator('a[href="tel:911"]').count() >= 1, "Call 911 stays in the sheet")
        web.tap("Send SOS to my emergency contacts")
        time.sleep(1.0)
        check("SOS sent to 1 contact" in web.toast(), "SOS toast: " + web.toast())
        web.tab("Account")
        web.tab("Trips")
        time.sleep(1.0)
        check(web.page.locator("[data-sos-active]").count() == 1, "SOS banner on the ride")

        context = browser.new_context(viewport={"width": 1280, "height": 860})
        page = context.new_page()
        page.goto(base + "/admin")
        page.wait_for_selector("#staff-pick")
        page.select_option("#staff-pick", "staff-safety")
        time.sleep(1.2)
        page.click('nav button[data-section="safety"]')
        time.sleep(1.0)
        check(page.locator("[data-sos]").count() == 1 and "Test Contact" not in page.inner_text("main"), "staff see the alert, not the contacts")

        web.tap("I'm safe")
        time.sleep(1.0)
        check(web.page.locator("[data-sos-active]").count() == 0, "banner gone after I'm safe")
        check(demo_get(base, "rider-a", "/sos")[0]["status"] == "SAFE", "alert closed")
        check(not web.errors, web.errors)
        context.close()
        log("contact saved; SOS sent with Call 911 kept; staff saw the alert; I'm safe closed it")


def block_driver(browser, log):
    """#94: the rider blocks the driver from a past ride on the web: no invitations or flash listings from them; unblock restores."""
    with server(pilot=False) as base:
        anchor = airport_dropoff(base, "driver-a", "block-e2e")
        demo_post(base, "driver-a", "/empty-legs", {"request_id": "blk-leg-01", "anchor_id": anchor, "zone": "Katy",
                  "discount_percent": 30, "wait_min": 30, "at_airport": True})
        check(len(demo_get(base, "rider-a", "/empty-legs")) == 1, "flash listing visible before the block")
        web = Screen(browser, base, "web-rider-block")
        web.tab("Trips")
        web.page.locator("[data-block-driver]").first.click()
        time.sleep(1.0)
        check("Driver blocked" in web.toast(), "blocked: " + web.toast())
        check(demo_get(base, "rider-a", "/empty-legs") == [] and len(demo_get(base, "rider-b", "/empty-legs")) == 1, "listing hidden for rider A only")
        pickup = datetime.now(timezone.utc) + timedelta(hours=3)
        demo_post(base, "rider-a", "/itineraries", {"request_id": "blk-0010", "origin_id": "v1-katy-0", "destination_id": "v1-iah-0",
                  "pickup_at": pickup.isoformat(), "return_at": None, "vehicle": "SEDAN", "seats": 1, "bags": 1})
        check(not any(i["direction"] == "TO_AIRPORT" and i["zone"] == "Katy" for i in demo_get(base, "driver-a", "/invitations")), "blocked driver not invited")
        check(any(i["zone"] == "Katy" for i in demo_get(base, "driver-b", "/invitations")), "other drivers still invited")
        web.tab("Account")
        time.sleep(1.0)
        check(web.page.locator("[data-blocked-row]").count() == 1, "listed in Account")
        web.tap("Unblock")
        time.sleep(1.0)
        check(len(demo_get(base, "rider-a", "/empty-legs")) == 1, "unblocked: listing back")
        check(not web.errors, web.errors)
        log("rider blocked driver A from a past ride: no invitations or flash listings; unblocked in Account")


def tolls(browser, log):
    """#95: the driver reports a toll on the web during the ride; the rider approves on the phone; it's itemised at cost."""
    with server(pilot=False) as base, mobile_app(base) as url:
        key = "tolls-e2e"
        pickup = datetime.now(timezone.utc) + timedelta(seconds=70)
        demo_post(base, "rider-a", "/itineraries", {"request_id": key + "-0001", "origin_id": "v1-katy-0", "destination_id": "v1-iah-0",
                  "pickup_at": pickup.isoformat(), "return_at": None, "vehicle": "SEDAN", "seats": 1, "bags": 1})
        invite = next(i for i in demo_get(base, "driver-a", "/invitations") if i["direction"] == "TO_AIRPORT")
        demo_post(base, "driver-a", f"/invitations/{invite['invitation_id']}/bid", {"request_id": key + "-0002", "driver_fare_cents": 5500})
        ride = demo_get(base, "rider-a", "/requests")[0]
        demo_post(base, "rider-a", f"/requests/{ride['id']}/accept", {"offer_id": demo_get(base, "rider-a", f"/requests/{ride['id']}/offers")[0]["offer_id"]})
        version = lambda: next(r for r in demo_get(base, "rider-a", "/requests") if r["id"] == ride["id"])["version"]
        for n, stage in enumerate(("EN_ROUTE", "ARRIVED")):
            demo_post(base, "driver-a", f"/requests/{ride['id']}/driver-stage", {"request_id": f"{key}-st{n}", "expected_version": version(), "stage": stage})
        pin = demo_post(base, "rider-a", f"/requests/{ride['id']}/issue-pin", {"request_id": key + "-pin", "expected_version": version(), "identity_matched": True})["pin"]
        time.sleep(max(0, (pickup - datetime.now(timezone.utc)).total_seconds() + 2))
        demo_post(base, "driver-a", f"/requests/{ride['id']}/start", {"request_id": key + "-go", "expected_version": version(), "pin": pin})

        web = Screen(browser, base, "web-driver-tolls")
        web.as_demo("Driver A")
        web.tab("Rides")
        web.page.click(f'[data-tolls="{ride["id"]}"] summary')
        web.page.fill(f'#tolls-{ride["id"]}', "7.25")
        web.tap("Send to rider")
        time.sleep(1.0)
        check("rider approves" in web.toast(), "driver told: " + web.toast())

        phone = Phone(browser, url, "phone-rider-tolls")
        phone.be("Rider A")
        phone.tab("Trips")
        check("Your driver paid $7.25 in tolls" in phone.text(), "rider asked: " + phone.text()[-300:])
        phone.tap("Approve tolls")
        demo_post(base, "driver-a", f"/requests/{ride['id']}/complete", {"request_id": key + "-end", "expected_version": version()})
        done = demo_get(base, "rider-a", "/requests")[0]
        check(done["extras"]["tolls"]["status"] == "APPROVED" and done["extras"]["amount_cents"] == 725, f"extras: {done.get('extras')}")
        rider = Screen(browser, base, "web-rider-tolls")
        rider.tab("Trips")
        check("Tolls, at cost (to your driver)" in rider.text(), "itemised on the trip card: " + rider.text()[-400:])
        check(not web.errors and not phone.errors and not rider.errors, web.errors + phone.errors + rider.errors)
        log("driver reported $7.25 tolls on the web; rider approved on the phone; itemised at cost")


def delete_account(browser, log):
    """#89 (signed in): a rider deletes their account from Account; sign-in stops working."""
    with server(pilot=True) as base:
        web = Screen(browser, base, "web-delete")
        web.sign_up("rider-delete")
        time.sleep(1.0)
        web.tab("Account")
        web.page.click('[data-delete-account] summary')
        web.page.fill("#delete-confirm", "nope")
        web.page.locator('[data-delete-account] button:has-text("Delete my account")').click()
        time.sleep(0.8)
        check("Type DELETE" in web.toast(), "confirmation needed: " + web.toast())
        if not web.page.locator("#delete-confirm").is_visible():
            web.page.click('[data-delete-account] summary')
        web.page.fill("#delete-confirm", "DELETE")
        web.page.locator('[data-delete-account] button:has-text("Delete my account")').click()
        time.sleep(1.2)
        check("Your account was deleted" in web.toast(), "deleted: " + web.toast())
        check("Create a test account" in web.text(), "back at sign-in")
        refused = ""
        try:
            api(base, "/auth/login", {"username": "rider-delete", "password": PASSWORD})
        except Exception as e:   # the helper raises with the status in its message
            refused = str(e)
        check("401" in refused, "sign-in refused: " + refused)
        check(not web.errors, web.errors)
        log("rider deleted their account after typing DELETE; sign-in refused")


def trip_contact(browser, log):
    """Masked contact: rider (web) and driver (phone) message each other; numbers are hidden; a test call gives a proxy number."""
    with server(pilot=False) as base, mobile_app(base) as url:
        pickup = datetime.now(timezone.utc) + timedelta(minutes=45)
        demo_post(base, "rider-a", "/itineraries", {"request_id": "contact-0001", "origin_id": "v1-katy-0", "destination_id": "v1-iah-0",
                  "pickup_at": pickup.isoformat(), "return_at": None, "vehicle": "SEDAN", "seats": 1, "bags": 1})
        invite = demo_get(base, "driver-a", "/invitations")[0]
        demo_post(base, "driver-a", f"/invitations/{invite['invitation_id']}/bid", {"request_id": "contact-0002", "driver_fare_cents": invite["suggested_fare_cents"]})
        ride = demo_get(base, "rider-a", "/requests")[0]
        demo_post(base, "rider-a", f"/requests/{ride['id']}/accept", {"offer_id": demo_get(base, "rider-a", f"/requests/{ride['id']}/offers")[0]["offer_id"]})

        web = Screen(browser, base, "web-rider")
        web.tab("Trips")
        web.page.click('summary:has-text("Message or call your driver")')
        time.sleep(1.0)
        web.tap("Where are you?")
        check("Where are you?" in web.text(), "rider message shown")

        phone = Phone(browser, url, "phone-driver")
        phone.be("Driver A")
        phone.tab("Rides")
        phone.tap("Message or call your rider")
        check("Where are you?" in phone.text(), "driver sees the rider's message: " + phone.text()[-300:])
        phone.tap("I'm here", exact=True)
        phone.page.get_by_label("Message", exact=True).fill("Text me at 713-555-0142 if lost")
        phone.tap("Send", exact=True)
        check("hidden" in phone.toast(), "driver told the number was hidden: " + phone.toast())

        time.sleep(6)
        web.page.locator("[data-contact]").evaluate("box => box.refreshContact()")
        time.sleep(1.0)
        shown = web.text()
        check("I'm here" in shown and "Text me at [number hidden] if lost" in shown and "0142" not in shown, "rider sees masked messages: " + shown[-400:])
        web.tap("Call (test)")
        proxy = web.page.locator("[data-proxy]")
        check(proxy.count() == 1 and re.search(r"\(713\) 555-01\d\d", proxy.inner_text()), "proxy number shown")
        phone.tab("Today")
        phone.tab("Rides")
        phone.tap("Message or call your rider")
        check("Test call from your rider" in phone.text(), "driver sees the test call")
        check(not web.errors and not phone.errors, web.errors + phone.errors)
        log("messages both ways, number hidden, test call with a proxy number")


def public_ledger(browser, log):
    """The public cost page: reachable from the app, shows costs, dues coverage and bounties without signing in."""
    with server(pilot=False) as base:
        app = Screen(browser, base, "ledger")
        app.page.click("#who")
        app.page.click("[data-costs]")
        app.page.wait_for_selector("[data-coverage]")
        shown = app.page.inner_text("main")
        check(app.page.url.endswith("/costs"), "opened from the app")
        check("Where the money goes" in shown and "Monthly costs" in shown and "Open bounties" in shown, shown[:300])
        check(app.page.locator("[data-status]").get_attribute("data-status") in ("FUNDED", "AT_RISK", "UNDERFUNDED"), "status shown")
        check("example budget" in shown, "example budget is labelled")
        check(len(app.page.locator("table").nth(1).locator("tbody tr").all()) >= 3, "bounties listed")
        check(not app.errors, app.errors)
        log("public cost page opened from the app: coverage, costs and bounties")


def rider_self_serve(browser, log):
    """Riders move a pickup time themselves (the driver confirms) and open an itemized receipt, in both apps."""
    with server(pilot=False) as base, mobile_app(base) as url:
        def booked(rider, driver, key, minutes):
            pickup = datetime.now(timezone.utc) + timedelta(minutes=minutes)
            rid = demo_post(base, rider, "/itineraries", {"request_id": key + "-1", "origin_id": "v1-katy-0", "destination_id": "v1-iah-0",
                            "pickup_at": pickup.isoformat(), "return_at": None, "vehicle": "SEDAN", "seats": 1, "bags": 1})["ride_ids"][0]
            invite = demo_get(base, driver, "/invitations")[0]
            demo_post(base, driver, f"/invitations/{invite['invitation_id']}/bid", {"request_id": key + "-2", "driver_fare_cents": invite["max_fare_cents"]})
            demo_post(base, rider, f"/requests/{rid}/accept", {"offer_id": demo_get(base, rider, f"/requests/{rid}/offers")[0]["offer_id"]})
            return rid, pickup

        # A ride that finishes, for the receipt (rider-b, driver-b).
        done, pickup = booked("rider-b", "driver-b", "self-done", 1)
        version = lambda: next(r for r in demo_get(base, "rider-b", "/requests") if r["id"] == done)["version"]
        for n, stage in enumerate(("EN_ROUTE", "ARRIVED")):
            demo_post(base, "driver-b", f"/requests/{done}/driver-stage", {"request_id": f"self-done-st{n}", "expected_version": version(), "stage": stage})
        pin = demo_post(base, "rider-b", f"/requests/{done}/issue-pin", {"request_id": "self-done-pin", "expected_version": version(), "identity_matched": True})["pin"]

        # Web: move an assigned pickup; the driver confirms the new time.
        rid, _ = booked("rider-a", "driver-a", "self-move", 120)
        web = Screen(browser, base, "web-self")
        web.tab("Trips")
        web.page.click('summary:has-text("Change pickup time")')
        later = datetime.now() + timedelta(minutes=180)
        web.page.fill("#move-" + rid, later.strftime("%Y-%m-%dT%H:%M"))
        web.tap("Save new time")
        check("Your driver is asked to confirm" in web.toast(), "rider moved the pickup: " + web.toast())
        ride = next(r for r in demo_get(base, "rider-a", "/requests") if r["id"] == rid)
        check(ride["pickup_change_pending"] and abs((datetime.fromisoformat(ride["pickup_at"]) - later.astimezone(timezone.utc)).total_seconds()) < 60,
              "server has the new pending time")
        web.as_demo("Driver A")
        web.tab("Rides")
        check("pickup moved" in web.text(), "driver told about the move: " + web.text()[:300])
        web.tap("I can make")
        check("New pickup time confirmed" in web.toast(), "driver confirmed: " + web.toast())
        log("web rider moved an assigned pickup; driver confirmed the new time")

        time.sleep(max(0, (pickup - datetime.now(timezone.utc)).total_seconds() + 2))
        demo_post(base, "driver-b", f"/requests/{done}/start", {"request_id": "self-done-go", "expected_version": version(), "pin": pin})
        demo_post(base, "driver-b", f"/requests/{done}/complete", {"request_id": "self-done-end", "expected_version": version()})
        total = next(r for r in demo_get(base, "rider-b", "/requests") if r["id"] == done)["locked_pricing"]["total_cents"]
        web.as_demo("Rider B")
        web.tab("Trips")
        web.tap("Receipt")
        receipt = web.page.locator("[data-receipt]")
        check(receipt.count() == 1 and receipt.locator("[data-total]").get_attribute("data-total") == str(total), "web receipt total")
        for line in ("Suggested fare", "Driver's raise", "Trip insurance (passed through)", "in the app", "keeps 5% of in-app payments"):
            check(line in receipt.inner_text(), "receipt line " + line)
        log("web receipt lists the suggested fare, raise and pass-through costs")

        phone = Phone(browser, url, "phone-self")
        phone.be("Rider B")
        phone.tab("Trips")
        phone.tap("Receipt", exact=True)
        shown = phone.page.get_by_test_id("receipt").inner_text()
        check("Total" in shown and f"${total / 100:,.2f}" in shown, "phone receipt total: " + shown)
        check(not web.errors and not phone.errors, web.errors + phone.errors)
        log("phone receipt matches")


def trip_link(browser, log):
    """Family trip link from both apps: anyone with it follows the ride; it stops when the rider stops sharing."""
    with server(pilot=False) as base, mobile_app(base) as url:
        rid = demo_post(base, "rider-a", "/itineraries", {"request_id": "link-0001", "origin_id": "v1-katy-0", "destination_id": "v1-iah-0",
                        "pickup_at": (datetime.now(timezone.utc) + timedelta(minutes=45)).isoformat(), "return_at": None,
                        "vehicle": "SEDAN", "seats": 1, "bags": 1})["ride_ids"][0]
        invite = demo_get(base, "driver-a", "/invitations")[0]
        demo_post(base, "driver-a", f"/invitations/{invite['invitation_id']}/bid", {"request_id": "link-0002", "driver_fare_cents": invite["suggested_fare_cents"]})
        demo_post(base, "rider-a", f"/requests/{rid}/accept", {"offer_id": demo_get(base, "rider-a", f"/requests/{rid}/offers")[0]["offer_id"]})

        web = Screen(browser, base, "web-link")
        web.tab("Trips")
        web.page.click('summary:has-text("Share trip with family")')
        web.tap("Create trip link")
        check("Trip link ready" in web.toast(), "link created: " + web.toast())
        link = web.page.locator("[data-trip-link]").get_attribute("data-trip-link")
        check(re.fullmatch(re.escape(base) + r"/t/[A-Za-z0-9_-]{22}", link or ""), "web link: " + str(link))

        family = browser.new_context().new_page()
        family.goto(link)
        family.wait_for_selector("[data-headline]")
        check(family.inner_text("[data-headline]") == "Driver booked", "family sees the booking: " + family.inner_text("main")[:200])
        check("Driver A · sedan · plate DEMO-A" in family.inner_text("[data-driver]"), "driver and plate shown")
        check("Rider" not in family.inner_text("main") and "$" not in family.inner_text("main"), "no rider or price on the family page")
        version = next(r for r in demo_get(base, "rider-a", "/requests") if r["id"] == rid)["version"]
        demo_post(base, "driver-a", f"/requests/{rid}/driver-stage", {"request_id": "link-0003", "expected_version": version, "stage": "EN_ROUTE"})
        time.sleep(6)
        check("on the way to the pickup" in family.inner_text("[data-headline]"), "family page updates by itself")
        log("web: family link shows the driver, car and progress, and updates")

        phone = Phone(browser, url, "phone-link")
        phone.tab("Trips")
        phone.tap("Share trip with family", exact=True)
        phone.tap("Make a new link", exact=True)
        phone_link = phone.page.get_by_test_id("trip-link").inner_text()
        check(re.fullmatch(re.escape(url) + r"/t/[A-Za-z0-9_-]{22}", phone_link), "phone link: " + phone_link)
        time.sleep(6)
        check(family.locator("[data-ended]").count() == 1, "the earlier link stopped when a new one was made")
        family.goto(phone_link)
        family.wait_for_selector("[data-headline]")
        check("on the way" in family.inner_text("[data-headline]"), "phone link works through the phone app server")
        phone.tap("Stop sharing trip", exact=True)
        time.sleep(6)
        check(family.locator("[data-ended]").count() == 1, "stopping ends the link")
        check(not web.errors and not phone.errors, web.errors + phone.errors)
        log("phone: new link replaced the old one; stopping ended it")


def driver_net(browser, log):
    """Drivers see empty miles from their previous drop-off and a net estimate that follows their car-cost setting."""
    with server(pilot=False) as base, mobile_app(base) as url:
        rid = demo_post(base, "rider-a", "/itineraries", {"request_id": "net-0001", "origin_id": "v1-katy-0", "destination_id": "v1-iah-0",
                        "pickup_at": (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(), "return_at": None,
                        "vehicle": "SEDAN", "seats": 1, "bags": 1})["ride_ids"][0]
        invite = demo_get(base, "driver-a", "/invitations")[0]
        demo_post(base, "driver-a", f"/invitations/{invite['invitation_id']}/bid", {"request_id": "net-0002", "driver_fare_cents": invite["suggested_fare_cents"]})
        demo_post(base, "rider-a", f"/requests/{rid}/accept", {"offer_id": demo_get(base, "rider-a", f"/requests/{rid}/offers")[0]["offer_id"]})
        demo_post(base, "rider-b", "/itineraries", {"request_id": "net-0003", "origin_id": "v1-downtown-0", "destination_id": "v1-cypress-0",
                  "pickup_at": (datetime.now(timezone.utc) + timedelta(hours=4)).isoformat(), "return_at": None,
                  "vehicle": "SEDAN", "seats": 1, "bags": 1})
        later = demo_get(base, "driver-a", "/invitations")[0]
        miles = (later["distance_miles10"] + later["approach"]["miles10"]) / 10
        # True net also takes off the in-app fee: 5% of fare + trip insurance + airport fee, rounded up.
        def fee(fare):
            if later.get("collection") != "IN_APP":
                return 0
            return -(-(fare + 300 + {"IAH": 300, "HOU": 275}.get(later.get("airport"), 0)) * 5 // 100)
        suggested = later["suggested_fare_cents"]

        web = Screen(browser, base, "web-net")
        web.as_demo("Driver A")
        shown = web.text()
        check("Empty drive to pickup: about" in shown and "from IAH (your previous drop-off)" in shown, "empty miles shown: " + shown[:500])
        net = int(web.page.locator("[data-net]").get_attribute("data-net"))
        check(net == suggested - round(miles * 30) - fee(suggested), f"net at 30¢/mi: {net}")
        field = web.page.locator("input[id^=fare-]").first
        field.fill("100")
        custom = int(web.page.locator("[data-net]").first.get_attribute("data-net"))
        check(custom == 10000 - round(miles * 30) - fee(10000), f"net follows a typed price: {custom}")
        field.fill("")
        web.tab("Earnings")
        web.page.fill("#car-cost", "50")
        web.page.locator("#car-cost").dispatch_event("change")
        web.tab("Today")
        net50 = int(web.page.locator("[data-net]").get_attribute("data-net"))
        check(net50 == suggested - round(miles * 50) - fee(suggested), f"net follows the setting: {net50}")
        log(f"web: {miles:.1f} mi incl. empty drive from IAH; net {net / 100:.2f} at 30¢, {net50 / 100:.2f} at 50¢")

        phone = Phone(browser, url, "phone-net")
        phone.be("Driver A")
        phone.tab("Today")
        box = phone.page.get_by_test_id("net-box").inner_text()
        check("from IAH" in box and "True net at the suggested fare" in box, "phone net box: " + box)
        phone.tab("Earnings")
        check("Your earnings rate" in phone.text(), "phone earnings rate card")
        check(not web.errors and not phone.errors, web.errors + phone.errors)
        log("phone shows the same empty-miles and net estimate")


def public_rates(browser, log):
    """The public rate card: reachable from booking, and its example matches what drivers are offered."""
    with server(pilot=False) as base:
        app = Screen(browser, base, "rates")
        app.page.click("[data-rates]")
        app.page.wait_for_selector("[data-example]")
        check(app.page.url.endswith("/rates"), "opened from booking")
        shown = app.page.inner_text("main")
        for words in ("Drivers keep the whole fare", "Sedan", "Busy times", "Costs passed through at cost", "What drivers pay", "houston-sandbox-2026-12-v2"):
            check(words in shown, "rates page shows " + words)
        example = int(app.page.locator("[data-example]").get_attribute("data-example"))
        demo_post(base, "rider-a", "/itineraries", {"request_id": "rates-0001", "origin_id": "v1-katy-0", "destination_id": "v1-iah-0",
                  "pickup_at": "2026-12-19T19:00:00+00:00" if datetime.now(timezone.utc) < datetime(2026, 12, 19, 18, tzinfo=timezone.utc)
                  else (datetime.now(timezone.utc) + timedelta(days=1)).isoformat(), "return_at": None, "vehicle": "SEDAN", "seats": 1, "bags": 1})
        offered = demo_get(base, "driver-a", "/invitations")[0]["suggested_fare_cents"]
        check(example == offered or abs(example - offered) <= example * 0.09, f"example {example} matches an invitation {offered}")
        app.page.click('a[href="/costs"]')
        app.page.wait_for_selector("[data-coverage]")
        check(not app.errors, app.errors)
        log(f"rate card example {example / 100:.2f}; invitation {offered / 100:.2f}")


def withdraw_offer(browser, log):
    """A driver withdraws an offer and sends a lower one; the rider only ever sees the open offer."""
    with server(pilot=False) as base, mobile_app(base) as url:
        rid = demo_post(base, "rider-a", "/itineraries", {"request_id": "withdraw-0001", "origin_id": "v1-katy-0", "destination_id": "v1-iah-0",
                        "pickup_at": (datetime.now(timezone.utc) + timedelta(hours=3)).isoformat(), "return_at": None,
                        "vehicle": "SEDAN", "seats": 1, "bags": 1})["ride_ids"][0]
        web = Screen(browser, base, "web-wd")
        web.as_demo("Driver A")
        web.tap("+30%")
        check("Waiting for rider" in web.text(), "offer sent")
        web.tap("Withdraw offer")
        check("Offer withdrawn" in web.toast(), "withdrawn: " + web.toast())
        check(demo_get(base, "rider-a", f"/requests/{rid}/offers") == [], "rider sees no offer")
        check("You withdrew your offer" in web.text(), "driver told they can offer again")
        web.tap("Suggested")
        offers = demo_get(base, "rider-a", f"/requests/{rid}/offers")
        invite = demo_get(base, "driver-a", "/invitations")[0]
        check(len(offers) == 1 and offers[0]["pricing"]["driver_fare_cents"] == invite["suggested_fare_cents"], "rider sees only the new offer")
        log("web driver withdrew a +30% offer and sent the suggested fare")

        phone = Phone(browser, url, "phone-wd")
        phone.be("Driver A")
        phone.tab("Today")
        phone.tap("Withdraw offer", exact=True)
        time.sleep(1.0)
        check(demo_get(base, "rider-a", f"/requests/{rid}/offers") == [], "phone withdraw reached the server")
        check(not web.errors and not phone.errors, web.errors + phone.errors)
        log("phone driver withdrew the offer too")


def shared_rides(browser, log):
    """Two riders near each other going to IAH share a car: both say yes, one driver takes the whole trip."""
    with server(pilot=False) as base, mobile_app(base) as url:
        web = Screen(browser, base, "web-share")
        web.tap("Up to 1 stop · save 20%")
        web.tap("Request offers")
        check("also looking for a rider to share with" in web.toast(), "web booking with sharing: " + web.toast())
        a = demo_get(base, "rider-a", "/requests")[0]
        check(a["sharing"]["status"] == "LOOKING", "rider A is looking")
        b = demo_post(base, "rider-b", "/itineraries", {"request_id": "share-e2e-0001", "origin_id": "v1-katy-0", "destination_id": a["airport"] and "v1-iah-0",
                      "pickup_at": (datetime.fromisoformat(a["pickup_at"]) + timedelta(minutes=5)).isoformat(), "return_at": None,
                      "vehicle": "SEDAN", "seats": 1, "bags": 1})["ride_ids"][0]

        phone = Phone(browser, url, "phone-share")
        phone.be("Rider B")
        phone.tab("Trips")
        phone.tap("Up to 1 stop · save 20%", exact=True)
        time.sleep(1.0)
        check(phone.page.get_by_test_id("sharing-offer").count() == 1, "phone rider B is offered a shared trip: " + phone.text()[-400:])
        web.tab("Trips")
        price = web.page.locator("[data-share-price]")
        check(price.count() == 1 and "Share and pay" in price.inner_text(), "web rider A is offered the same shared trip")
        mine = int(price.get_attribute("data-share-price"))
        check("rider-b" not in web.text() and "Rider B" not in web.text(), "riders don't see each other")
        web.tap("Share")
        check("tell you when everyone has said yes" in web.toast(), web.toast())
        phone.tap("Share", exact=True)
        time.sleep(1.0)
        check(phone.page.get_by_test_id("sharing-matched").count() == 1, "phone shows matched")
        log(f"both riders said yes; rider A pays {mine / 100:.2f}")

        phone.be("Driver B")
        phone.tab("Today")
        check("You earn" in phone.page.get_by_test_id("shared-earn").inner_text(), "phone driver sees the shared trip")
        web.as_demo("Driver A")
        card = web.page.locator("[data-shared-trip]")
        check(card.count() == 1 and "Shared trip · Katy → IAH" in card.inner_text() and "2 riders" in card.inner_text(), "web driver sees one shared job")
        web.tap("Take shared trip")
        check("Shared trip added" in web.toast(), web.toast())
        rides = [r for r in demo_get(base, "rider-a", "/requests") + demo_get(base, "rider-b", "/requests") if r["id"] in (a["id"], b)]
        check(all(r["status"] == "ASSIGNED" and r["driver"] == "driver-a" for r in rides) and len(rides) == 2, "both rides assigned to driver A")
        check(next(r for r in rides if r["id"] == a["id"])["locked_pricing"]["driver_fare_cents"] == mine, "rider A's locked fare is the shared price")
        web.tab("Rides")
        stop = web.page.locator("[data-shared-stop]")
        check(stop.count() >= 1 and "Shared trip · pick up 1st of 2" in stop.first.inner_text(), "driver sees the stop order")
        web.as_demo("Rider A")
        web.tab("Trips")
        check("Shared ride · you're picked up" in web.text(), "rider A sees the shared ride")
        check(not web.errors and not phone.errors, web.errors + phone.errors)
        log("driver A took the shared trip: two rides, one car, each with its own PIN")


def airport_dropoff(base, driver, key):
    """API: a Katy → IAH ride for rider A that driver finishes now (the ride-back anchor)."""
    pickup = datetime.now(timezone.utc) + timedelta(seconds=70)
    demo_post(base, "rider-a", "/itineraries", {"request_id": key + "-0001", "origin_id": "v1-katy-0", "destination_id": "v1-iah-0",
              "pickup_at": pickup.isoformat(), "return_at": None, "vehicle": "SEDAN", "seats": 1, "bags": 1})
    invite = next(i for i in demo_get(base, driver, "/invitations") if i["direction"] == "TO_AIRPORT")
    demo_post(base, driver, f"/invitations/{invite['invitation_id']}/bid", {"request_id": key + "-0002", "driver_fare_cents": 5500})
    ride = next(r for r in demo_get(base, "rider-a", "/requests") if r["status"] == "REQUESTED")
    demo_post(base, "rider-a", f"/requests/{ride['id']}/accept", {"offer_id": demo_get(base, "rider-a", f"/requests/{ride['id']}/offers")[0]["offer_id"]})
    version = lambda: next(r for r in demo_get(base, "rider-a", "/requests") if r["id"] == ride["id"])["version"]
    for n, stage in enumerate(("EN_ROUTE", "ARRIVED")):
        demo_post(base, driver, f"/requests/{ride['id']}/driver-stage", {"request_id": f"{key}-st{n}", "expected_version": version(), "stage": stage})
    pin = demo_post(base, "rider-a", f"/requests/{ride['id']}/issue-pin", {"request_id": key + "-pin", "expected_version": version(), "identity_matched": True})["pin"]
    time.sleep(max(0, (pickup - datetime.now(timezone.utc)).total_seconds() + 2))
    demo_post(base, driver, f"/requests/{ride['id']}/start", {"request_id": key + "-go", "expected_version": version(), "pin": pin})
    demo_post(base, driver, f"/requests/{ride['id']}/complete", {"request_id": key + "-end", "expected_version": version()})
    return ride["id"]

def flash_discounts(browser, log):
    """After an airport drop-off a driver lists the empty trip home at 30% off; riders see it and get the offer."""
    with server(pilot=False) as base, mobile_app(base) as url:
        airport_dropoff(base, "driver-a", "flash-e2e")
        web = Screen(browser, base, "web-flash")
        web.as_demo("Driver A")
        web.tab("Rides")
        check("Driving home empty? Offer a flash discount" in web.text(), "web driver is offered a flash listing: " + web.text()[-500:])
        post = web.page.get_by_role("button", name="Offer a flash discount")
        check(post.is_disabled(), "listing needs 'still at the airport' first")
        web.page.locator("input[id^=flash-here-]").check()
        time.sleep(0.8)
        web.tap("30% off")
        web.tap("Offer a flash discount")
        check("Listed. Riders going to Katy" in web.toast(), web.toast())
        check(web.page.locator('[data-my-flash="OPEN"]').count() == 1, "driver sees the open listing")
        listing = demo_get(base, "rider-b", "/empty-legs")
        check(len(listing) == 1 and listing[0]["discount_percent"] == 30 and "driver" not in json.dumps(listing), f"riders see one anonymous listing: {listing}")
        log(f"driver A listed IAH → Katy at 30% off, about ${listing[0]['flash_total_cents'] / 100:.2f} instead of ${listing[0]['regular_total_cents'] / 100:.2f}")

        phone = Phone(browser, url, "phone-flash")
        phone.be("Rider A")
        phone.tab("Book")
        check(phone.page.get_by_test_id("flash-listing").count() == 1, "phone rider sees the listing: " + phone.text()[:500])
        phone.page.get_by_test_id("flash-use").click()
        time.sleep(0.8)
        phone.page.get_by_test_id("request-offers").click()
        time.sleep(1.5)
        phone.tab("Trips")
        check(phone.page.get_by_test_id("flash-offer").count() == 1, "phone rider gets the flash offer: " + phone.text()[:600])

        web.as_demo("Rider B")
        web.tab("Book")
        banner = web.page.locator("[data-flash-listing]")
        check(banner.count() == 1 and "Empty car leaving IAH for Katy · save 30%" in banner.inner_text(), "web rider sees the listing")
        web.tap("Use this")
        web.tap("Request offers")
        web.tab("Trips")
        chip = web.page.locator('[data-flash="30"]')
        check(chip.count() == 1, "web rider gets the flash offer: " + web.text()[-600:])
        web.tap("Accept for")
        check("Ride confirmed" in web.toast(), web.toast())
        mine = [r for r in demo_get(base, "rider-b", "/requests") if r["status"] == "ASSIGNED"]
        check(len(mine) == 1 and mine[0]["locked_pricing"]["flash_discount_percent"] == 30 and mine[0]["driver"] == "driver-a", "rider B booked at 30% off")
        log(f"rider B booked the flash ride for ${mine[0]['locked_pricing']['total_cents'] / 100:.2f}")

        phone.tab("Book")
        phone.tab("Trips")
        check(phone.page.get_by_test_id("flash-offer").count() == 0, "rider A's flash offer was withdrawn")
        web.as_demo("Driver A")
        web.tab("Rides")
        check(web.page.locator('[data-my-flash="TAKEN"]').count() == 1, "driver sees the listing was taken")
        check(not web.errors and not phone.errors, web.errors + phone.errors)
        log("first rider to accept took it; the other flash offer was withdrawn")



PHOTON_SAMPLE = {"features": [
    {"geometry": {"coordinates": [-95.8113, 29.7714]},
     "properties": {"name": "Katy Mills", "street": "Katy Mills Circle", "housenumber": "5000", "city": "Katy", "state": "Texas"}},
    {"geometry": {"coordinates": [-95.8240, 29.7905]}, "properties": {"name": "Katy City Park", "city": "Katy", "state": "Texas"}}]}
PHOTON_REVERSE = {"features": [
    {"geometry": {"coordinates": [-95.3698, 29.7604]},
     "properties": {"name": "Discovery Green", "street": "McKinney Street", "city": "Houston", "state": "Texas"}}]}

def where_to(browser, log):
    """Uber-style booking: current location, address search, map, price up front, Book now; the driver accepts."""
    with server(pilot=False) as base:
        web = Screen(browser, base, "where-to", where_to=True)
        # Our /geo/* search is answered by the test (public places only); the browser shares a test position.
        web.page.route("**/geo/api/?*", lambda r: r.fulfill(status=200, content_type="application/json", body=json.dumps(PHOTON_SAMPLE)))
        web.page.route("**/geo/reverse?*", lambda r: r.fulfill(status=200, content_type="application/json", body=json.dumps(PHOTON_REVERSE)))
        web.page.context.grant_permissions(["geolocation"], origin=base)
        web.page.context.set_geolocation({"latitude": 29.7604, "longitude": -95.3698})
        check("Where to?" in web.text() and web.page.locator("[data-where-open]").count() == 1, "the booking screen opens on Where to?")
        web.page.click('[data-here]')
        try:
            web.page.wait_for_function("() => document.querySelector('[data-here]')?.textContent.includes('Discovery Green')", timeout=8000)
        except Exception:
            raise JourneyFailed("current location becomes the pickup: " + web.text()[:300])
        web.page.click("[data-where-open]")
        time.sleep(0.4)
        check(web.page.input_value("#where-pickup").startswith("Discovery Green"), "search opens with the pickup filled in")
        web.page.fill("#where-pickup", "Katy Mi")
        time.sleep(1.2)
        web.page.click('[data-suggest^="Katy Mills"]')
        time.sleep(0.6)
        web.page.fill("#where-dropoff", "bush")
        time.sleep(0.6)
        web.page.click('[data-suggest^="Bush Intercontinental"]')
        time.sleep(1.5)
        price = web.page.locator("[data-book-now-price]").first.get_attribute("data-book-now-price")
        check(price and int(price) > 0, "a fixed price shows before booking")
        check("Katy Mills → IAH airport" in web.text() and web.page.locator("svg.sketch").count() == 1
              and web.page.locator(".car-row.on").count() == 1, "map, trip and the chosen car show: " + web.text()[:400])
        web.page.click("[data-where-book]")
        time.sleep(1.5)
        check("Booked at a fixed price" in web.toast(), web.toast())
        ride = demo_get(base, "rider-a", "/requests")[0]
        check(ride["price_mode"] == "BOOK_NOW" and ride["pickup_point"]["label"].startswith("Katy Mills") and ride["airport"] == "IAH",
              f"the ride keeps the exact points: {ride.get('pickup_point')}")
        log(f"rider booked Katy Mills → IAH at a fixed ${int(price) / 100:.2f}")

        web.as_demo("Driver A")
        card = web.page.locator("[data-book-now]")
        check(card.count() == 1, "the driver sees a fixed-price ride: " + web.text()[:600])
        check("Katy Mills" not in web.text(), "drivers don't see the address before the ride is theirs")
        web.tap("Accept for")
        check("Ride added" in web.toast(), web.toast())
        web.tab("Rides")
        exact = web.page.locator("[data-exact-points]")
        check(exact.count() >= 1 and "Katy Mills" in exact.first.inner_text(), "the assigned driver sees the exact pickup")
        check("destination=29.7714%2C-95.8113" in web.page.content() or "29.7714" in web.page.content(), "navigation links go to the exact pickup")
        web.as_demo("Rider A")
        web.tab("Trips")
        check("Katy Mills → IAH airport" in web.text(), "rider sees the trip by place: " + web.text()[:500])
        web.tab("Book")
        check("Katy Mills" in web.text() and web.page.locator(".place-row").count() >= 3, "airports and recent places show on the home screen")
        web.tap("Pick a test place instead")
        check(web.page.locator("#pickup").count() == 1, "the test-place form is one tap away")
        check(not web.errors, web.errors)
        log("first driver to accept got it; exact pickup only after assignment; recent places kept")



def mobile_where_to(browser, log):
    """Phone app: current location, search, map, prices, Book now."""
    with server(pilot=False) as base, mobile_app(base) as url:
        phone = Phone(browser, url, "phone-where-to", where_to=True)
        phone.page.route("**/geo/api/?*", lambda r: r.fulfill(status=200, content_type="application/json", body=json.dumps(PHOTON_SAMPLE)))
        phone.page.route("**/geo/reverse?*", lambda r: r.fulfill(status=200, content_type="application/json", body=json.dumps(PHOTON_REVERSE)))
        phone.page.context.grant_permissions(["geolocation"])
        phone.page.context.set_geolocation({"latitude": 29.7604, "longitude": -95.3698})
        phone.be("Rider A")
        phone.tab("Book")
        check(phone.page.get_by_test_id("where-open").count() == 1, "phone opens on Where to?: " + phone.text()[:300])
        phone.page.get_by_test_id("where-here").click()
        for _ in range(20):
            if "Pickup: Discovery Green" in phone.text():
                break
            time.sleep(0.4)
        check("Pickup: Discovery Green" in phone.text(), "current location becomes the pickup: " + phone.text()[:300])
        phone.page.get_by_test_id("where-open").click()
        time.sleep(0.5)
        phone.page.get_by_test_id("where-dropoff").fill("bush")
        time.sleep(0.6)
        phone.page.get_by_test_id("suggestion").first.click()
        time.sleep(1.5)
        check(phone.page.get_by_test_id("car-SEDAN").count() == 1 and phone.page.get_by_test_id("where-book").count() == 1,
              "the ride screen shows the car and price: " + phone.text()[:500])
        price = phone.page.get_by_test_id("book-now-price").first.inner_text()
        phone.page.get_by_test_id("where-book").click()
        time.sleep(1.5)
        ride = demo_get(base, "rider-a", "/requests")[0]
        check(ride["price_mode"] == "BOOK_NOW" and ride["pickup_point"]["label"].startswith("Discovery Green") and ride["airport"] == "IAH",
              f"the phone booked from the current location: {ride.get('pickup_point')}")
        check(not phone.errors, phone.errors)
        log(f"phone rider booked Discovery Green → IAH at {price} from their current location")


def drive_to_dropoff(base, driver, rid, key, pickup):
    """API: en route, arrived, PIN, start (once the pickup time comes)."""
    version = lambda: next(r for r in demo_get(base, "rider-a", "/requests") if r["id"] == rid)["version"]
    for n, stage in enumerate(("EN_ROUTE", "ARRIVED")):
        demo_post(base, driver, f"/requests/{rid}/driver-stage", {"request_id": f"{key}-st{n}", "expected_version": version(), "stage": stage})
    pin = demo_post(base, "rider-a", f"/requests/{rid}/issue-pin", {"request_id": key + "-pin", "expected_version": version(), "identity_matched": True})["pin"]
    time.sleep(max(0, (pickup - datetime.now(timezone.utc)).total_seconds() + 2))
    demo_post(base, driver, f"/requests/{rid}/start", {"request_id": key + "-go", "expected_version": version(), "pin": pin})


def pay_options(browser, log):
    """Drivers choose bookings only (paid directly) or bookings with payment (in the app, 5% fee); riders choose too."""
    with server(pilot=False) as base:
        web = Screen(browser, base, "pay-options")
        # Driver A takes bookings only and is paid in cash or Zelle.
        web.as_demo("Driver A")
        web.page.click("[data-pay-settings] summary")
        web.page.click('[data-pay-settings] .seg button:has-text("Bookings only")')
        time.sleep(0.4)
        web.page.click('[data-pay-settings] .chips button:has-text("Zelle")')
        time.sleep(0.4)
        web.page.click('[data-pay-settings] button:has-text("Save")')
        time.sleep(1.3)
        settings = demo_get(base, "driver-a", "/payment-settings")
        check(settings["collect"] == "DIRECT" and settings["direct_methods"] == ["CASH", "ZELLE"], f"driver settings saved: {settings}")

        # Rider A pays the driver directly.
        web.as_demo("Rider A")
        web.set_time("#pickup", 3)
        web.page.click('[data-pay-choice] button:has-text("Pay the driver")')
        time.sleep(0.4)
        web.tap("Request offers")
        check("Ride requested" in web.toast(), web.toast())
        ride = demo_get(base, "rider-a", "/requests")[0]
        check(ride["pay_with"] == "DIRECT", f"the ride keeps the rider's choice: {ride.get('pay_with')}")
        web.as_demo("Driver A")
        check(web.page.locator('[data-invite-pay="DIRECT"]').count() == 1, "the driver sees the rider pays directly: " + web.text()[:500])
        web.page.fill("input[id^=fare-]", "55")
        web.tap("Send offer")
        web.as_demo("Rider A")
        web.tab("Trips")
        chip = web.page.locator('[data-offer-pay="DIRECT"]')
        check(chip.count() == 1 and "Cash, Zelle" in chip.inner_text(), "the offer says how to pay: " + web.text()[:600])
        web.tap("Accept for")
        rid = ride["id"]
        drive_to_dropoff(base, "driver-a", rid, "pay-a", datetime.fromisoformat(ride["pickup_at"]))
        web.as_demo("Driver A")
        web.tab("Rides")
        check("The rider pays you" in web.text() and "You owe the co-op" in web.text(), "the driver sees what to collect: " + web.text()[:600])
        web.page.click('[data-driver-pay] .seg button:has-text("Zelle")')
        time.sleep(0.6)
        web.tap("Paid at pickup")
        check("Payment recorded" in web.toast(), web.toast())
        done = next(r for r in demo_get(base, "rider-a", "/requests") if r["id"] == rid)
        check(done["collection_status"] == "COLLECTED" and done["collected_method"] == "ZELLE" and done["locked_pricing"]["driver_payout_cents"] == 5500,
              f"direct pay: the driver keeps the whole fare: {done.get('collection_status')} {done['locked_pricing']}")
        web.tap("Complete trip")
        web.as_demo("Rider A")
        web.tab("Trips")
        check("Your driver confirmed payment: Zelle" in web.text() or "Paid to the driver" in web.text() or "Completed" in web.text(), web.text()[:500])
        log("bookings only: rider paid Driver A by Zelle at pickup; driver kept the whole $55.00 fare")

        # Driver B takes payment in the app: the app keeps 5%.
        demo_post(base, "driver-b", "/payment-settings", {"request_id": "pay-b-set", "collect": "IN_APP", "direct_methods": [],
                  "expected_version": demo_get(base, "driver-b", "/payment-settings")["version"]})
        pickup = datetime.now(timezone.utc) + timedelta(seconds=70)
        demo_post(base, "rider-a", "/itineraries", {"request_id": "pay-b-0001", "origin_id": "v1-katy-0", "destination_id": "v1-iah-0",
                  "pickup_at": pickup.isoformat(), "return_at": None, "vehicle": "SEDAN", "seats": 1, "bags": 1, "pay_with": "IN_APP"})
        invite = next(i for i in demo_get(base, "driver-b", "/invitations") if i["direction"] == "TO_AIRPORT")
        check(invite["collection"] == "IN_APP", f"driver B's invitation is paid in the app: {invite.get('collection')}")
        check(not any(i["invitation_id"] == invite["invitation_id"] for i in demo_get(base, "driver-a", "/invitations")),
              "a bookings-only driver isn't invited to an in-app ride")
        demo_post(base, "driver-b", f"/invitations/{invite['invitation_id']}/bid", {"request_id": "pay-b-0002", "driver_fare_cents": 5500})
        ride = next(r for r in demo_get(base, "rider-a", "/requests") if r["status"] == "REQUESTED")
        demo_post(base, "rider-a", f"/requests/{ride['id']}/accept", {"offer_id": demo_get(base, "rider-a", f"/requests/{ride['id']}/offers")[0]["offer_id"]})
        drive_to_dropoff(base, "driver-b", ride["id"], "pay-b", pickup)
        web.as_demo("Driver B")
        web.tab("Rides")
        web.tap("Request payment")
        check("Payment requested" in web.toast(), web.toast())
        web.as_demo("Rider A")
        web.tab("Trips")
        check(web.page.locator('[data-rider-pay="REQUESTED"]').count() == 1, "the rider is asked to pay: " + web.text()[:500])
        web.tap("Pay $")
        check("Paid" in web.toast(), web.toast())
        paid = next(r for r in demo_get(base, "rider-a", "/requests") if r["id"] == ride["id"])
        p = paid["locked_pricing"]
        check(paid["collection_status"] == "PAID" and p["app_fee_cents"] == -(-p["total_cents"] * 5 // 100)
              and p["driver_payout_cents"] == 5500 - p["app_fee_cents"],
              f"in-app: 5% of the fare covers card costs: {p}")
        web.as_demo("Driver B")
        web.tab("Rides")
        web.tap("Complete trip")
        web.tab("Earnings")
        check(web.page.locator("[data-collections]").count() == 1 and "In the app: 1 ride" in web.text(), "earnings split by how drivers were paid: " + web.text()[:600])
        check(not web.errors, web.errors)
        log(f"with payment: rider paid ${p['total_cents'] / 100:.2f} in the app; Driver B got ${p['driver_payout_cents'] / 100:.2f} after the 5% fee")


def mobile_pay_options(browser, log):
    """Phone app: a bookings-only driver, a rider who pays the driver directly, cash at drop-off."""
    with server(pilot=False) as base, mobile_app(base) as url:
        phone = Phone(browser, url, "phone-pay")
        phone.be("Driver A")
        phone.tab("Today")
        phone.page.get_by_role("radio", name="Bookings only").click()
        time.sleep(0.4)
        phone.page.get_by_role("checkbox", name="Ways riders can pay you directly: Zelle").click()
        time.sleep(0.4)
        phone.page.get_by_test_id("save-pay-settings").click()
        time.sleep(1.2)
        settings = demo_get(base, "driver-a", "/payment-settings")
        check(settings["collect"] == "DIRECT" and "ZELLE" in settings["direct_methods"], f"phone saved the driver's choice: {settings}")
        phone.be("Rider A")
        phone.tab("Book")
        phone.page.get_by_role("radio", name="Pay the driver").click()
        time.sleep(0.4)
        phone.page.get_by_test_id("request-offers").click()
        time.sleep(1.5)
        first = demo_get(base, "rider-a", "/requests")[0]
        check(first["pay_with"] == "DIRECT", "the phone sends the rider's payment choice")
        demo_post(base, "rider-a", f"/requests/{first['id']}/cancel", {"request_id": "mpay-cancel", "expected_version": first["version"]})
        # A ride starting now, paid directly.
        pickup = datetime.now(timezone.utc) + timedelta(seconds=70)
        demo_post(base, "rider-a", "/itineraries", {"request_id": "mpay-0001", "origin_id": "v1-katy-0", "destination_id": "v1-iah-0",
                  "pickup_at": pickup.isoformat(), "return_at": None, "vehicle": "SEDAN", "seats": 1, "bags": 1, "pay_with": "DIRECT"})
        invite = min(demo_get(base, "driver-a", "/invitations"), key=lambda i: i["pickup_window_start"])
        demo_post(base, "driver-a", f"/invitations/{invite['invitation_id']}/bid", {"request_id": "mpay-0002", "driver_fare_cents": 5500})
        ride = min((r for r in demo_get(base, "rider-a", "/requests") if r["status"] == "REQUESTED"), key=lambda r: r["pickup_at"])
        offers = demo_get(base, "rider-a", f"/requests/{ride['id']}/offers")
        check(offers and offers[0]["pricing"]["collection"] == "DIRECT", f"the offer is paid directly: {offers}")
        demo_post(base, "rider-a", f"/requests/{ride['id']}/accept", {"offer_id": offers[0]["offer_id"]})
        drive_to_dropoff(base, "driver-a", ride["id"], "mpay-ride", pickup)
        phone.be("Driver A")
        phone.tab("Rides")
        check("The rider pays you" in phone.text(), "the phone driver sees what to collect: " + phone.text()[:500])
        phone.page.get_by_test_id("paid-dropoff-" + ride["id"]).click()
        time.sleep(1.2)
        done = next(r for r in demo_get(base, "rider-a", "/requests") if r["id"] == ride["id"])
        check(done["collection_status"] == "COLLECTED" and done["collected_moment"] == "DROPOFF", f"cash recorded at drop-off: {done.get('collection_status')}")
        phone.be("Rider A")
        phone.tab("Trips")
        check("Your driver confirmed payment: Cash" in phone.text(), "the rider sees the driver confirmed payment: " + phone.text()[:500])
        check(not phone.errors, phone.errors)
        log("phone: bookings-only driver collected cash at drop-off; the rider saw the confirmation")


def admin_team(browser, log):
    """#137: invite a staff account, it accepts; an elevated role waits for a second admin; suspension stops access."""
    with server(pilot=False) as base:
        context = browser.new_context(viewport={"width": 1280, "height": 900})
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("dialog", lambda d: d.accept())
        page.goto(base + "/admin")
        page.wait_for_selector("#staff-pick")

        def be(staff):
            page.select_option("#staff-pick", staff)
            time.sleep(1.2)

        def team(tab="members"):
            page.click('nav button[data-section="team"]')
            time.sleep(1.0)
            page.click(f'[data-team-tab="{tab}"]')
            time.sleep(1.0)

        def toast():
            box = page.locator("#toast")
            return box.inner_text() if box.is_visible() else ""

        be("staff-new")
        check("Join the team" in page.inner_text("main") and "No team role yet" in page.inner_text("main"), "a new staff account sees no console")
        be("staff-admin")
        team()
        check(page.locator("[data-invite]").get_attribute("data-invite") == "1", "one staff account can be invited")
        card = page.locator("[data-invite]")
        card.locator("select").nth(1).select_option("SUPPORT")
        card.locator("input").fill("Weekend support cover")
        card.get_by_role("button", name="Send invitation").click()
        time.sleep(1.0)
        check("Invitation sent" in toast(), "invite sent: " + toast())
        be("staff-new")
        page.locator("[data-my-invite]").get_by_role("button", name="Accept").click()
        time.sleep(1.4)
        check("Support agent" in page.inner_text("aside"), "the new member is now support: " + page.inner_text("aside")[:80])

        be("staff-admin")
        team()
        row = page.locator('tr[data-member="staff-ops"]')
        row.locator("select").first.select_option("TREASURER")
        row.locator('input[placeholder="Reason"]').fill("Month-end help")
        row.get_by_role("button", name="Change role").click()
        time.sleep(1.0)
        check("second admin" in toast(), "elevated role waits: " + toast())
        team("requests")
        check("Needs a second admin" in page.inner_text("main") and "A different admin decides this" in page.inner_text("main"), "the asker can't approve")
        be("reviewer")
        team("requests")
        req = page.locator("tr[data-request]").first
        req.locator("input").fill("Checked with the board")
        req.get_by_role("button", name="Approve").click()
        time.sleep(1.0)
        be("staff-ops")
        check("Treasurer" in page.inner_text("aside"), "approved role applied")

        be("staff-admin")
        team()
        row = page.locator('tr[data-member="staff-support"]')
        row.locator('input[placeholder="Reason"]').fill("Account review")
        row.get_by_role("button", name="Suspend").click()
        time.sleep(1.0)
        check("Suspended" in page.locator('tr[data-member="staff-support"]').inner_text(), "suspended in the roster")
        be("staff-support")
        check("suspended" in page.inner_text("main"), "a suspended member is refused: " + page.inner_text("main")[:100])
        be("staff-auditor")
        page.click('nav button[data-section="audit"]')
        time.sleep(1.0)
        page.select_option('select[aria-label="Kind of change"]', "team.")
        time.sleep(1.0)
        check(page.locator("[data-audit]").count() == 1 and "Account review" in page.inner_text("main"), "the auditor sees the team history")
        team("permissions")
        check(page.locator("[data-permissions]").count() == 1, "permission matrix shown")
        check(not errors, errors)
        context.close()
        log("invite accepted, elevated role approved by a second admin, suspension enforced, history in the audit log")


def admin_console(browser, log):
    """Co-op team console: each role sees its own sections, safety closes a report, an admin changes a role, the auditor reads the log."""
    with server(pilot=False) as base:
        pickup = datetime.now(timezone.utc) + timedelta(hours=3)
        demo_post(base, "rider-a", "/itineraries", {"request_id": "adm-itin-001", "origin_id": "v1-katy-0", "destination_id": "v1-iah-0",
                  "pickup_at": pickup.isoformat(), "return_at": None, "vehicle": "SEDAN", "seats": 1, "bags": 1})
        ride = demo_get(base, "rider-a", "/requests")[0]
        demo_post(base, "rider-a", f"/requests/{ride['id']}/safety-report", {"request_id": "adm-case-001", "category": "OTHER"})
        context = browser.new_context(viewport={"width": 1280, "height": 860})
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(base + "/admin")
        page.wait_for_selector("#staff-pick")

        def be(staff):
            page.select_option("#staff-pick", staff)
            time.sleep(1.2)

        def section(name):
            page.click(f'nav button[data-section="{name}"]')
            time.sleep(1.0)

        def nav():
            return [b.get_attribute("data-section") for b in page.locator("nav button").all()]

        def toast():
            box = page.locator("#toast")
            return box.inner_text() if box.is_visible() else ""

        be("staff-support")
        check("Support agent" in page.inner_text("aside") and "audit" not in nav() and "rides" in nav(), f"support sections: {nav()}")
        check(page.locator("[data-attention]").count() == 1 and "Safety report" in page.inner_text("main"), "the overview flags the safety report")
        section("rides")
        page.click(f'tr[data-ride="{ride["id"]}"]')
        time.sleep(1.0)
        detail = page.locator(f'[data-ride-detail="{ride["id"]}"]')
        check(detail.count() == 1 and "Rider A" in detail.inner_text() and "Katy" in detail.inner_text(), "support opens the ride")
        page.keyboard.press("Escape")
        section("safety")
        check(page.get_by_role("button", name="Start review").count() == 0, "support can read reports but not decide")

        be("staff-safety")
        section("safety")
        page.get_by_role("button", name="Start review").click()
        time.sleep(1.2)
        check("being reviewed" in toast(), toast())
        page.get_by_role("button", name="Close report").click()
        time.sleep(1.2)
        check("No open safety reports" in page.inner_text("main"), "the report is closed")

        be("staff-admin")
        section("team")
        row = page.locator('tr[data-member="staff-support"]')
        row.locator("select").first.select_option("MEMBERSHIP")
        row.locator('input[placeholder="Reason"]').fill("Month-end cover")
        row.get_by_role("button", name="Change role").click()
        time.sleep(1.2)
        check("Role changed" in toast() and "Membership" in page.locator('tr[data-member="staff-support"]').inner_text(), toast())

        be("staff-auditor")
        check("team" in nav() and "audit" in nav(), f"auditor sections: {nav()}")
        section("audit")
        text = page.inner_text("main")
        check(page.locator("[data-audit]").get_attribute("data-audit") == "3" and "Month-end cover" in text and "SUPPORT → MEMBERSHIP" in text,
              "the auditor sees every change: " + str(page.locator("[data-audit]").get_attribute("data-audit")) + " " + text.replace("\n", " / ")[:700])
        section("team")
        check(page.get_by_role("button", name="Change role").count() == 0, "the auditor can't change roles")
        check(not errors, errors)
        context.close()
        log("support read a ride, safety closed the report, an admin changed a role, the auditor saw all 3 changes")


def own_rides(browser, log):
    """A driver runs their own business: customers join by code, book them directly, and confirm rides the driver enters."""
    with server(pilot=False) as base:
        web = Screen(browser, base, "own-rides")
        web.as_demo("Driver A")
        web.tab("Calendar")
        check(web.page.locator("[data-business-off]").count() == 1, "the calendar invites the driver to turn on My business")
        # Every day, all day, so the journey runs whatever day and hour it is.
        web.page.locator("[data-business-form] .chips button:has-text('Sun')").click()
        time.sleep(0.4)
        for field, value in (("#biz-start", "00:00"), ("#biz-end", "23:59")):
            web.page.fill(field, value)
            web.page.dispatch_event(field, "change")
        web.page.fill("#biz-name", "Katy Airport Cars")
        web.tap("Turn on My business")
        time.sleep(1.2)
        code = web.page.locator("[data-invite-code]").inner_text().strip()
        check(code.startswith("RG-"), "invite code shown: " + code)

        # A regular customer adds the driver with the code.
        web.as_demo("Rider A")
        web.tab("Account")
        web.page.fill("#driver-code", code)
        web.page.locator("[data-my-drivers] button:has-text('Add')").click()
        time.sleep(1.2)
        check("Driver added" in web.toast() and web.page.locator("[data-my-driver='driver-a']").count() == 1, web.toast())

        # They book that driver directly from the Book screen.
        web.tab("Book")
        web.set_time("#pickup", 4 * 60)
        web.page.select_option("#book-driver", "driver-a")
        time.sleep(0.4)
        web.page.locator("[data-driver-choice] .seg button:has-text('Only this driver')").click()
        time.sleep(0.4)
        web.tap("Request offers")
        check("Ride requested" in web.toast(), web.toast())
        invited = demo_get(base, "driver-a", "/invitations")
        check(len(invited) == 1 and not demo_get(base, "driver-b", "/invitations"), "only the chosen driver is asked")

        # The owner sees it on the calendar, then enters a ride for the same customer.
        web.as_demo("Driver A")
        web.tab("Calendar")
        check(web.page.locator("[data-cal-item='REQUEST']").count() == 1, "the request is on the calendar: " + web.text()[:500])
        web.page.click("#add-ride summary")
        web.page.select_option("#add-from", "IAH")
        time.sleep(0.4)
        web.page.select_option("#add-to", "Katy")
        time.sleep(0.4)
        tomorrow = (datetime.now() + timedelta(days=1)).replace(hour=15, minute=0, second=0, microsecond=0)
        web.page.fill("#add-at", tomorrow.strftime("%Y-%m-%dT%H:%M"))
        web.page.dispatch_event("#add-at", "change")
        web.tap("Send to customer")
        check("Sent" in web.toast(), web.toast())

        # The customer confirms it from Trips; it's booked with the owner at once.
        web.as_demo("Rider A")
        web.tab("Trips")
        card = web.page.locator("[data-proposal]")
        check(card.count() == 1 and "Katy Airport Cars booked a ride for you" in card.inner_text(), web.text()[:500])
        card.get_by_role("button", name="Confirm").click()
        time.sleep(1.2)
        check("Confirmed" in web.toast(), web.toast())
        rides = demo_get(base, "rider-a", "/requests")
        check(any(r["status"] == "ASSIGNED" for r in rides), "the entered ride is booked with the owner")

        web.as_demo("Driver A")
        web.tab("Calendar")
        web.page.locator(".seg button:has-text('Week')").click()
        time.sleep(1.0)
        check(web.page.locator("[data-cal-week] .cal-chip").count() == 2, "the week shows both rides: " + web.text()[:600])
        web.page.locator(".seg button:has-text('List')").click()
        time.sleep(1.0)
        check(web.page.locator("[data-cal-item='RIDE']").count() == 1 and "Confirmed" in web.text(), "the list shows the booked ride")
        check(not web.errors, web.errors)
        log(f"own business: customer joined with {code}, booked the driver directly, and confirmed a ride the driver entered")


def mobile_own_rides(browser, log):
    """Phone app: a driver turns on My business, a rider adds them by code and confirms a ride the driver entered."""
    with server(pilot=False) as base, mobile_app(base) as url:
        phone = Phone(browser, url, "phone-own")
        phone.be("Driver A")
        phone.tab("Calendar")
        phone.page.get_by_test_id("biz-name").fill("Katy Airport Cars")
        phone.page.get_by_test_id("biz-start").fill("00:00")
        phone.page.get_by_test_id("biz-end").fill("23:59")
        phone.page.get_by_test_id("day-Sun").click()
        phone.page.get_by_test_id("save-business").click()
        time.sleep(1.5)
        code = demo_get(base, "driver-a", "/business")["invite_code"]
        check(demo_get(base, "driver-a", "/business")["enabled"] and code in phone.text(), "phone turned on My business: " + phone.text()[:400])

        phone.be("Rider A")
        phone.tab("Trips")
        phone.page.get_by_test_id("driver-code").fill(code)
        phone.page.get_by_test_id("add-driver").click()
        time.sleep(1.5)
        check(demo_get(base, "rider-a", "/my-drivers")[0]["business_name"] == "Katy Airport Cars", "the rider added the driver on the phone")

        phone.be("Driver A")
        phone.tab("Calendar")
        tomorrow = (datetime.now() + timedelta(days=1)).replace(hour=15, minute=0, second=0, microsecond=0)
        phone.page.get_by_test_id("add-at").fill(tomorrow.strftime("%Y-%m-%dT%H:%M"))
        phone.page.get_by_test_id("send-ride").click()
        time.sleep(1.5)
        proposal = demo_get(base, "rider-a", "/ride-proposals")
        check(len(proposal) == 1 and proposal[0]["status"] == "PROPOSED", f"the driver entered a ride: {proposal}")

        phone.be("Rider A")
        phone.tab("Trips")
        check("Katy Airport Cars booked a ride for you" in phone.text(), "the rider sees it: " + phone.text()[:400])
        phone.page.get_by_test_id("confirm-" + proposal[0]["id"]).click()
        time.sleep(1.5)
        check(any(r["status"] == "ASSIGNED" for r in demo_get(base, "rider-a", "/requests")), "confirmed on the phone and booked with the owner")
        check(not phone.errors, phone.errors)
        log("phone: My business on, customer added by code, owner-entered ride confirmed and booked")


def driver_verification(browser, log):
    """A new driver verifies in the app; a background record goes to the Membership team, who send a notice."""
    with server(pilot=False) as base:
        web = Screen(browser, base, "verify")
        web.as_demo("New driver (not verified)")
        check(web.page.locator("[data-verification='NOT_STARTED']").count() == 1, "a new driver sees verification first: " + web.text()[:400])
        web.page.locator("[data-scan='DRIVERS_LICENSE'] button:has-text('(test)')").click()
        time.sleep(1.2)
        check("Scanned" in web.toast(), web.toast())
        web.page.locator("[data-verification] .seg button:has-text('U.S. citizen')").click()
        time.sleep(1.2)
        check("doesn't show citizenship" in web.text(), "citizens are asked for a passport: " + web.text()[:500])
        web.page.locator("[data-scan='US_PASSPORT'] button:has-text('(test)')").click()
        time.sleep(1.5)
        v = demo_get(base, "driver-unverified", "/verification")
        check(v["status"] == "ACTIVE" and v["decided_by"] == "AUTOMATIC", f"clean checks approve automatically: {v['status']}")
        check(web.page.locator("h1:has-text('Ride invitations')").count() == 1, "the verified driver gets the normal Today screen")
        log("new driver: license + U.S. passport scanned in the app, approved automatically")

        # Rescan the license with a background record: the driver waits for the team.
        demo_post(base, "driver-unverified", "/verification/scan", {"request_id": "verify-bg-0001", "document": "DRIVERS_LICENSE",
                  "scenario": "BACKGROUND_RECORD", "expires_on": (datetime.now() + timedelta(days=900)).date().isoformat()})
        web.page.reload()
        web.page.wait_for_selector("[data-verification]")
        check(web.page.locator("[data-verification='NEEDS_REVIEW']").count() == 1 and "background check found a record" in web.text(), web.text()[:500])

        context = browser.new_context(viewport={"width": 1280, "height": 860})
        page = context.new_page()
        page.goto(base + "/admin")
        page.wait_for_selector("#staff-pick")
        page.select_option("#staff-pick", "staff-membership")
        time.sleep(1.2)
        page.click("nav button[data-section='drivers']")
        time.sleep(1.2)
        card = page.locator("[data-verify='driver-unverified']")
        check(card.count() == 1 and "Background check" in card.inner_text(), "the Membership team sees the case")
        card.locator("input").fill("Record found in the background check")
        card.get_by_role("button", name="Send notice").click()
        time.sleep(1.2)
        v = demo_get(base, "driver-unverified", "/verification")
        check(v["notice"] and v["status"] == "NEEDS_REVIEW", "notice sent, no rejection yet")
        card = page.locator("[data-verify='driver-unverified']")
        card.locator("input").fill("Trying to reject straight away")
        card.get_by_role("button", name="Don't approve").click()
        time.sleep(1.2)
        check("5 business days" in page.inner_text("#toast"), "rejection waits 5 business days: " + page.inner_text("#toast"))
        context.close()

        web.page.reload()
        web.page.wait_for_selector("[data-notice]")
        web.page.fill("#dispute", "That record belongs to someone else.")
        web.tap("Send response")
        check("Sent" in web.toast(), web.toast())
        check(not web.errors, web.errors)
        log("background record: Membership sent a notice; the driver responded; rejection is blocked for 5 business days")


def mobile_driver_verification(browser, log):
    """Phone app: a new driver scans a license and a green card and is approved automatically."""
    with server(pilot=False) as base, mobile_app(base) as url:
        phone = Phone(browser, url, "phone-verify")
        phone.be("New driver (not verified)")
        phone.tab("Today")
        check("Get verified to drive" in phone.text(), "the phone shows verification first: " + phone.text()[:300])
        phone.page.get_by_test_id("scan-DRIVERS_LICENSE").click()
        time.sleep(1.5)
        phone.page.get_by_role("radio", name="Permanent resident").click()
        time.sleep(1.5)
        check("isn't checked again" in phone.text(), "green card guidance: " + phone.text()[:500])
        phone.page.get_by_test_id("scan-GREEN_CARD").click()
        time.sleep(1.5)
        v = demo_get(base, "driver-unverified", "/verification")
        check(v["status"] == "ACTIVE" and v["work_status"] == "PERMANENT_RESIDENT", f"approved on the phone: {v['status']}")
        check(not phone.errors, phone.errors)
        log("phone: license + green card scanned, approved automatically")


def flight_tracking(browser, log):
    """Airport pickups follow the flight: lookup at booking, a late flight moves the pickup and the driver is told."""
    with server(pilot=False) as base:
        web = Screen(browser, base, "flights")
        web.as_demo("Rider A")
        web.tap("From airport")
        time.sleep(0.4)
        check(web.page.locator("[data-flight-box]").count() == 1, "an airport pickup asks for the flight")
        web.tap("Request offers")
        check("Add your flight first" in web.toast(), "the flight is required: " + web.toast())
        web.page.fill("#flight-number", "206")
        web.tap("Look up flight")
        time.sleep(1.2)
        found = web.page.locator("[data-flight-found]")
        check(found.count() == 1 and "RG 206" in found.inner_text() and "Delayed" in found.inner_text(), "lookup shows the delay: " + web.text()[:600])
        web.tap("Request offers")
        check("Ride requested" in web.toast(), web.toast())
        ride = demo_get(base, "rider-a", "/requests")[0]
        check(ride["flight"]["number"] == "206" and ride["flight"]["tracked"], "the ride keeps the flight")
        log("rider: RG 206 looked up (an hour late), pickup set after the real arrival")

        # Booked at the scheduled time by another rider: the tracker moves it and the driver sees why.
        found = demo_post(base, "rider-b", "/flights/lookup", {"airline": "RG", "number": "106", "date": ride["flight"]["date"], "airport": "IAH", "international": False})
        scheduled_ready = (datetime.fromisoformat(found["scheduled_arrival"]) + timedelta(minutes=20)).isoformat()
        made = demo_post(base, "rider-b", "/itineraries", {"request_id": "flight-move-01", "origin_id": "v1-iah-0", "destination_id": "v1-katy-0",
                         "pickup_at": scheduled_ready, "return_at": None, "vehicle": "SEDAN", "seats": 1, "bags": 1,
                         "flight": {"airline": "RG", "number": "106", "date": found["date"]}})
        rid = made["ride_ids"][0]
        moved = next(r for r in demo_get(base, "rider-b", "/requests") if r["id"] == rid)
        check(moved["flight"]["moved_from"] == scheduled_ready and moved["pickup_at"] > scheduled_ready, f"pickup moved for the late flight: {moved['pickup_at']}")
        web.as_demo("Rider B")
        web.tab("Trips")
        check(web.page.locator("[data-flight-moved]").count() == 1, "the rider is told the pickup moved: " + web.text()[:600])
        check(web.page.locator("[data-arrival-guide]").count() == 1 and "Sample guide" in web.page.text_content("[data-arrival-guide]"),
              "the rider gets the sample gate-to-car guide")
        web.as_demo("Driver A")
        check("RG 106" in web.text() and web.page.locator("[data-flight='DELAYED']").count() >= 1, "the driver's invitation shows the flight: " + web.text()[:600])
        check(not web.errors, web.errors)
        log("late flight: RG 106 pickup moved an hour; rider told; driver sees the flight on the invitation")


def mobile_flight_tracking(browser, log):
    """Phone app: an airport pickup needs the flight; the lookup sets the pickup after the real arrival."""
    with server(pilot=False) as base, mobile_app(base) as url:
        phone = Phone(browser, url, "phone-flight")
        phone.be("Rider A")
        phone.tab("Book")
        phone.page.get_by_role("radio", name="From the airport").click()
        time.sleep(0.6)
        check("Add your flight first" in phone.text(), "the phone asks for the flight: " + phone.text()[:400])
        phone.page.get_by_test_id("flight-number").fill("306")
        phone.page.get_by_test_id("flight-lookup").click()
        time.sleep(1.5)
        check("RG 306" in phone.text() and "Delayed" in phone.text(), "lookup on the phone: " + phone.text()[:500])
        phone.page.get_by_test_id("request-offers").click()
        time.sleep(1.5)
        ride = demo_get(base, "rider-a", "/requests")[0]
        check(ride["flight"]["number"] == "306" and ride["pickup_at"] >= ride["flight"]["ready_at"][:19], f"booked with the flight: {ride['pickup_at']}")
        phone.tab("Trips")
        check("RG 306" in phone.text(), "Trips shows the flight: " + phone.text()[:400])
        phone.page.get_by_role("button", name=re.compile("Your way to the car")).click()
        time.sleep(0.4)
        check("Sample guide" in phone.page.get_by_test_id("arrival-guide").inner_text(), "the phone shows the sample gate-to-car guide")
        check(not phone.errors, phone.errors)
        log("phone: RG 306 looked up (late), booked with the pickup after the real arrival")


def comfort(browser, log):
    """Comfort preferences (quiet, cabin temperature) reach drivers in both apps, at the same suggested fare."""
    with server(pilot=False) as base, mobile_app(base) as url:
        app = Screen(browser, base, "comfort")
        app.set_time("#pickup", 30)
        app.page.click("[data-comfort-box] summary")
        app.page.click('[data-comfort-flag="quiet"]')
        app.page.click('[data-cabin="COOL"]')
        app.tap("Request offers")
        check("Ride requested" in app.toast(), "booking toast")
        ride = demo_get(base, "rider-a", "/requests")[0]
        check(ride.get("comfort") == {"quiet": True, "cabin": "COOL"}, f"ride keeps only what was asked: {ride.get('comfort')}")
        app.as_demo("Driver A")
        text = app.text()
        check("Quiet ride" in text and "Cabin cool" in text, "web driver sees the comfort chips")
        phone = Phone(browser, url, "phone")
        phone.page.get_by_role("radio", name="City ride").click()
        phone.choose("From area", "Katy")
        phone.choose("To area", "Downtown")
        phone.tap("Comfort: quiet")
        phone.page.get_by_role("checkbox", name="Comfort: Bringing a pet").click()
        phone.page.get_by_role("radio", name="Warm").click()
        phone.tap("Find a driver now")
        check("Ride requested" in phone.toast(), "phone booking toast: " + phone.toast())
        rides = demo_get(base, "rider-a", "/requests")
        check(any(r.get("comfort") == {"pet": True, "cabin": "WARM"} for r in rides), "phone ride keeps pet + warm")
        phone.be("Driver A")
        phone.tab("Today")
        text = phone.text()
        check("Bringing a pet" in text and "Cabin warm" in text, "phone driver sees the comfort chips")
        check(not app.errors and not phone.errors, app.errors + phone.errors)
        log("comfort preferences reach drivers from both apps")


def trip_segments(browser, log):
    """Trips split into Active (pickup within 12 hours), Upcoming and Past, in both apps."""
    with server(pilot=False) as base, mobile_app(base) as url:
        for key, minutes in (("segments-soon-01", 40), ("segments-later-01", 26 * 60)):
            pickup = datetime.now(timezone.utc) + timedelta(minutes=minutes)
            demo_post(base, "rider-a", "/itineraries", {"request_id": key, "origin_id": "v1-katy-0", "destination_id": "v1-iah-0",
                      "pickup_at": pickup.isoformat(), "return_at": None, "vehicle": "SEDAN", "seats": 1, "bags": 1})
        app = Screen(browser, base, "web")
        app.tab("Trips")
        check("Active · 1" in app.text() and "Upcoming · 1" in app.text(), "web segment counts: " + app.text()[:300])
        check(app.text().count("Choose your driver") == 1, "web Active shows only the soon ride")
        app.page.click('[data-seg="UPCOMING"]')
        time.sleep(1.2)
        check(app.text().count("Choose your driver") == 1, "web Upcoming shows the later ride")
        phone = Phone(browser, url, "phone")
        phone.tab("Trips")
        check(phone.text().count("Choose your driver") == 1, "phone Active shows only the soon ride")
        phone.page.get_by_role("radio", name=re.compile("^Upcoming")).click()
        time.sleep(1.2)
        check(phone.text().count("Choose your driver") == 1, "phone Upcoming shows the later ride")
        check(not app.errors and not phone.errors, app.errors + phone.errors)
        log("trips split into Active and Upcoming in both apps")


def saved_places(browser, log):
    """Home and Work saved on the account (#92): web saves Home, the phone sees it, one tap fills the drop-off."""
    with server(pilot=False) as base, mobile_app(base) as url:
        photon = lambda r: r.fulfill(status=200, content_type="application/json", body=json.dumps(PHOTON_SAMPLE))
        web = Screen(browser, base, "saved-places", where_to=True)
        web.page.route("https://photon.komoot.io/api/**", photon)
        web.page.click('[data-save-place="home"]')
        time.sleep(0.4)
        web.page.fill("#where-dropoff", "Katy Mi")
        time.sleep(1.2)
        web.page.click('[data-suggest^="Katy Mills"]')
        time.sleep(0.8)
        check("Home saved" in web.toast(), "web save toast: " + web.toast())
        web.page.reload()
        web.page.wait_for_selector("h1")
        time.sleep(0.8)
        row = web.page.locator('[data-saved-place="home"]')
        check(row.count() == 1 and "Katy Mills" in row.inner_text(), "web Home survives a reload")
        row.click()
        time.sleep(0.6)
        check(web.page.input_value("#where-dropoff").startswith("Katy Mills"), "one tap on Home fills the drop-off")
        phone = Phone(browser, url, "phone-saved", where_to=True)
        phone.page.route("https://photon.komoot.io/api/**", photon)
        time.sleep(0.8)
        check(phone.page.get_by_test_id("saved-home").count() == 1, "phone sees the Home saved on the web (same account)")
        phone.page.get_by_test_id("save-work").click()
        time.sleep(0.5)
        phone.page.get_by_test_id("where-Work address").fill("bush")
        time.sleep(0.8)
        phone.page.get_by_test_id("suggestion").first.click()
        time.sleep(0.8)
        check("Work saved" in phone.toast(), "phone save toast: " + phone.toast())
        check(phone.page.get_by_test_id("saved-work").count() == 1, "phone shows Work")
        phone.page.get_by_test_id("saved-work").click()
        time.sleep(0.6)
        check(phone.page.get_by_test_id("where-pickup").count() == 1, "one tap on Work opens search for the pickup")
        check(not web.errors and not phone.errors, web.errors + phone.errors)
        web.page.reload()
        web.page.wait_for_selector("h1")
        time.sleep(1.0)
        check(web.page.locator('[data-saved-place="work"]').count() == 1, "web sees the Work saved on the phone")
        log("Home and Work saved on the account and shared between web and phone")



def underway_map_budget(browser, log):
    """Real signed-in web page, synthetic view/point stub: no map render underway, safety and publish budget remain."""
    with server(pilot=True) as base:
        app = Screen(browser, base, "underway-map")
        result = app.page.evaluate("""async () => {
          const original = { sketch, api, session: state.session, now: Date.now };
          let maps = 0, writes = 0, t = Date.now();
          const r = {id:"fixture-underway",status:"IN_PROGRESS",direction:"TO_AIRPORT",
                     zone:"Katy",airport:"IAH",version:5,duration_min:30,started_at:new Date(t).toISOString()};
          const peer = {lat:29.78,lon:-95.82,accuracy_m:10,source:"SIMULATOR"};
          const point = {peer_location:peer,fresh_for_ms:28000,sharing_remaining_ms:0,peer_age_seconds:1};
          const result = {};
          let panel;
          try {
            state.session = {account:{id:"fixture-user",role:"passenger"}};
            sketch = (...args) => { maps++; return original.sketch(...args); };
            api = async (path, body) => { if (body) {writes++;return {};}; return point; };
            Date.now = () => t;
            panel = tripTracking(r); document.body.append(panel);
            await panel.refreshPoint();
            result.paused = panel.querySelector("[data-map-paused]") !== null && maps === 0;
            result.fresh = panel.textContent.includes("Sample point") && !panel.querySelector("[data-eta]");
            t += 5*60000;
            await panel.refreshPoint();
            result.safety = panel.querySelector("[data-ridecheck]")?.textContent.includes("Get help");
            panel.clearPoint();
            result.hidden = panel.textContent.includes("Location hidden") && !panel.textContent.includes("Sample point") && maps === 0;
            panel.remove();
            panel = tripTracking({...r,safety_review_required:true}); document.body.append(panel);
            result.blocked = maps === 0 && panel.matches("[data-map-paused]"); panel.remove();
            panel = tripTracking({...r,status:"ASSIGNED",driver_stage:"EN_ROUTE"}); document.body.append(panel);
            await panel.refreshPoint();
            result.pickup = maps > 0 && panel.querySelector("[data-eta]") !== null; panel.remove();
            state.session = {account:{id:"fixture-driver",role:"driver"}};
            const share = {ride:r,session:state.session,mode:"SIMULATOR",since:t};
            liveShares.set(r.id,share);
            await pushShares(); await pushShares();
            result.first = writes === 1;
            share.lastAttemptAt = performance.now() - UNDERWAY_SHARE_MS;
            await pushShares();
            result.next = writes === 2;
            share.ride = {...r,safety_review_required:true};
            await pushShares();
            result.revoked = !liveShares.has(r.id) && writes === 2;
            result.prestart = shareDue({ride:{status:"ASSIGNED"},lastAttemptAt:1},2);
            const link = mapsLinks(r)?.querySelector("a");
            result.navigation = !!link && new URL(link.href).searchParams.get("destination").includes("IAH");
            return result;
          } finally {
            panel?.remove(); liveShares.delete(r.id); rideStill.delete(r.id);
            sketch=original.sketch;api=original.api;state.session=original.session;Date.now=original.now;
          }
        }""")
        check(all(result.values()) and len(result)==11, f"underway map/freshness/publish/navigation budget: {result}")
        check(not app.errors, app.errors)
        log("Map rendering stops underway and on blocked fallback; fresh text, RideCheck, navigation choice and throttled location writes remain")



def mobile_underway_map_budget(browser, log):
    """Mobile web build: signed-in assigned fixture, synthetic underway view and actual location cadence."""
    with server(pilot=True) as base, mobile_app(base) as url:
        reviewer = api(base, "/auth/login", {"username": REVIEWER[0], "password": REVIEWER[1]})["token"]
        phone = Phone(browser, url, "underway-phone")
        web = Screen(browser, base, "underway-rider")
        phone_sign_up(phone, "budget-phone-driver", driver=True)
        phone.tab("Today"); phone.tap("Submit test documents")
        online_driver(base, phone_token(phone), reviewer, "budget-phone")
        web.sign_up("budget-web-rider")
        rider_token = web.page.evaluate("JSON.parse(sessionStorage.getItem('rg.session')).token")
        rid = assigned_ride(base, rider_token, phone_token(phone), "budget-phone", "v1-katy-0", "v1-iah-0")
        # UI-only phase fixture: the actual backend PIN/payment transition is
        # covered by test_underway_map_budget_preserves_safety_and_payment.
        # Do not fake a successful start command or bypass time checks.
        status = {"value":"ASSIGNED"}
        def assignment_view(route):
            response = route.fetch()
            rows = response.json()
            for row in rows:
                if row["id"] == rid and status["value"] == "IN_PROGRESS":
                    row.update(status="IN_PROGRESS", started_at=datetime.now(timezone.utc).isoformat())
            route.fulfill(response=response, json=rows)
        phone.page.route("**/assignments", assignment_view)
        phone.page.bring_to_front()
        phone.tab("Rides")
        phone.page.get_by_test_id("route-source").first.wait_for()
        check(phone.page.get_by_test_id("map-paused").count()==0,"assigned map preserved")
        status["value"]="IN_PROGRESS"
        phone.page.get_by_test_id("map-paused").wait_for(timeout=12000)
        check(phone.page.get_by_test_id("route-source").count()==0,"underway map is not mounted")
        check(phone.page.get_by_test_id("navigate-"+rid).count()==1,"existing navigation control preserved")
        writes=[]
        phone.page.on("request", lambda req: writes.append(time.monotonic()) if
                      req.method=="POST" and req.url.endswith(f"/requests/{rid}/location") else None)
        phone.tap("Share live location (test route)")
        deadline=time.monotonic()+5
        while not writes and time.monotonic()<deadline:
            phone.page.wait_for_timeout(200)
        check(len(writes)==1,f"one consented initial publish: {writes}")
        phone.page.wait_for_timeout(6000)
        check(len(writes)==1,"no 3-second underway publishing")
        deadline=time.monotonic()+12
        while len(writes)<2 and time.monotonic()<deadline:
            phone.page.wait_for_timeout(250)
        check(len(writes)==2 and writes[1]-writes[0]>=11.5,
              f"underway cadence is bounded at 12s: writes={writes}, hidden={phone.page.evaluate('document.hidden')}, screen={phone.text()[:400]}")
        phone.tap("Stop sharing live location")
        count=len(writes)
        phone.page.wait_for_timeout(3500)
        check(len(writes)==count,"withdrawal stops publishing")
        check(not phone.errors,phone.errors)
        log("Mobile build preserves pre-pickup map, pauses it underway, keeps navigation and publishes consented location at bounded cadence")


def ridecheck(browser, log):
    """RideCheck (web logic in the real page): a car that stays put mid-trip prompts the rider; moving, "I'm OK" or the drop-off clear it."""
    with server(pilot=False) as base:
        app = Screen(browser, base, "ridecheck")
        result = app.page.evaluate("""() => {
          const real = Date.now; let t = real(); Date.now = () => t;
          try {
            const r = { id: "ride-check-01", status: "IN_PROGRESS" }, here = { lat: 29.70, lon: -95.40 }, moved = { lat: 29.72, lon: -95.40 };
            const out = {};
            out.first = rideCheck(r, here, false) === null;
            t += 3 * 60000; out.early = rideCheck(r, here, false) === null;
            t += 2 * 60000; const ask = rideCheck(r, here, false);
            out.asks = ask ? ask.textContent : null;
            out.moving = rideCheck(r, moved, false) === null;
            t += 5 * 60000; const again = rideCheck(r, moved, false);
            document.body.append(again);
            [...again.querySelectorAll("button")].find(b => b.textContent === "I'm OK").click();
            out.dismissed = !document.querySelector("[data-ridecheck]") && rideCheck(r, moved, false) === null;
            t += 5 * 60000; out.nearEnd = rideCheck({ ...r, id: "ride-check-02" }, here, true) === null;
            out.assigned = rideCheck({ id: "ride-check-03", status: "ASSIGNED" }, here, false) === null;
            return out;
          } finally { Date.now = real; }
        }""")
        check(result["first"] and result["early"], f"no prompt before 4 minutes: {result}")
        check(result["asks"] and "hasn't moved for 5 min" in result["asks"] and "Get help" in result["asks"], f"prompt after 4 minutes: {result}")
        check(result["moving"] and result["dismissed"] and result["nearEnd"] and result["assigned"], f"moving, I'm OK, drop-off and not-started clear it: {result}")
        check(not app.errors, app.errors)
        log("RideCheck asks after 4 minutes standing still mid-trip; moving, I'm OK and the drop-off clear it")


def tips(browser, log):
    """Rider tips during the ride, changes it, sees it on the receipt; the driver sees it's all theirs."""
    with server(pilot=False) as base:
        web = Screen(browser, base, "tips")
        demo_post(base, "driver-b", "/payment-settings", {"request_id": "tip-b-set", "collect": "IN_APP", "direct_methods": [],
                  "expected_version": demo_get(base, "driver-b", "/payment-settings")["version"]})
        pickup = datetime.now(timezone.utc) + timedelta(seconds=70)
        demo_post(base, "rider-a", "/itineraries", {"request_id": "tip-0001", "origin_id": "v1-katy-0", "destination_id": "v1-iah-0",
                  "pickup_at": pickup.isoformat(), "return_at": None, "vehicle": "SEDAN", "seats": 1, "bags": 1, "pay_with": "IN_APP"})
        invite = next(i for i in demo_get(base, "driver-b", "/invitations") if i["direction"] == "TO_AIRPORT")
        demo_post(base, "driver-b", f"/invitations/{invite['invitation_id']}/bid", {"request_id": "tip-0002", "driver_fare_cents": 5500})
        ride = next(r for r in demo_get(base, "rider-a", "/requests") if r["status"] == "REQUESTED")
        rid = ride["id"]
        demo_post(base, "rider-a", f"/requests/{rid}/accept", {"offer_id": demo_get(base, "rider-a", f"/requests/{rid}/offers")[0]["offer_id"]})
        web.as_demo("Rider A")
        web.tab("Trips")
        check(web.page.locator('[data-tip="NONE"]').count() == 1, "the rider can tip once a driver is booked: " + web.text()[:600])
        first = web.page.locator("[data-tip-amount]").first
        first_cents = int(first.get_attribute("data-tip-amount"))
        first.click()
        time.sleep(1.2)
        check("Your driver gets all of it" in web.toast(), web.toast())
        web.page.fill('[data-tip] input[type=number]', "15")
        web.page.click("[data-tip-other]")
        time.sleep(1.2)
        tip = next(r for r in demo_get(base, "rider-a", "/requests") if r["id"] == rid)["tip"]
        check(tip["amount_cents"] == 1500 and tip["card_cost_cents"] == 75 and first_cents != 1500,
              f"the rider changed the tip to $15 (+5% card cost): {tip}")
        check("You tipped $15" in web.text(), "the card says what was tipped: " + web.text()[:600])
        if os.environ.get("E2E_SHOTS"): web.page.screenshot(path=os.path.join(os.environ["E2E_SHOTS"], "rider-tip.png"), full_page=True)
        drive_to_dropoff(base, "driver-b", rid, "tip-ride", pickup)
        web.as_demo("Driver B")
        web.tab("Rides")
        check(web.page.locator('[data-driver-tip="PLANNED"]').count() == 1 and "Tip from the rider: $15" in web.text(),
              "the driver sees the tip: " + web.text()[:600])
        web.tap("Request payment")
        web.tap("Complete trip")
        web.as_demo("Rider A")
        web.tab("Trips")
        web.tap("Pay $")
        check("Paid" in web.toast(), web.toast())
        done = next(r for r in demo_get(base, "rider-a", "/requests") if r["id"] == rid)
        check(done["tip"]["status"] == "PAID", f"the tip is paid with the fare: {done['tip']}")
        web.tap("Receipt")
        receipt = web.page.locator("[data-receipt]").inner_text()
        check(web.page.locator("[data-receipt-tip]").count() == 3 and "Tip, all to your driver" in receipt and "$76.75" in receipt,
              "the receipt shows the tip: " + receipt)
        if os.environ.get("E2E_SHOTS"): web.page.screenshot(path=os.path.join(os.environ["E2E_SHOTS"], "receipt-tip.png"), full_page=True)
        col = demo_get(base, "driver-b", "/collections")
        check(col["tips_in_app_cents"] == 1500, f"the driver's earnings count the tip: {col}")
        check(not web.errors, web.errors)
        log("rider tipped, changed it to $15 during the ride, paid it with the fare; receipt and driver earnings show it")


def mobile_tips(browser, log):
    """Phone app: the rider tips during the ride, then another amount; the driver sees it's all theirs."""
    with server(pilot=False) as base, mobile_app(base) as url:
        pickup = datetime.now(timezone.utc) + timedelta(hours=2)
        demo_post(base, "rider-a", "/itineraries", {"request_id": "mtip-0001", "origin_id": "v1-katy-0", "destination_id": "v1-iah-0",
                  "pickup_at": pickup.isoformat(), "return_at": None, "vehicle": "SEDAN", "seats": 1, "bags": 1})
        invite = next(i for i in demo_get(base, "driver-a", "/invitations") if i["direction"] == "TO_AIRPORT")
        demo_post(base, "driver-a", f"/invitations/{invite['invitation_id']}/bid", {"request_id": "mtip-0002", "driver_fare_cents": 5500})
        rid = next(r for r in demo_get(base, "rider-a", "/requests") if r["status"] == "REQUESTED")["id"]
        demo_post(base, "rider-a", f"/requests/{rid}/accept", {"offer_id": demo_get(base, "rider-a", f"/requests/{rid}/offers")[0]["offer_id"]})
        phone = Phone(browser, url, "phone-tips")
        phone.be("Rider A")
        phone.tab("Trips")
        check("Tip your driver" in phone.text(), "the phone rider can tip: " + phone.text()[:600])
        preset = phone.page.locator(f'[data-testid^="tip-"][data-testid$="00"]').first
        preset.click()
        time.sleep(1.2)
        first = next(r for r in demo_get(base, "rider-a", "/requests") if r["id"] == rid)["tip"]
        check(first and first["amount_cents"] >= 100, f"a preset tip was added: {first}")
        phone.page.get_by_test_id("tip-other").fill("7")
        phone.page.get_by_test_id("tip-other-send").click()
        time.sleep(1.2)
        tip = next(r for r in demo_get(base, "rider-a", "/requests") if r["id"] == rid)["tip"]
        check(tip["amount_cents"] == 700, f"the rider changed the tip to $7: {tip}")
        check("You tipped $7" in phone.text(), "the phone says what was tipped: " + phone.text()[:600])
        phone.be("Driver A")
        phone.tab("Rides")
        check("Tip from the rider: $7" in phone.text(), "the phone driver sees the tip: " + phone.text()[:600])
        check(not phone.errors, phone.errors)
        log("phone: rider tipped, changed it to $7; the driver saw it")


def street_map(browser, log):
    """#86: the street map on this device (MapLibre, same origin, synthetic streets). The rider drags the pickup pin,
    moves it with the keyboard and the buttons; each move re-quotes. No request leaves this server."""
    with server(pilot=False) as base:
        web = Screen(browser, base, "street-map", where_to=True)
        outside = []
        web.page.on("request", lambda r: outside.append(r.url) if not r.url.startswith(base) and not r.url.startswith(("data:", "blob:")) else None)
        web.page.route("**/geo/api/?*", lambda r: r.fulfill(status=200, content_type="application/json", body=json.dumps(PHOTON_SAMPLE)))
        web.page.route("**/geo/reverse?*", lambda r: r.fulfill(status=200, content_type="application/json", body=json.dumps(PHOTON_REVERSE)))
        console = []
        web.page.on("console", lambda m: console.append(m.text) if m.type == "error" else None)
        web.page.evaluate("localStorage.setItem('rg.map', 'local')")
        web.page.reload()
        web.page.wait_for_selector("h1")
        web.page.click("[data-where-open]")
        time.sleep(0.4)
        web.page.fill("#where-pickup", "Katy Mi")
        time.sleep(1.2)
        web.page.click('[data-suggest^="Katy Mills"]')
        time.sleep(0.6)
        web.page.fill("#where-dropoff", "bush")
        time.sleep(0.6)
        web.page.click('[data-suggest^="Bush Intercontinental"]')
        try:
            web.page.wait_for_selector("[data-street-map][data-ml-ready]", timeout=15000)
        except Exception:
            raise JourneyFailed("the street map draws: " + str(web.page.locator("[data-street-map]").count()) + " " + str(console[:3]) + " " + web.text()[:200])
        web.page.wait_for_selector("[data-book-now-price]", timeout=8000)
        first = web.page.locator("[data-book-now-price]").first.get_attribute("data-book-now-price")
        check(web.page.locator("svg.sketch").count() == 0 and web.page.locator(".maplibregl-canvas").count() == 1, "MapLibre draws the map, not the plain drawing")
        note = web.page.locator("[data-route-note]").first.get_attribute("data-route-note")
        check(note in ("ROAD", "ESTIMATE"), "the route says whether it follows roads: " + str(note))
        check("Synthetic test streets" in web.text(), "the attribution says the streets are synthetic")
        if os.environ.get("RIDEGURU_E2E_SHOTS"):
            web.page.screenshot(path=str(Path(os.environ["RIDEGURU_E2E_SHOTS"]) / "street-map.png"))

        # Drag the pin about 60 px north-east: a new point, a pin label, a new quote.
        pin = web.page.locator("[data-pickup-pin]")
        box = pin.bounding_box()
        web.page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        web.page.mouse.down()
        web.page.mouse.move(box["x"] + 60, box["y"] - 40, steps=8)
        web.page.mouse.up()
        web.page.wait_for_selector("[data-pin-moved]", timeout=5000)
        check("Pin near" in web.page.locator("[data-pin-moved]").inner_text(), "the moved pickup is labelled as a pin")
        web.page.wait_for_selector("[data-book-now-price]", timeout=8000)
        log(f"drag: price {first} -> {web.page.locator('[data-book-now-price]').first.get_attribute('data-book-now-price')}")

        # Keyboard: focus the pin, arrow keys move it; then the buttons do the same.
        before = web.page.locator("[data-pin-moved]").inner_text()
        web.page.locator("[data-pickup-pin]").focus()
        for _ in range(3):
            web.page.keyboard.press("ArrowDown")
        time.sleep(1.4)
        web.page.wait_for_selector("[data-book-now-price]", timeout=8000)
        web.page.click('[data-pin-move="west"]')
        web.page.wait_for_selector("[data-book-now-price]", timeout=8000)
        web.page.click("[data-pin-undo]")
        time.sleep(0.8)
        check(web.page.locator("[data-pin-moved]").count() == 0 and "Katy Mills" in web.text(), "Put the pin back restores the searched pickup: " + before)

        # A pin outside the service area: the server refuses the quote, nothing can be booked, the pin goes back.
        web.page.evaluate("movePickup(state.where, { lat: 31.2, lon: -97.4 })")
        web.page.wait_for_selector("[data-quote-error]", timeout=8000)
        check("outside the Houston service area" in web.text() and web.page.locator("[data-where-book]").count() == 0,
              "outside the area: refused, no Book button")
        web.page.click("[data-pin-undo]")
        web.page.wait_for_selector("[data-book-now-price]", timeout=8000)
        web.page.click('[data-pin-move="north"]')
        web.page.wait_for_selector("[data-pin-moved]", timeout=5000)
        web.page.wait_for_selector("[data-book-now-price]", timeout=8000)
        web.page.click('[data-where-book]')
        time.sleep(1.5)
        check("Booked at a fixed price" in web.toast(), "booking with the moved pin: " + web.toast())
        ride = demo_get(base, "rider-a", "/requests")[0]
        check(ride["pickup_point"]["label"].startswith("Pin near"), "the ride keeps the pin's point and label: " + str(ride["pickup_point"]))
        check(not outside, "no request left this server: " + str(outside[:5]))
        check(not web.errors, web.errors)
        log("MapLibre drew synthetic streets; pin moved by drag, keys and buttons with a re-quote each time; booked; no outside requests")

    def open_trip(screen):
        screen.page.route("**/geo/api/?*", lambda r: r.fulfill(status=200, content_type="application/json", body=json.dumps(PHOTON_SAMPLE)))
        screen.page.evaluate("localStorage.setItem('rg.map', 'local')")
        screen.page.reload()
        screen.page.wait_for_selector("h1")
        screen.page.click("[data-where-open]")
        time.sleep(0.4)
        screen.page.fill("#where-pickup", "Katy Mi")
        time.sleep(1.2)
        screen.page.click('[data-suggest^="Katy Mills"]')
        time.sleep(0.6)
        screen.page.fill("#where-dropoff", "bush")
        time.sleep(0.6)
        screen.page.click('[data-suggest^="Bush Intercontinental"]')
        screen.page.wait_for_selector("[data-book-now-price]", timeout=8000)

    # With a road route planner: the route is the road line, and says so.
    with server(pilot=False, roads=True) as base:
        web = Screen(browser, base, "street-map-roads", where_to=True)
        open_trip(web)
        web.page.wait_for_selector("[data-street-map][data-ml-ready]", timeout=15000)
        check(web.page.locator("[data-route-note]").first.get_attribute("data-route-note") == "ROAD", "a road route is labelled Road route")
        check(not web.errors, web.errors)
        if os.environ.get("RIDEGURU_E2E_SHOTS"):
            web.page.screenshot(path=str(Path(os.environ["RIDEGURU_E2E_SHOTS"]) / "street-map-road.png"))
        log("with a route planner, the map draws the road line, labelled Road route")

    # No WebGL, or the map files can't load: the plain drawing, and booking still works.
    with server(pilot=False) as base:
        web = Screen(browser, base, "street-map-no-webgl", where_to=True)
        web.page.add_init_script("""HTMLCanvasElement.prototype.getContext = (orig => function (kind, ...rest) {
            return /webgl/.test(kind) ? null : orig.call(this, kind, ...rest); })(HTMLCanvasElement.prototype.getContext);""")
        open_trip(web)
        check(web.page.locator("svg.sketch").count() == 1 and web.page.locator("[data-street-map]").count() == 0, "without WebGL: the plain drawing")
        check(web.page.locator("[data-pin-move]").count() == 4, "without WebGL the pin can still be moved with the buttons")
        web.page.click('[data-pin-move="east"]')
        web.page.wait_for_selector("[data-pin-moved]", timeout=5000)
        web.page.wait_for_selector("[data-book-now-price]", timeout=8000)
        check(not web.errors, web.errors)
        blocked = Screen(browser, base, "street-map-blocked", where_to=True)
        blocked.page.route("**/vendor/maplibre-gl/**", lambda r: r.abort())
        open_trip(blocked)
        time.sleep(1.0)
        check(blocked.page.locator("svg.sketch").count() == 1, "the map files blocked: the plain drawing")
        check(not blocked.errors, blocked.errors)
        log("no WebGL / blocked map files: plain drawing, pin buttons and booking still work")

    # Phone app (Expo): the same pin buttons; each move re-quotes; the booking keeps the pin.
    with server(pilot=False) as base, mobile_app(base) as url:
        phone = Phone(browser, url, "phone-pin", where_to=True)
        phone.page.route("**/geo/api/?*", lambda r: r.fulfill(status=200, content_type="application/json", body=json.dumps(PHOTON_SAMPLE)))
        phone.page.route("**/geo/reverse?*", lambda r: r.fulfill(status=200, content_type="application/json", body=json.dumps(PHOTON_REVERSE)))
        phone.be("Rider A")
        phone.tab("Book")
        # Verify the actual shipped mobile web app, not just the legacy /app.
        outside = []
        phone.page.on("request", lambda req: outside.append(req.url)
                      if req.url.startswith(("http://", "https://")) and not req.url.startswith(url + "/") else None)
        phone.page.get_by_test_id("show-local-map").click()
        phone.page.wait_for_selector('[data-testid="local-street-map"][data-map-ready="1"]', timeout=15000)
        check(phone.page.locator(".maplibregl-canvas").count() == 1, "phone: home street map drawn")
        check("Synthetic test streets" in phone.text(), "phone: synthetic map attribution")
        phone.page.get_by_test_id("where-open").click()
        time.sleep(0.5)
        phone.page.get_by_test_id("where-pickup").fill("Katy Mi")
        time.sleep(1.0)
        phone.page.get_by_text("Katy Mills", exact=True).first.click()
        time.sleep(0.6)
        phone.page.get_by_test_id("where-dropoff").fill("bush")
        time.sleep(0.8)
        phone.page.get_by_text("Bush Intercontinental", exact=False).first.click()
        phone.page.get_by_test_id("where-book").wait_for(timeout=8000)
        phone.page.wait_for_selector('[data-testid="local-street-map"][data-map-ready="1"]', timeout=15000)
        check(phone.page.locator('[data-rideguru-marker="pickup"]').count() == 1, "phone: map pickup marker")
        check(phone.page.locator('[data-rideguru-marker="destination"]').count() == 1, "phone: map destination marker")
        check(phone.page.get_by_test_id("route-source").inner_text() == "Estimated path, not roads", "phone: route source is honest")
        check(not outside, "phone: local map made external requests: " + str(outside[:5]))
        first = phone.page.get_by_test_id("book-now-price").first.inner_text()
        phone.page.get_by_test_id("pin-north").click()
        for _ in range(20):
            if "Pickup set by pin" in phone.text() and phone.page.get_by_test_id("where-book").count():
                break
            time.sleep(0.3)
        check("Pickup set by pin: Pin near" in phone.text(), "phone: the moved pickup is labelled as a pin: " + phone.text()[:300])
        phone.page.get_by_test_id("where-book").wait_for(timeout=8000)
        phone.page.get_by_test_id("where-book").click()
        time.sleep(1.5)
        ride = demo_get(base, "rider-a", "/requests")[0]
        check(ride["pickup_point"]["label"].startswith("Pin near"), "phone: the ride keeps the pin: " + str(ride["pickup_point"]))
        check(not phone.errors, phone.errors)
        log(f"phone: pin moved north, re-quoted (was {first}), booked with the pin")


def guest_booking(browser, log):
    """#133: Rider A arranges a ride for Rider B. Nothing is booked until B accepts on the web; A sees it on the phone."""
    with server(pilot=False) as base, mobile_app(base) as url:
        at = (datetime.now(timezone.utc) + timedelta(hours=3)).replace(second=0, microsecond=0).isoformat()
        sent = demo_post(base, "rider-a", "/guest-bookings", {"request_id": "e2e-guest-1", "traveler": "rider-b", "itinerary": {
            "origin": {"lat": 29.7858, "lon": -95.8244, "label": "Test point, Katy"},
            "destination": {"lat": 29.7600, "lon": -95.6200, "label": "Test point, West Houston"},
            "pickup_at": at, "return_at": None, "vehicle": "SEDAN", "seats": 1, "bags": 0}})
        check(sent["status"] == "PENDING", "proposal pending: " + str(sent["status"]))
        check(demo_get(base, "rider-b", "/requests") == [], "nothing booked before consent")
        web = Screen(browser, base, "guest-web")
        web.as_demo("Rider B")
        web.tab("Trips")
        card = web.page.locator(f'[data-guest-received="{sent["id"]}"]')
        card.wait_for(timeout=5000)
        check("arranged a ride for you" in card.inner_text(), "traveler sees the proposal")
        card.locator("[data-guest-share]").check()
        card.locator('button:has-text("Accept and request offers")').click()
        for _ in range(20):
            time.sleep(0.3)
            if "It's your ride now" in web.toast():
                break
        check("It's your ride now" in web.toast(), "accepted: " + web.toast())
        rides = demo_get(base, "rider-b", "/requests")
        check(len(rides) == 1 and rides[0]["booked_by_name"] == "Rider A", "the ride is the traveler's, arranged by Rider A")
        check(demo_get(base, "rider-a", "/requests") == [], "not the booker's ride")
        phone = Phone(browser, url, "guest-phone")
        phone.tab("Trips")
        time.sleep(1.0)
        check("Rides you arranged" in phone.text() and "Accepted" in phone.text() and "Getting offers" in phone.text(),
              "booker sees the shared status on the phone: " + phone.text()[:400])
        check(not web.errors and not phone.errors, web.errors + phone.errors)
        log("rider A proposed; rider B accepted and shared on the web; rider A sees it on the phone; nothing booked before consent")


def case_queue(browser, log):
    """#135: one case queue. A rider's report shows in Unassigned with a count; safety claims it, asks for details
    (waiting on the rider); the rider sees the case reference and message on the web and replies on the phone;
    support can read it but not work it; safety starts the review and closes it; the rider sees why it closed."""
    with server(pilot=False) as base, mobile_app(base) as url:
        pickup = datetime.now(timezone.utc) + timedelta(hours=3)
        demo_post(base, "rider-a", "/itineraries", {"request_id": "case-itin-001", "origin_id": "v1-katy-0", "destination_id": "v1-iah-0",
                  "pickup_at": pickup.isoformat(), "return_at": None, "vehicle": "SEDAN", "seats": 1, "bags": 1})
        ride = demo_get(base, "rider-a", "/requests")[0]
        report = demo_post(base, "rider-a", f"/requests/{ride['id']}/safety-report", {"request_id": "case-report-001", "category": "OTHER"})
        ref = "CS-" + report["id"][:8].upper()
        context = browser.new_context(viewport={"width": 1280, "height": 860})
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.add_init_script("localStorage.setItem('rg.staff', 'staff-safety'); localStorage.setItem('rg.lang', 'en')")
        page.goto(base + "/admin")
        page.click('nav button[data-section="cases"]')
        page.wait_for_selector("[data-case-tabs]", timeout=8000)
        check(page.locator("[data-case-count='UNASSIGNED']").inner_text() == "1" and page.locator(f"[data-case-row='{ref}']").count() == 1,
              "the report is in Unassigned with a count of 1")
        check("not an emergency service" in page.inner_text("main"), "the queue says SOS here is not an emergency service")
        page.locator(f"[data-case-row='{ref}']").click()
        page.wait_for_selector(f"[data-case-ref='{ref}']", timeout=5000)
        page.click("[data-case-claim]")
        page.wait_for_selector("[data-case-message]", timeout=5000)
        time.sleep(0.6)
        page.select_option("#case-template", "NEED_DETAILS")
        page.check("#case-wait")
        page.click("[data-case-message]")
        time.sleep(1.2)
        check("Can you tell us a bit more?" in page.inner_text("#drawer"), "the message shows in the panel")
        page.fill("#case-note", "Synthetic note, call 713 555 0100")
        page.click("[data-case-add-note]")
        time.sleep(1.2)
        check("[removed]" in page.inner_text("#drawer") and "555 0100" not in page.inner_text("#drawer"), "a phone number in a note is removed")
        page.keyboard.press("Escape")
        time.sleep(0.4)
        check(page.locator("[data-case-count='WAITING']").inner_text() == "1" and page.locator("[data-case-count='UNASSIGNED']").inner_text() == "0",
              "the case moved to Waiting on reporter; the counts follow")

        web = Screen(browser, base, "case-web")
        web.tab("Account")
        row = web.page.locator(f"[data-case-row='{ref}']")
        row.wait_for(timeout=5000)
        text = row.inner_text()
        check("Waiting for you" in text and "Can you tell us a bit more?" in text and "Synthetic note" not in text and "staff-safety" not in text,
              "the rider sees the reference, status and message, never the staff note: " + text[:300])

        phone = Phone(browser, url, "case-phone")
        phone.tab("Account")
        time.sleep(1.0)
        check(ref in phone.text() and "Waiting for you" in phone.text(), "the phone shows the same case: " + phone.text()[:300])
        phone.page.get_by_test_id("case-reply-STILL_NEED_HELP").click()
        time.sleep(1.5)
        check("Being worked on" in phone.text() and "I still need help." in phone.text(), "the rider replied on the phone: " + phone.text()[:400])

        support = context.new_page()
        support.add_init_script("localStorage.setItem('rg.staff', 'staff-support'); localStorage.setItem('rg.lang', 'en')")
        support.goto(base + "/admin")
        support.click('nav button[data-section="cases"]')
        support.wait_for_selector("[data-case-tabs]", timeout=8000)
        support.click("[data-case-tab='ASSIGNED']")
        support.wait_for_selector(f"[data-case-row='{ref}']", timeout=5000)
        support.locator(f"[data-case-row='{ref}']").click()
        support.wait_for_selector("[data-case-readonly]", timeout=5000)
        check(support.locator("[data-case-actions]").count() == 0 and support.locator("[data-case-note]").count() == 0,
              "support can read the safety report but not work it or see notes")

        page.click("[data-case-tab='ASSIGNED']")
        page.wait_for_selector(f"[data-case-row='{ref}']", timeout=5000)
        page.locator(f"[data-case-row='{ref}']").click()
        page.wait_for_selector("[data-case-decide='ACKNOWLEDGE']", timeout=5000)
        page.click("[data-case-decide='ACKNOWLEDGE'] button")
        page.wait_for_selector("[data-case-decide='RESOLVE']", timeout=5000)
        page.click("[data-case-decide='RESOLVE'] button")
        time.sleep(1.2)
        check(page.locator("[data-case-actions]").count() == 0 and "Closed" in page.inner_text("#drawer"), "the case is closed")
        history = page.inner_text("[data-case-history]")
        check("claim" in history and "message" in history and int(page.locator("[data-case-history]").get_attribute("data-case-history")) >= 5,
              "the history has the claim, the message and the decision: " + history[:400])
        page.keyboard.press("Escape")
        page.click("[data-case-tab='RESOLVED']")
        page.wait_for_selector(f"[data-case-row='{ref}']", timeout=5000)
        web.tab("Trips")
        web.tab("Account")
        web.page.locator(f"[data-case-row='{ref}'] [data-case-closure]").wait_for(timeout=5000)
        check("We reviewed your report and finished our checks." in web.page.locator(f"[data-case-row='{ref}']").inner_text(),
              "the rider sees why it closed")
        if os.environ.get("RIDEGURU_E2E_SHOTS"):
            page.locator(f"[data-case-row='{ref}']").click()
            time.sleep(1.0)
            page.screenshot(path=str(Path(os.environ["RIDEGURU_E2E_SHOTS"]) / "case-queue.png"))
        check(not errors and not web.errors and not phone.errors, errors + web.errors + phone.errors)
        log("report in Unassigned; claimed, messaged and noted (number removed); rider saw it on the web and replied on the phone; "
            "support read-only; reviewed and closed; the rider saw the closure")


def finance_reconcile(browser, log):
    """#136: money in the console from the payment records. A completed, unpaid ride is "not collected yet",
    never collected or paid out; payouts the demo can't track show as unknown; the CSV is the page's rows,
    spreadsheet-safe; after the rider pays, it moves to collected once; support can't open Money."""
    with server(pilot=False) as base:
        rid = airport_dropoff(base, "driver-a", "fin-e2e")
        ref = "RB-" + rid[:8].upper()
        context = browser.new_context(viewport={"width": 1280, "height": 900}, accept_downloads=True)
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.add_init_script("localStorage.setItem('rg.staff', 'staff-treasurer'); localStorage.setItem('rg.lang', 'en')")
        page.goto(base + "/admin")
        page.wait_for_selector("[data-money]", timeout=8000)
        check("Money, last 30 days" in page.inner_text("main"), "the overview says which days its money covers")
        page.click('nav button[data-section="money"]')
        page.wait_for_selector("[data-money-riders]", timeout=8000)
        riders = page.inner_text("[data-money-riders]")
        check("Not collected yet" in riders and "Collected in the app\n$0.00" in riders, "unpaid: nothing collected: " + riders[:300])
        check(page.locator("[data-payout-unknown]").count() == 0, "unpaid: nothing is due to the driver yet, so nothing is unknown")
        row = page.locator(f"[data-money-row='{ref}']")
        check("Not paid yet" in row.inner_text() and "Not due" in row.inner_text(), "the ride is not paid and nothing is due to the driver: " + row.inner_text())
        with page.expect_download() as got:
            page.click("[data-money-export]")
        csv = Path(got.value.path()).read_text()
        check(csv.startswith("booking_ref,day,collection,payment_state") and ref in csv and ",DUE,NOT_DUE," in csv and len(csv.strip().splitlines()) == 2,
              "the CSV has the row, labelled: " + csv[:300])
        demo_post(base, "rider-a", f"/requests/{rid}/pay", {"request_id": "fin-e2e-pay"})
        demo_post(base, "rider-a", f"/requests/{rid}/pay", {"request_id": "fin-e2e-pay"})        # a replay counts once
        page.click('nav button[data-section="money"]')
        page.wait_for_selector(f"[data-money-row='{ref}']", timeout=8000)
        time.sleep(0.5)
        row = page.locator(f"[data-money-row='{ref}']").inner_text()
        check("Collected in the app" in row and "Payout not tracked here" in row, "after paying: collected; payout still not claimed: " + row)
        check(page.locator("[data-money-rides]").get_attribute("data-money-rides") == "1", "still one ride")
        check(page.locator("[data-payout-unknown]").count() == 1 and "Unknown" in page.inner_text("[data-money-drivers]"),
              "payouts the demo can't track are unknown, not paid")
        page.select_option("#money-pay", "DUE")
        time.sleep(1.0)
        check(page.locator("[data-money-row]").count() == 0, "the not-paid filter is now empty")
        page.click("[data-money-tab='exceptions']")
        page.wait_for_selector("[data-exceptions-empty]", timeout=5000)
        page.click("[data-definitions] summary")
        check("Money actually collected in the app" in page.inner_text("[data-definitions]"), "definitions are on the page")
        if os.environ.get("RIDEGURU_E2E_SHOTS"):
            page.screenshot(path=str(Path(os.environ["RIDEGURU_E2E_SHOTS"]) / "finance-reconcile.png"), full_page=True)
        support = context.new_page()
        support.add_init_script("localStorage.setItem('rg.staff', 'staff-support'); localStorage.setItem('rg.lang', 'en')")
        support.goto(base + "/admin")
        support.wait_for_selector("nav button", timeout=8000)
        check(support.locator('nav button[data-section="money"]').count() == 0, "support has no Money section")
        check(not errors, errors)
        log("unpaid ride: not collected, payout unknown; CSV labelled; paid once after a replay; filters; definitions; support kept out")


def ops_workbench(browser, log):
    """#134: the operations workbench. Dashboard counts open filtered rides; search by booking reference;
    filters; the ride panel by keyboard with its recovery state; riders with no trips; Spanish; tablet width; CSV."""
    with server(pilot=False) as base:
        pickup = datetime.now(timezone.utc) + timedelta(hours=3)
        for n, rider in enumerate(("rider-a", "rider-a")):
            demo_post(base, rider, "/itineraries", {"request_id": f"ops-itin-00{n}", "origin_id": "v1-katy-0", "destination_id": "v1-iah-0",
                      "pickup_at": (pickup + timedelta(hours=n)).isoformat(), "return_at": None, "vehicle": "SEDAN", "seats": 1, "bags": 1})
        rides = demo_get(base, "rider-a", "/requests")
        ref = rides[0]["booking_ref"]
        check(re.fullmatch(r"RB-[0-9A-F]{8}", ref or ""), "the rider's ride has a booking reference: " + str(ref))
        context = browser.new_context(viewport={"width": 1280, "height": 860}, accept_downloads=True)
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.add_init_script("localStorage.setItem('rg.staff', 'staff-ops'); localStorage.setItem('rg.lang', 'en')")
        page.goto(base + "/admin")
        page.wait_for_selector("[data-dashboard='today']", timeout=8000)
        tiles = page.locator("[data-ride-tiles]").inner_text()
        check("Waiting for a driver" in tiles and "Late to start" in tiles, "the dashboard shows the ride queues: " + tiles[:200])
        check(page.locator("[data-as-of]").count() == 1, "the dashboard says when it was updated")
        page.click("[data-window='last_7d']")
        page.wait_for_selector("[data-dashboard='last_7d']", timeout=5000)
        page.click("[data-tile-flag='unassigned']")
        page.wait_for_selector("[data-rides]", timeout=5000)
        check(page.locator("#ride-flag").input_value() == "unassigned" and page.locator("tr[data-ride]").count() == 2,
              "the Waiting tile opens the rides waiting for a driver")
        page.click("[data-clear]")
        # The table is already on the page; wait for Clear's redraw so it can't wipe what is typed next.
        for _ in range(50):
            if page.locator("#ride-flag").count() and page.locator("#ride-flag").input_value() == "":
                break
            time.sleep(0.1)
        page.wait_for_selector("[data-rides]", timeout=5000)
        page.fill("#ride-search", ref.lower())
        page.keyboard.press("Enter")
        for _ in range(50):      # wait for the search, not a fixed time: slower under a full run
            if page.locator("tr[data-ride]").count() == 1:
                break
            time.sleep(0.1)
        check(page.locator("tr[data-ride]").count() == 1 and page.locator(f"[data-ref='{ref}']").count() == 1, "search by reference finds one ride")
        page.select_option("#ride-status", "COMPLETED")
        time.sleep(1.0)
        check("No rides match these filters." in page.inner_text("main"), "a filter with no match says so")
        page.click("[data-clear]")
        time.sleep(1.0)
        row = page.locator(f"tr[data-ride='{rides[0]['id']}']")
        row.focus()
        page.keyboard.press("Enter")
        page.wait_for_selector(f"[data-drawer-ref='{ref}']", timeout=5000)
        check(page.evaluate("document.activeElement.id") == "drawer-close", "the panel takes focus")
        page.keyboard.press("Escape")
        time.sleep(0.3)
        check(page.locator("#drawer").is_hidden() and page.evaluate("document.activeElement.dataset.ride") == rides[0]["id"],
              "Escape closes the panel and focus goes back to the row")
        with page.expect_download() as got:
            page.click("[data-export]")
        csv = Path(got.value.path()).read_text()
        check(csv.startswith("booking_ref,pickup_at,status") and ref in csv and len(csv.splitlines()) == 3
              and (rides[0].get("pickup_point") or {}).get("label", "@@") not in csv, "the CSV has the page's rows and no pickup address: " + csv[:400])

        page.click('nav button[data-section="people"]')
        page.wait_for_selector("[data-riders]", timeout=5000)
        people = page.inner_text("main")
        check("No trips yet" in people and "Has ridden" in people, "riders with and without trips are listed: " + people[:300])
        page.click("[data-kind='driver']")
        page.wait_for_selector("[data-drivers]", timeout=5000)
        page.fill("#people-search", "driver-unv")
        page.keyboard.press("Enter")
        time.sleep(1.0)
        check(page.locator("tr[data-person]").count() == 1 and "Held" in page.inner_text("main"), "the unverified driver shows as held")

        page.select_option("#lang-pick", "es")
        time.sleep(1.2)
        check("Pasajeros y conductores" in page.inner_text("main") and "Retenido" in page.inner_text("main"), "the console in Spanish: " + page.inner_text("main")[:200])
        page.click('nav button[data-section="rides"]')
        page.wait_for_selector("[data-rides]", timeout=5000)
        check("Recogida desde" in page.inner_text("main") and "Esperando conductor" in page.inner_text("main"), "rides in Spanish")
        if os.environ.get("RIDEGURU_E2E_SHOTS"):
            page.screenshot(path=str(Path(os.environ["RIDEGURU_E2E_SHOTS"]) / "ops-workbench-es.png"))
        page.select_option("#lang-pick", "en")
        time.sleep(1.0)

        page.set_viewport_size({"width": 820, "height": 1100})
        time.sleep(0.6)
        check(page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1"), "tablet width: the page doesn't scroll sideways")
        if os.environ.get("RIDEGURU_E2E_SHOTS"):
            page.screenshot(path=str(Path(os.environ["RIDEGURU_E2E_SHOTS"]) / "ops-workbench-tablet.png"))
        check(not errors, errors)
        context.close()
        log("dashboard tile -> filtered rides; search by reference; filters; keyboard panel; CSV; people; Spanish; tablet")


JOURNEYS = {
    "mobile_tips": mobile_tips,
    "tips": tips,
    "mobile_flight_tracking": mobile_flight_tracking,
    "flight_tracking": flight_tracking,
    "mobile_driver_verification": mobile_driver_verification,
    "driver_verification": driver_verification,
    "mobile_own_rides": mobile_own_rides,
    "own_rides": own_rides,
    "admin_console": admin_console,
    "mobile_pay_options": mobile_pay_options,
    "pay_options": pay_options,
    "mobile_where_to": mobile_where_to,
    "where_to": where_to,
    "flash_discounts": flash_discounts,
    "city_retry": city_retry,
    "demo_ride": demo_ride,
    "ride_back_confirmation": ride_back_confirmation,
    "signed_in": signed_in_requirements_and_delay,
    "pickup_note": pickup_note,
    "dropoff_change": dropoff_change,
    "sos": sos,
    "block_driver": block_driver,
    "tolls": tolls,
    "delete_account": delete_account,
    "street_map": street_map,
    "admin_team": admin_team,
    "ops_workbench": ops_workbench,
    "case_queue": case_queue,
    "finance_reconcile": finance_reconcile,
    "guest_booking": guest_booking,
    "provider_sign_in": provider_sign_in,
    "mobile_provider_sign_in": mobile_provider_sign_in,
    "mobile_booking": mobile_booking,
    "mobile_demo_ride": mobile_demo_ride,
    "mobile_demo_safety": mobile_demo_safety,
    "mobile_signed_in": mobile_signed_in,
    "mobile_ride_back": mobile_ride_back,
    "fair_fare_steps": fair_fare_steps,
    "ride_now": ride_now,
    "live_tracking": live_tracking,
    "spanish": spanish,
    "phone_sign_in": phone_sign_in,
    "trip_contact": trip_contact,
    "public_ledger": public_ledger,
    "rider_self_serve": rider_self_serve,
    "trip_link": trip_link,
    "driver_net": driver_net,
    "comfort": comfort,
    "trip_segments": trip_segments,
    "saved_places": saved_places,
    "ridecheck": ridecheck,
    "underway_map_budget": underway_map_budget,
    "mobile_underway_map_budget": mobile_underway_map_budget,
    "public_rates": public_rates,
    "withdraw_offer": withdraw_offer,
    "shared_rides": shared_rides,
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
