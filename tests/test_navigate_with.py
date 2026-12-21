# SPDX-License-Identifier: AGPL-3.0-only
""""Navigate with": the web app and the phone app hand the same destination to the same
maps apps, Organic Maps and OsmAnd only on Android, remembered per driver.

Runs navUrl() and friends from web/app.html and mobile/src/navigate.ts in node.
Public places only.
"""
import json
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PAGE = (ROOT / "web" / "app.html").read_text()
NODE = shutil.which("node")


def node_ok():
    if not NODE:
        return False
    return subprocess.run([NODE, "--experimental-strip-types", "--no-warnings", "-e", "1"], capture_output=True).returncode == 0


# Rides as the driver sees them once assigned: exact points, and area-only test-place rides.
EXACT = {"status": "ASSIGNED", "direction": "TO_AIRPORT", "zone": "Katy", "airport": "IAH",
         "pickup_point": {"lat": 29.7714, "lon": -95.8113, "label": "Katy Mills, Katy, TX"},
         "dropoff_point": {"lat": 29.9844, "lon": -95.3414, "label": "Bush Intercontinental Airport (IAH)"}}
CASES = [EXACT, dict(EXACT, status="IN_PROGRESS"),
         {"status": "ASSIGNED", "direction": "FROM_AIRPORT", "zone": "Katy", "airport": "HOU"},
         {"status": "IN_PROGRESS", "direction": "FROM_AIRPORT", "zone": "Katy", "airport": "HOU"},
         {"status": "IN_PROGRESS", "direction": "CITY", "zone": "Katy", "destination_zone": "Downtown"}]
APPS = ["google", "apple", "waze", "organic", "osmand"]

SCRIPT = r"""
const vm = require("vm");
const cases = %(cases)s, apps = %(apps)s;
const page = require("fs").readFileSync(%(page)s, "utf8");
const nav = page.slice(page.indexOf("const NAV_APPS = ["), page.indexOf("function mapsLinks(r)"));
const ends = page.slice(page.indexOf("function ends(r) {"), page.indexOf("function ends(r) {") + 400).split("\n}\n")[0] + "\n}";
const out = {};
for (const ua of ["Mozilla/5.0 (Linux; Android 14)", "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0)", "Mozilla/5.0 (X11; Linux x86_64)"]) {
  const saved = {};
  const ctx = { navigator: { userAgent: ua }, encodeURIComponent, AIRPORT_NAMES: { IAH: 1, HOU: 1 },
    store: (k, v) => v === undefined ? (saved[k] ?? null) : (saved[k] = v), me: () => ctx.who, who: "driver-a" };
  vm.createContext(ctx);
  vm.runInContext(nav + ends + "\nfunction isAirport(a) { return Object.prototype.hasOwnProperty.call(AIRPORT_NAMES, a); }" +
    "\nthis.api = { navApps, navChoice, navUrl, ends, isAirport };", ctx);
  const w = ctx.api;
  const r = {};
  r.apps = w.navApps().map(a => a.id);
  r.first = w.navChoice().id;
  ctx.store("rg.nav.driver-a", "waze");
  r.saved = w.navChoice().id;
  ctx.who = "driver-b";
  r.other = w.navChoice().id;
  ctx.store("rg.nav.driver-b", "organic");
  r.androidOnly = w.navChoice().id;
  out[ua] = r;
}
// Destinations as mapsLinks() builds them.
const place = (isAirport, a) => isAirport(a) ? a + " airport Houston" : a + ", TX";
const ctx = { navigator: { userAgent: "" }, encodeURIComponent, AIRPORT_NAMES: { IAH: 1, HOU: 1 }, store: () => null, me: () => "" };
vm.createContext(ctx);
vm.runInContext(nav + ends + "\nfunction isAirport(a) { return Object.prototype.hasOwnProperty.call(AIRPORT_NAMES, a); }" +
  "\nthis.api = { navUrl, ends, isAirport };", ctx);
out.web = cases.map(r => {
  const toPickup = r.status !== "IN_PROGRESS";
  const point = toPickup ? r.pickup_point : r.dropoff_point;
  const dest = point && r.pickup_point && r.dropoff_point ? { lat: point.lat, lon: point.lon, label: point.label }
    : { label: place(ctx.api.isAirport, ctx.api.ends(r)[toPickup ? 0 : 1]) };
  return apps.map(a => ctx.api.navUrl(a, dest));
});
import(%(mobile)s).then(m => {
  out.mobile = cases.map(r => apps.map(a => m.navUrl(a, m.navDest(r))));
  out.mobileApps = { android: m.navApps("android").map(a => a.id), ios: m.navApps("ios").map(a => a.id), other: m.navApps("other").map(a => a.id) };
  out.device = [m.deviceKind("android"), m.deviceKind("web", "Mozilla/5.0 (Linux; Android 14)"), m.deviceKind("ios"),
                m.deviceKind("web", "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0)"), m.deviceKind("web", "Mozilla/5.0 (X11)")];
  out.mobileSaved = [m.savedNav("driver-a", "ios"), m.savedNav("driver-a", "android")];
  m.saveNav("driver-a", "osmand");
  out.mobileSaved.push(m.savedNav("driver-a", "android"), m.savedNav("driver-a", "other"), m.savedNav("driver-b", "android"));
  console.log(JSON.stringify(out));
});
"""


