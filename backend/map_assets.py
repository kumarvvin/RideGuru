# SPDX-License-Identifier: AGPL-3.0-only
"""Files and headers for the local street map (#86), shared by both local servers.

The map renderer (MapLibre GL JS, vendored under web/vendor/maplibre-gl, see VENDORED.json) and its street data
(web/map/streets.geojson, synthetic) are served from this server, so drawing a map sends nothing to any other host.

An operator can point the map at their own tile server on this machine instead, with
RIDEGURU_LOCAL_MAP_STYLE=http://127.0.0.1:8080/styles/basic/style.json (loopback only). Its origin is then
added to connect-src and img-src, and nothing else. Public tile hosts are not accepted here: sharing trip areas
with a third party needs a separate owner and privacy decision (#86).
"""
import json
import os
import re
from pathlib import Path

WEB = Path(__file__).resolve().parents[1] / "web"

# path -> (file under web/, content type, extra CSP for that response or None)
WORKER_CSP = "default-src 'none'; script-src 'self'; connect-src 'self'{extra}"
STATIC = {
    "/vendor/maplibre-gl/maplibre-gl.mjs": ("vendor/maplibre-gl/maplibre-gl.mjs", "text/javascript; charset=utf-8", None),
    "/vendor/maplibre-gl/maplibre-gl-worker.mjs": ("vendor/maplibre-gl/maplibre-gl-worker.mjs", "text/javascript; charset=utf-8", WORKER_CSP),
    "/vendor/maplibre-gl/maplibre-gl.css": ("vendor/maplibre-gl/maplibre-gl.css", "text/css; charset=utf-8", None),
    "/map/mobile-map.mjs": ("map/mobile-map.mjs", "text/javascript; charset=utf-8", None),
    "/map/passenger-map.mjs": ("map/passenger-map.mjs", "text/javascript; charset=utf-8", None),
    "/map/streets.geojson": ("map/streets.geojson", "application/geo+json", None),
}
# Recorded upstream licence, linked from the map's attribution.
STATIC["/vendor/maplibre-gl/LICENSE.txt"] = ("vendor/maplibre-gl/LICENSE.txt", "text/plain; charset=utf-8", None)

LOOPBACK_STYLE = re.compile(r"\A(https?://(?:127\.0\.0\.1|localhost)(?::\d{1,5})?)/[A-Za-z0-9._~/-]{1,200}\Z")


def local_style():
    """(style URL, origin) of an operator's own loopback tile server, or (None, None)."""
    value = os.environ.get("RIDEGURU_LOCAL_MAP_STYLE", "").strip()
    match = LOOPBACK_STYLE.fullmatch(value)
    return (value, match[1]) if match else (None, None)


def page_csp(extra=""):
    """The app pages' policy. 'self' for scripts and styles lets the vendored map load; workers come from
    script-src 'self' (same-origin module worker, no blob:)."""
    _, origin = local_style()
    more = f" {origin}" if origin else ""
    return ("default-src 'self'; img-src 'self' https://tile.openstreetmap.org" + more + "; connect-src 'self'" + more +
            "; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; frame-ancestors 'none'" + extra)


def config():
    style, _ = local_style()
    return {"style_url": style, "synthetic_streets": style is None, "renderer": "maplibre-gl 6.23.1"}


def asset(path):
    """(status, headers, bytes) for a map file, or None if the path isn't one."""
    if path == "/map/config.json":
        body = json.dumps(config()).encode()
        return 200, {"Content-Type": "application/json", "Cache-Control": "no-store"}, body
    entry = STATIC.get(path.split("?", 1)[0])
    if not entry:
        return None
    name, content_type, csp = entry
    headers = {"Content-Type": content_type, "Cache-Control": "no-cache", "X-Content-Type-Options": "nosniff",
               "Cross-Origin-Resource-Policy": "same-origin"}
    if csp:
        _, origin = local_style()
        headers["Content-Security-Policy"] = csp.format(extra=f" {origin}" if origin else "")
    return 200, headers, (WEB / name).read_bytes()
