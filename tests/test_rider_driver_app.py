# SPDX-License-Identifier: AGPL-3.0-only
"""Rider and driver app page (web/app.html): data parity, safety and serving."""
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path
from urllib.error import HTTPError

from backend.community_experience import CAPACITY
from backend.local_routing import POINTS
from backend.pricing import ROUTES

ROOT = Path(__file__).resolve().parents[1]
PAGE = (ROOT / "web" / "app.html").read_text(encoding="utf-8")


def embedded_json(element_id):
    match = re.search(
        r'<script type="application/json" id="' + element_id + r'">(.*?)</script>',
        PAGE,
        re.S,
    )
    return json.loads(match.group(1))


class AppPageContent(unittest.TestCase):
    def test_route_table_matches_backend(self):
        expected = {a: {z: list(v) for z, v in zones.items()} for a, zones in ROUTES.items()}
        self.assertEqual(embedded_json("routes-data"), expected)

    def test_map_points_match_backend(self):
        expected = {k: list(v) for k, v in POINTS.items()}
        self.assertEqual(embedded_json("points-data"), expected)

    def test_vehicle_capacity_matches_backend(self):
        expected = {k: list(v) for k, v in CAPACITY.items()}
        self.assertEqual(embedded_json("capacity-data"), expected)

    def test_release_reasons_match_backend(self):
        market = (ROOT / "backend" / "community_market.py").read_text(encoding="utf-8")
        backend = re.search(r'get_enum\(body\["reason"\],\(([^)]*)\)', market).group(1)
        expected = re.findall(r'"([A-Z_]+)"', backend)
        shown = re.findall(r'\["([A-Z_]+)", "', PAGE.split("const RELEASE_REASONS")[1].split("];")[0])
        self.assertEqual(shown, expected)

    def test_help_categories_match_backend(self):
        from backend import pilot_support
        market = (ROOT / "backend" / "community_market.py").read_text(encoding="utf-8")
        safety = re.search(r'get_enum\(body\["category"\],\(([^)]*)\),"safety category"\)', market).group(1)
        help_data = embedded_json("help-data")
        self.assertEqual(help_data["safety"], re.findall(r'"([A-Z_]+)"', safety))
        self.assertEqual(help_data["support"], {k: list(v) for k, v in pilot_support.SUPPORT_KINDS.items()})
        self.assertEqual(help_data["items"], list(pilot_support.ITEM_CATEGORIES))
        self.assertEqual(help_data["feedback"], {k: list(v) for k, v in pilot_support.FEEDBACK_TAGS.items()})

    def test_every_help_code_has_a_label(self):
        help_data = embedded_json("help-data")
        codes = set(help_data["safety"] + help_data["items"])
        for group in ("support", "feedback"):
            for values in help_data[group].values():
                codes.update(values)
        names = PAGE.split("const HELP_NAMES = {")[1].split("};")[0]
        for code in codes:
            self.assertIn(code + ":", names)

    def test_return_decisions_exist_in_backend(self):
        backend = (ROOT / "backend" / "community_return.py").read_text(encoding="utf-8")
        backend += (ROOT / "backend" / "community_market.py").read_text(encoding="utf-8")
        names = PAGE.split("const RETURN_DECISIONS = {")[1].split("};")[0]
        codes = re.findall(r"^  ([A-Z_]+):", names, re.M)
        self.assertGreaterEqual(len(codes), 6)
        for code in codes:
            self.assertIn('"' + code + '"', backend)

    def test_places_match_backend_catalog(self):
        from backend.itineraries import PLACES
        expected = [{"id": v["id"], "area": v["area"], "label": v["label"]} for v in PLACES.values()]
        self.assertEqual(embedded_json("places-data"), expected)

    def test_city_routes_match_backend(self):
        from backend.city_routes import ZONES, estimate
        table = embedded_json("city-routes-data")
        self.assertEqual(set(table), set(ZONES))
        for a, row in table.items():
            for b, value in row.items():
                self.assertEqual(value, list(estimate(a, b)), (a, b))

    def test_stop_kinds_match_backend(self):
        from backend.community_experience import STOP_KINDS
        names = PAGE.split("const STOP_NAMES = {")[1].split("};")[0]
        self.assertEqual(re.findall(r"([A-Z]+):", names), list(STOP_KINDS))

    def test_booking_uses_atomic_itineraries(self):
        # New rides are created only through /itineraries, never leg by leg.
        self.assertIn('api("/itineraries", { request_id: key, ...command })', PAGE)
        self.assertNotRegex(PAGE, r'api\("/requests", \{')

    def test_pickup_change_and_airport_confirmation_guards(self):
        self.assertIn('"/ack-pickup"', PAGE)
        self.assertIn('if (r.pickup_change_pending) return pickupChange(r);', PAGE)
        self.assertIn('anchor.status === "COMPLETED" && f.atAirport === true', PAGE)

    def test_no_html_parsing_of_server_text(self):
        # Every server string must go through textContent, never markup.
        for risky in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval("):
            self.assertNotIn(risky, PAGE)

    def test_no_outside_resources(self):
        # Only same-origin resources; the "Navigate with" links (Google, Apple, Waze) are
        # plain navigation. Street map tiles are the one exception, and only after the
        # person turns them on.
        sources = re.findall(r'(?:src|href)="(https?://[^"]+)"', PAGE)
        self.assertEqual(sources, [])
        outside = set(re.findall(r'"(https?://[a-z.]+)/', PAGE))
        self.assertEqual(outside, {"https://www.google.com", "https://maps.apple.com", "https://waze.com", "https://tile.openstreetmap.org"})
        self.assertIn('const tilesOn = () => !navigator.webdriver && store("rg.map") === "on";', PAGE)
        self.assertEqual(PAGE.count("TILE_URL"), 2)

    def test_manifest_points_at_app(self):
        manifest = json.loads((ROOT / "web" / "manifest.webmanifest").read_text(encoding="utf-8"))
        self.assertEqual(manifest["start_url"], "/app")
        self.assertEqual(manifest["display"], "standalone")
        for icon in manifest["icons"]:
            self.assertTrue((ROOT / "web" / icon["src"].lstrip("/")).is_file())


class AppPageServing(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            cls.port = s.getsockname()[1]
        cls.temp = tempfile.TemporaryDirectory()
        env = {
            **os.environ,
            "AERO_COMMUNITY_PORT": str(cls.port),
            "AERO_COMMUNITY_TICK_SECONDS": "0",
            "AERO_COMMUNITY_DB": str(Path(cls.temp.name) / "app.sqlite3"),
        }
        cls.proc = subprocess.Popen(
            [sys.executable, "community_local.py"],
            cwd=ROOT,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        for _ in range(50):
            try:
                cls.get("/health")
                break
            except OSError:
                time.sleep(0.1)
        else:
            cls.tearDownClass()
            raise RuntimeError("Server failed to start")

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        cls.proc.wait(timeout=5)
        cls.temp.cleanup()

    @classmethod
    def get(cls, path, host=None):
        request = urllib.request.Request(f"http://127.0.0.1:{cls.port}{path}")
        if host:
            request.add_header("Host", host)
        try:
            with urllib.request.urlopen(request, timeout=3) as resp:
                return resp.status, dict(resp.headers), resp.read()
        except HTTPError as e:
            return e.code, dict(e.headers), e.read()

    def test_serves_app_with_strict_policy(self):
        status, headers, body = self.get("/app")
        self.assertEqual(status, 200)
        self.assertTrue(headers["Content-Type"].startswith("text/html"))
        self.assertIn("default-src 'self'", headers["Content-Security-Policy"])
        self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
        self.assertIn(b"Book a ride", body)

    def test_serves_manifest_and_icon(self):
        status, headers, body = self.get("/manifest.webmanifest")
        self.assertEqual((status, headers["Content-Type"]), (200, "application/manifest+json"))
        self.assertEqual(json.loads(body)["name"], "RideGuru")
        status, headers, _ = self.get("/app-icon.svg")
        self.assertEqual((status, headers["Content-Type"]), (200, "image/svg+xml"))

    def test_existing_console_still_served(self):
        status, _, body = self.get("/")
        self.assertEqual(status, 200)
        self.assertIn(b"<title>RideGuru", body[:400])

    def test_unknown_page_is_not_a_file(self):
        # Only the listed pages are files; any other path goes to the JSON API.
        for path in ("/app.html", "/web/app.html", "/../community_local.py"):
            status, headers, body = self.get(path)
            self.assertIn(status, (401, 404))
            self.assertEqual(headers["Content-Type"], "application/json")
            self.assertNotIn(b"<html", body)

    def test_rejects_other_hosts(self):
        status, _, body = self.get("/app", host="evil.example")
        self.assertEqual(status, 403)
        self.assertNotIn(b"<html", body)


class PilotAppServing(unittest.TestCase):
    """pilot_local.py serves the same page in signed-in mode."""

    @classmethod
    def setUpClass(cls):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            cls.port = s.getsockname()[1]
        cls.temp = tempfile.TemporaryDirectory()
        env = {
            **os.environ,
            "AERO_PILOT_PORT": str(cls.port),
            "AERO_COMMUNITY_TICK_SECONDS": "0",
            "AERO_PILOT_DB": str(Path(cls.temp.name) / "pilot.sqlite3"),
        }
        cls.proc = subprocess.Popen(
            [sys.executable, "pilot_local.py"],
            cwd=ROOT,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        for _ in range(50):
            try:
                cls.get("/health")
                break
            except OSError:
                time.sleep(0.1)
        else:
            cls.tearDownClass()
            raise RuntimeError("Server failed to start")

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        cls.proc.wait(timeout=5)
        cls.temp.cleanup()

    get = classmethod(AppPageServing.get.__func__)

    def test_app_is_served_in_signed_in_mode(self):
        status, headers, body = self.get("/app")
        self.assertEqual(status, 200)
        self.assertIn(b'<body data-pilot="true">', body)
        self.assertIn("default-src 'self'", headers["Content-Security-Policy"])

    def test_icon_and_manifest_are_not_rewritten(self):
        status, _, body = self.get("/app-icon.svg")
        self.assertEqual(status, 200)
        self.assertNotIn(b"data-pilot", body)
        status, _, body = self.get("/manifest.webmanifest")
        self.assertEqual(json.loads(body)["start_url"], "/app")

    def test_demo_identities_stay_disabled(self):
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/requests",
            headers={"X-Demo-Actor": "rider-a"},
        )
        with self.assertRaises(HTTPError) as caught:
            urllib.request.urlopen(request, timeout=3)
        self.assertEqual(caught.exception.code, 403)

    def test_signed_out_api_needs_sign_in(self):
        status, _, body = self.get("/requests")
        self.assertEqual(status, 401)
        self.assertNotIn(b"<html", body)


if __name__ == "__main__":
    unittest.main()
