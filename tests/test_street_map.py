# SPDX-License-Identifier: AGPL-3.0-only
"""#86: the local street map (MapLibre, vendored, same origin, synthetic streets) and its security rules."""
import hashlib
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
from unittest import mock
from urllib.error import HTTPError

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend import map_assets  # noqa: E402

PAGE = (ROOT / "web" / "app.html").read_text()
VENDOR = ROOT / "web" / "vendor" / "maplibre-gl"


class Assets(unittest.TestCase):
    def test_vendored_files_match_their_record(self):
        record = json.loads((VENDOR / "VENDORED.json").read_text())
        self.assertEqual((record["package"], record["version"], record["license"]), ("maplibre-gl", "6.23.1", "BSD-3-Clause"))
        for name, digest in record["files"].items():
            self.assertEqual(hashlib.sha256((VENDOR / name).read_bytes()).hexdigest(), digest, name)
        self.assertIn("v6.23.1", (VENDOR / "maplibre-gl.mjs").read_text()[:300])
        self.assertIn("MapLibre contributors", (VENDOR / "LICENSE.txt").read_text())

    def test_streets_are_synthetic_and_up_to_date(self):
        done = subprocess.run([sys.executable, "scripts/build_synthetic_streets.py", "--check"], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        data = json.loads((ROOT / "web" / "map" / "streets.geojson").read_text())
        self.assertTrue(data["properties"]["synthetic"])
        self.assertTrue(all(f["properties"]["synthetic"] for f in data["features"]))
        self.assertTrue(all(29.45 <= lat <= 30.25 and -96.05 <= lon <= -94.95
                            for f in data["features"] for lon, lat in f["geometry"]["coordinates"]))

    def test_page_policy_adds_only_self(self):
        with mock.patch.dict(os.environ, {"RIDEGURU_LOCAL_MAP_STYLE": ""}):
            csp = map_assets.page_csp()
        self.assertIn("script-src 'self' 'unsafe-inline'", csp)
        self.assertIn("style-src 'self' 'unsafe-inline'", csp)
        self.assertIn("connect-src 'self';", csp)
        self.assertNotIn("blob:", csp)
        self.assertNotIn("worker-src", csp)                      # workers fall back to script-src 'self'
        hosts = set(re.findall(r"https?://[^\s;]+", csp))
        self.assertEqual(hosts, {"https://tile.openstreetmap.org"})   # the earlier opt-in, unchanged

    def test_only_a_loopback_tile_server_can_be_configured(self):
        for bad in ("https://tiles.openfreemap.org/styles/liberty", "http://example.com/style.json", "http://127.0.0.1.evil.test/s.json",
                    "http://localhost@evil.test/s.json", "file:///etc/passwd", "http://127.0.0.1:8080/../x?y=1"):
            with mock.patch.dict(os.environ, {"RIDEGURU_LOCAL_MAP_STYLE": bad}):
                self.assertEqual(map_assets.local_style(), (None, None), bad)
                self.assertNotIn("evil", map_assets.page_csp())
                self.assertTrue(map_assets.config()["synthetic_streets"])
        with mock.patch.dict(os.environ, {"RIDEGURU_LOCAL_MAP_STYLE": "http://127.0.0.1:8080/styles/basic/style.json"}):
            self.assertEqual(map_assets.local_style()[1], "http://127.0.0.1:8080")
            self.assertIn("connect-src 'self' http://127.0.0.1:8080", map_assets.page_csp())
            self.assertEqual(map_assets.config()["style_url"], "http://127.0.0.1:8080/styles/basic/style.json")

    def test_unknown_paths_are_not_served(self):
        for path in ("/vendor/maplibre-gl/", "/vendor/maplibre-gl/../../backend/app.py", "/map/../community_local.py",
                     "/vendor/maplibre-gl/package.json", "/map/streets.json"):
            self.assertIsNone(map_assets.asset(path), path)

    def test_page_uses_the_vendored_copy_and_keeps_the_fallback(self):
        self.assertIn('import("/vendor/maplibre-gl/maplibre-gl.mjs")', PAGE)
        self.assertIn("function sketchSvg(", PAGE)                  # the plain drawing stays
        self.assertIn('const localMapOn = () => store("rg.map") === "local";', PAGE)
        self.assertNotIn("glyphs", PAGE)                            # no text layers: no glyph requests
        self.assertNotIn("openfreemap", PAGE.lower())
        self.assertIn("Estimated path, not roads", PAGE)
        self.assertIn("Synthetic test streets, not real streets", PAGE)


class Served(unittest.TestCase):
    """Both local servers serve the map files with the right types and headers."""

    def start(self, script, extra):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        db = str(Path(temp.name) / "m.sqlite3")
        env = {**os.environ, "AERO_COMMUNITY_TICK_SECONDS": "0", **{k: v.format(port=port, db=db) for k, v in extra.items()}}
        env.pop("RIDEGURU_LOCAL_MAP_STYLE", None)
        proc = subprocess.Popen([sys.executable, script], cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(lambda: (proc.terminate(), proc.wait(timeout=5)))
        for _ in range(80):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=1)
                break
            except OSError:
                time.sleep(0.1)
        return port

    def get(self, port, path, host=None):
        request = urllib.request.Request(f"http://127.0.0.1:{port}{path}")
        if host:
            request.add_header("Host", host)
        try:
            with urllib.request.urlopen(request, timeout=3) as resp:
                return resp.status, dict(resp.headers), resp.read()
        except HTTPError as e:
            return e.code, dict(e.headers), e.read()

    def check(self, port):
        status, headers, body = self.get(port, "/vendor/maplibre-gl/maplibre-gl.mjs")
        self.assertEqual((status, headers["Content-Type"]), (200, "text/javascript; charset=utf-8"))
        self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
        status, headers, _ = self.get(port, "/vendor/maplibre-gl/maplibre-gl-worker.mjs")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Security-Policy"], "default-src 'none'; script-src 'self'; connect-src 'self'")
        status, headers, body = self.get(port, "/map/streets.geojson")
        self.assertEqual((status, headers["Content-Type"]), (200, "application/geo+json"))
        self.assertTrue(json.loads(body)["properties"]["synthetic"])
        status, _, body = self.get(port, "/map/config.json")
        self.assertEqual((status, json.loads(body)["synthetic_streets"]), (200, True))
        status, headers, _ = self.get(port, "/app")
        self.assertIn("script-src 'self' 'unsafe-inline'", headers["Content-Security-Policy"])
        # Another Host (DNS rebinding) gets no files.
        self.assertNotEqual(self.get(port, "/vendor/maplibre-gl/maplibre-gl.mjs", host="evil.test")[0], 200)

    def test_demo_server(self):
        self.check(self.start("community_local.py", {"AERO_COMMUNITY_PORT": "{port}", "AERO_COMMUNITY_DB": "{db}"}))

    def test_signed_in_server(self):
        port = self.start("pilot_local.py", {"AERO_PILOT_PORT": "{port}", "AERO_PILOT_DB": "{db}"})
        self.check(port)
        _, headers, _ = self.get(port, "/app")
        self.assertIn("base-uri 'none'; form-action 'self'", headers["Content-Security-Policy"])


class PhonePin(unittest.TestCase):
    SRC = (ROOT / "mobile" / "src" / "screens" / "WhereTo.tsx").read_text()

    def test_saved_places_are_declared_before_the_note_lookup_uses_them(self):
        # Choosing a pickup used to crash the phone's Where to? ("Cannot access ... before initialization").
        self.assertLess(self.SRC.index("const saved = places.saved;"), self.SRC.index("const savedAt = "))

    def test_pin_buttons_and_requote_on_points(self):
        for dir_ in ("north", "south", "west", "east"):
            self.assertIn('"' + dir_ + '"', self.SRC)
        self.assertIn('testID={"pin-" + dir}', self.SRC)
        self.assertIn("}, [pickup?.lat, pickup?.lon, dropoff?.lat, dropoff?.lon, later, laterAt.getTime()]);", self.SRC)
        self.assertIn('"Pin near "', self.SRC)


if __name__ == "__main__":
    unittest.main()