@unittest.skipUnless(node_ok(), "needs node 22 with --experimental-strip-types")
class NavigateWith(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        script = SCRIPT % {"cases": json.dumps(CASES), "apps": json.dumps(APPS), "page": json.dumps(str(ROOT / "web" / "app.html")),
                           "mobile": json.dumps((ROOT / "mobile" / "src" / "navigate.ts").as_uri())}
        result = subprocess.run([NODE, "--experimental-strip-types", "--no-warnings", "-"], input=script,
                                capture_output=True, text=True, cwd=ROOT, timeout=60)
        if result.returncode:
            raise AssertionError(result.stderr[-2000:])
        cls.out = json.loads(result.stdout)

    def test_android_gets_organic_maps_and_osmand(self):
        android = self.out["Mozilla/5.0 (Linux; Android 14)"]
        iphone = self.out["Mozilla/5.0 (iPhone; CPU iPhone OS 18_0)"]
        desktop = self.out["Mozilla/5.0 (X11; Linux x86_64)"]
        self.assertEqual(android["apps"], APPS)
        self.assertEqual(iphone["apps"], ["google", "apple", "waze"])
        self.assertEqual(desktop["apps"], ["google", "apple", "waze"])
        self.assertEqual(self.out["mobileApps"], {"android": APPS, "ios": ["google", "apple", "waze"], "other": ["google", "apple", "waze"]})
        self.assertEqual(self.out["device"], ["android", "android", "ios", "ios", "other"])

    def test_choice_is_remembered_per_driver(self):
        for ua, r in self.out.items():
            if not ua.startswith("Mozilla"):
                continue
            iphone = "iPhone" in ua
            self.assertEqual(r["first"], "apple" if iphone else "google", ua)
            self.assertEqual(r["saved"], "waze", ua)
            self.assertEqual(r["other"], "apple" if iphone else "google", "another driver keeps their own choice")
            # An Android-only app saved on an Android phone falls back elsewhere.
            self.assertEqual(r["androidOnly"], "organic" if "Android" in ua else ("apple" if iphone else "google"), ua)
        self.assertEqual(self.out["mobileSaved"], ["apple", "google", "osmand", "google", "google"])

    def test_web_and_phone_hand_over_the_same_destination(self):
        self.assertEqual(self.out["web"], self.out["mobile"])

    def test_links(self):
        to_pickup, to_dropoff, airport_pickup, area_dropoff, city = self.out["web"]
        self.assertEqual(to_pickup, [
            "https://www.google.com/maps/dir/?api=1&travelmode=driving&destination=29.7714%2C-95.8113",
            "https://maps.apple.com/?daddr=29.7714%2C-95.8113&dirflg=d",
            "https://waze.com/ul?ll=29.7714%2C-95.8113&navigate=yes",
            "om://route?dll=29.7714,-95.8113&daddr=Katy%20Mills%2C%20Katy%2C%20TX&type=vehicle",
            "osmand.api://navigate?dest_lat=29.7714&dest_lon=-95.8113&dest_name=Katy%20Mills%2C%20Katy%2C%20TX&profile=car"])
        self.assertIn("29.9844%2C-95.3414", to_dropoff[0], "the drop-off once the trip has started")
        self.assertEqual(airport_pickup[2], "https://waze.com/ul?q=HOU%20airport%20Houston&navigate=yes")
        self.assertEqual(airport_pickup[3], "geo:0,0?q=HOU%20airport%20Houston")
        self.assertEqual(area_dropoff[0], "https://www.google.com/maps/dir/?api=1&travelmode=driving&destination=Katy%2C%20TX")
        self.assertEqual(city[1], "https://maps.apple.com/?daddr=Downtown%2C%20TX&dirflg=d")


class NavigateWithIsWired(unittest.TestCase):
    def test_web_and_phone_show_it_on_the_drivers_ride(self):
        self.assertIn("card.append(nextStep(r), mapsLinks(r),", PAGE)
        self.assertIn('"aria-label": "Navigate with"', PAGE)
        drive = (ROOT / "mobile" / "src" / "screens" / "Drive.tsx").read_text()
        self.assertIn("<NavigateWith r={r} />", drive)
        es = json.loads((ROOT / "web" / "i18n" / "es.json").read_text())
        self.assertEqual(es["text"]["Navigate with"], "Navegar con")


if __name__ == "__main__":
    unittest.main()
