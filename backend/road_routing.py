# SPDX-License-Identifier: AGPL-3.0-only
"""Road distance and drive time between two points, from an OSRM route planner.

OSRM (Open Source Routing Machine) is free software that plans car routes on
OpenStreetMap roads. Run your own with Texas data (docs/MAPS_AND_KEYS.md) and set

    RIDEGURU_OSRM_URL=http://127.0.0.1:5000

Without it, or if it doesn't answer within OSRM_TIMEOUT seconds, prices fall back
to the straight-line model in places_geo (and say so). The public demo server
https://router.project-osrm.org is fine for a few test lookups, never for riders.

Answers are cached by coordinates rounded to about 10 m, so asking for a quote
again or booking that quote doesn't ask OSRM twice.
"""
import json
import os
import threading
import urllib.request
from collections import OrderedDict
from math import ceil

OSRM_TIMEOUT = 2.5
CACHE_SIZE = 5000
START_MIN = 5          # getting going, same as the straight-line model
USER_AGENT = "RideGuru/1 (+https://github.com/kumarvvin/RideGuru)"

SHAPE_POINTS = 60     # at most this many points of the road line are kept for the map

_cache = OrderedDict()
_shapes = OrderedDict()   # same keys: [[lat, lon], ...] of the road route, for drawing
_lock = threading.Lock()


def osrm_url():
    """RIDEGURU_OSRM_URL, or the signed-in pilot's local OSRM port (AERO_PILOT_OSRM_PORT)."""
    url = (os.environ.get("RIDEGURU_OSRM_URL") or "").rstrip("/")
    port = os.environ.get("AERO_PILOT_OSRM_PORT")
    if not url and port and port.isdigit() and 1 <= int(port) <= 65535:
        url = f"http://127.0.0.1:{int(port)}"
    return url or None


def _get_json(url):
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=OSRM_TIMEOUT) as response:
        return json.loads(response.read().decode("utf-8"))


def _thin(coords):
    """Keep the ends and evenly spaced points between them; OSRM gives [lon, lat]."""
    if len(coords) > SHAPE_POINTS:
        step = (len(coords) - 1) / (SHAPE_POINTS - 1)
        coords = [coords[round(i * step)] for i in range(SHAPE_POINTS)]
    return [[round(lat, 5), round(lon, 5)] for lon, lat in coords]


def _key(base, a, b):
    return (base, round(a["lat"], 4), round(a["lon"], 4), round(b["lat"], 4), round(b["lon"], 4))


def shape(a, b):
    """The road line found by the last road() for these points, or None (straight-line estimate)."""
    base = osrm_url()
    if not base:
        return None
    with _lock:
        return _shapes.get(_key(base, a, b))


def road(a, b):
    """(miles10, minutes) by road, or None when no route planner is set up or it can't answer."""
    base = osrm_url()
    if not base:
        return None
    key = _key(base, a, b)
    with _lock:
        if key in _cache:
            _cache.move_to_end(key)
            return _cache[key]
    try:
        data = _get_json(f"{base}/route/v1/driving/{a['lon']},{a['lat']};{b['lon']},{b['lat']}"
                         "?overview=simplified&geometries=geojson&alternatives=false&steps=false")
        route = data["routes"][0] if data.get("code") == "Ok" and data.get("routes") else None
        if route is None:
            return None
        found = (max(1, ceil(route["distance"] / 1609.344 * 10)), START_MIN + ceil(route["duration"] / 60))
        coords = (route.get("geometry") or {}).get("coordinates") or []
        line = _thin([c for c in coords if isinstance(c, list) and len(c) == 2
                      and all(isinstance(v, (int, float)) for v in c)]) if len(coords) >= 2 else None
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        return None   # route planner down or odd answer: the caller uses the straight-line model
    with _lock:
        _cache[key] = found
        if line:
            _shapes[key] = line
        while len(_cache) > CACHE_SIZE:
            _shapes.pop(_cache.popitem(last=False)[0], None)
    return found
