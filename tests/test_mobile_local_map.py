# SPDX-License-Identifier: AGPL-3.0-only
"""Exported phone map: actual pinned renderer and loopback relay, no public providers."""
import os
import shutil
import subprocess
import tempfile
import threading
import unittest
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from backend import map_assets
from scripts import mobile_web

ROOT = Path(__file__).resolve().parents[1]
HTML = b"""<!doctype html><div id="map" style="width:600px;height:300px"></div>
<script type="module">
import "/map/mobile-map.mjs";
const model = {from:[29.77,-95.81], to:[29.98,-95.34],
 shape:[[29.77,-95.81],[29.80,-95.81],[29.80,-95.35],[29.98,-95.34]]};
const map = window.rideGuruMountLocalMap(document.getElementById("map"),model,
 ()=>document.body.dataset.state="ready",()=>document.body.dataset.state="failed");
window.updateCar = () => map.update({...model,car:[29.80,-95.81]});
window.stopMap = () => map.dispose();
</script>"""


class Backend(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        result = map_assets.asset(self.path)
        if not result:
            self.send_error(404)
            return
        status, headers, body = result
        self.send_response(status)
        for key, value in headers.items():
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class MobileMap(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        Path(self.temp.name, "index.html").write_bytes(HTML)
        self.backend = ThreadingHTTPServer(("127.0.0.1", 0), Backend)
        self.relay = mobile_web.serve(self.temp.name, f"http://127.0.0.1:{self.backend.server_port}", 0)
        for server in (self.backend, self.relay):
            threading.Thread(target=server.serve_forever, daemon=True).start()
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)
        self.url = f"http://127.0.0.1:{self.relay.server_port}"
        env = patch.dict(os.environ, {"RIDEGURU_LOCAL_MAP_STYLE": ""})
        env.start()
        self.addCleanup(env.stop)

    def test_worker_policy_preserved(self):
        with urllib.request.urlopen(self.url + "/vendor/maplibre-gl/maplibre-gl-worker.mjs") as res:
            self.assertEqual(res.status, 200)
            self.assertEqual(res.headers["Content-Security-Policy"], "default-src 'none'; script-src 'self'; connect-src 'self'")
            self.assertEqual(res.headers["Cross-Origin-Resource-Policy"], "same-origin")
        with urllib.request.urlopen(self.url + "/map/mobile-map.mjs") as res:
            self.assertIn("text/javascript", res.headers["Content-Type"])

    def test_renderer_and_failure(self):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            if os.environ.get("RIDEGURU_REQUIRE_MAP_BROWSER") == "1":
                self.fail("Required Playwright not installed")
            self.skipTest("Playwright not installed")
        browser_path = shutil.which("chromium") or shutil.which("google-chrome")
        with sync_playwright() as p:
            options = {"args": ["--no-sandbox", "--enable-unsafe-swiftshader"]}
            if not Path(p.chromium.executable_path).is_file() and browser_path:
                options["executable_path"] = browser_path
            try:
                browser = p.chromium.launch(**options)
            except Exception as exc:
                if os.environ.get("RIDEGURU_REQUIRE_MAP_BROWSER") == "1":
                    self.fail(f"Required Chromium unavailable: {exc}")
                self.skipTest("Chromium executable unavailable in this environment")
            page = browser.new_page(viewport={"width": 800, "height": 600})
            outside = []
            def guard(route):
                if route.request.url.startswith(self.url + "/"):
                    route.continue_()
                else:
                    outside.append(route.request.url)
                    route.abort()
            page.route("**/*", guard)
            page.goto(self.url)
            page.wait_for_selector('body[data-state="ready"]', timeout=15000)
            self.assertEqual(page.locator("#map canvas").count(), 1)
            self.assertEqual(page.locator('[data-rideguru-marker="pickup"]').count(), 1)
            self.assertEqual(page.locator('[data-rideguru-marker="destination"]').count(), 1)
            page.evaluate("window.updateCar()")
            self.assertEqual(page.locator('[data-rideguru-marker="car"]').count(), 1)
            self.assertIn("Synthetic test streets, not real streets", page.locator("#map").inner_text())
            self.assertFalse(outside)
            page.evaluate("window.stopMap()")
            self.assertEqual(page.locator("#map canvas").count(), 0)
            page.route("**/map/config.json", lambda r: r.abort())
            page.reload()
            page.wait_for_selector('body[data-state="failed"]', timeout=15000)
            self.assertEqual(page.locator("#map canvas").count(), 0)
            self.assertFalse(outside)
            browser.close()

    def test_route_geometry_and_request_boundary(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("Node unavailable")
        # Exercise our actual adapter with a deterministic renderer double;
        # the separate browser test exercises the vendored WebGL runtime.
        prelude = """
import assert from "node:assert/strict";
let rendered, config = {};
const element = () => ({style:{}, dataset:{}, setAttribute(){}, addEventListener(){}, removeEventListener(){}, replaceChildren(){}});
globalThis.document = {querySelector:()=>true, createElement:element};
globalThis.window = globalThis;
globalThis.location = {href:"http://127.0.0.1:8090/",origin:"http://127.0.0.1:8090"};
globalThis.fetch = async () => ({ok:true,json:async()=>config});
const module = {
 Map: class {
  constructor(opts){this.opts=opts;this.events={};rendered=this;}
  on(name,fn){this.events[name]=fn;}
  addControl(){}
  addSource(id,src){this.source=src;}
  addLayer(layer){this.layer=layer;}
  fitBounds(){}
  remove(){this.removed=true;}
 },
 Marker: class {setLngLat(p){this.point=p;return this;}addTo(){return this;}remove(){}},
 AttributionControl: class {}
};
"""
        source = (ROOT / "web/map/mobile-map.mjs").read_text()
        source = source.replace('import * as module from "/vendor/maplibre-gl/maplibre-gl.mjs";', prelude)
        checks = """
const model={from:[29.77,-95.81],to:[29.98,-95.34],shape:[[29.77,-95.81],[29.80,-95.81],[29.98,-95.34]]};
let ready=false, failed=false;
const view=window.rideGuruMountLocalMap(element(),model,()=>ready=true,()=>failed=true);
await new Promise(r=>setTimeout(r,0)); rendered.events.load();
assert(ready && !failed);
assert.deepEqual(rendered.source.data.geometry.coordinates,model.shape.map(p=>[p[1],p[0]]));
assert(!rendered.layer.paint["line-dasharray"]);
assert.throws(()=>rendered.opts.transformRequest("https://example.invalid/tile"));
view.dispose();assert(rendered.removed);
ready=false;
const fallback=window.rideGuruMountLocalMap(element(),{...model,shape:null},()=>ready=true,()=>failed=true);
await new Promise(r=>setTimeout(r,0)); rendered.events.load();
assert(ready && rendered.layer.paint["line-dasharray"]);
fallback.dispose();
config={style_url:"https://example.invalid/style.json"};failed=false;
window.rideGuruMountLocalMap(element(),model,()=>{},()=>failed=true);
await new Promise(r=>setTimeout(r,0)); assert(failed);
"""
        out = subprocess.run([node, "--input-type=module"], input=source + checks,
                             text=True, capture_output=True, timeout=15)
        self.assertEqual(out.returncode, 0, out.stderr)

    def test_booking_passes_road_shape_only_when_road(self):
        src = (ROOT / "mobile/src/screens/WhereTo.tsx").read_text()
        self.assertIn('quote?.distance_source === "ROAD" ? roadShape(quote.route_shape) : null', src)
        self.assertIn("Show street map on this device", src)


if __name__ == "__main__":
    unittest.main()
