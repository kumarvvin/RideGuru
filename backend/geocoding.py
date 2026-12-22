# SPDX-License-Identifier: AGPL-3.0-only
"""Address search for the apps, answered by our server (GET /geo/api and /geo/reverse).

The apps used to call Photon directly from the phone or browser. Going through the
server keeps API keys off phones, lets us switch providers without an app release,
caches repeat searches, and stops riders' searches going straight to third parties.

Answers keep Photon's GeoJSON shape (features with properties housenumber, street,
name, city, state), whatever provider found them, so the apps didn't change much.

Providers, tried in RIDEGURU_GEOCODERS order (default "photon,nominatim"):

  photon     OpenStreetMap search-as-you-type (RIDEGURU_PHOTON_URL, default the public
             komoot server: fine for testing, self-host it for real traffic).
  nominatim  OpenStreetMap full-address search. Its public server allows at most one
             request a second and no search-as-you-type, so it is only asked when the
             rider typed a house number that the providers before it didn't find.
             RIDEGURU_NOMINATIM_URL to use your own.
  tomtom     TomTom Search (RIDEGURU_TOMTOM_KEY), commercial address data.
  here       HERE Geocoding & Search (RIDEGURU_HERE_KEY), commercial address data.

Keys come only from the environment (see docs/MAPS_AND_KEYS.md), never from the repo.
Commercial providers' answers are shown to riders and stored with rides: check that
the provider's terms allow that before turning it on.
"""
import json
import os
import re
import threading
import time
import urllib.parse
import urllib.request
from collections import OrderedDict

from .app import Problem

TIMEOUT = 4
USER_AGENT = "RideGuru/1 (+https://github.com/kumarvvin/RideGuru)"
# Greater Houston: searches are biased to (and Nominatim limited to) this box.
CENTER = (29.76, -95.37)
BOX = (-96.4, 29.0, -94.5, 30.5)   # west, south, east, north
LIMIT = 6
CACHE_SIZE = 4000
CACHE_SECONDS = 24 * 3600
NOMINATIM_GAP = 1.1        # seconds between calls to the public Nominatim server
CLIENT_BURST = 30          # searches per client per minute
STATE = {"Texas": "TX"}

_cache = OrderedDict()
_lock = threading.Lock()
_nominatim_lock = threading.Lock()
_nominatim_last = [0.0]
_clients = {}


def providers():
    names = [n.strip().lower() for n in (os.environ.get("RIDEGURU_GEOCODERS") or "photon,nominatim").split(",") if n.strip()]
    usable = []
    for n in names:
        if n == "tomtom" and not os.environ.get("RIDEGURU_TOMTOM_KEY"):
            continue
        if n == "here" and not os.environ.get("RIDEGURU_HERE_KEY"):
            continue
        if n in ("photon", "nominatim", "tomtom", "here"):
            usable.append(n)
    return usable or ["photon"]


def _get_json(url):
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
        return json.loads(response.read().decode("utf-8"))


def feature(lat, lon, *, housenumber=None, street=None, name=None, city=None, state=None, postcode=None, source, approximate=False):
    props = {k: v for k, v in dict(housenumber=housenumber, street=street, name=name, city=city,
                                     state=state, postcode=postcode, source=source, approximate=approximate).items() if v}
    return {"type": "Feature", "geometry": {"type": "Point", "coordinates": [round(float(lon), 6), round(float(lat), 6)]},
            "properties": props}


# ---------- providers ----------
def _photon(q=None, lat=None, lon=None):
    base = (os.environ.get("RIDEGURU_PHOTON_URL") or "https://photon.komoot.io").rstrip("/")
    if q is not None:
        params = {"q": q, "limit": LIMIT, "lat": CENTER[0], "lon": CENTER[1], "bbox": ",".join(map(str, BOX))}
        data = _get_json(f"{base}/api/?{urllib.parse.urlencode(params)}")
    else:
        data = _get_json(f"{base}/reverse?{urllib.parse.urlencode({'lat': lat, 'lon': lon})}")
    out = []
    for f in data.get("features") or []:
        p = f.get("properties") or {}
        flon, flat = f["geometry"]["coordinates"]
        out.append(feature(flat, flon, housenumber=p.get("housenumber"), street=p.get("street"),
                           name=None if p.get("name") == p.get("street") else p.get("name"),
                           city=p.get("city") or p.get("district") or p.get("county"),
                           state=STATE.get(p.get("state"), p.get("state")), postcode=p.get("postcode"), source="photon"))
    return out


def _nominatim(q=None, lat=None, lon=None):
    base = (os.environ.get("RIDEGURU_NOMINATIM_URL") or "https://nominatim.openstreetmap.org").rstrip("/")
    if "openstreetmap.org" in base:   # the public server's policy: one request a second
        with _nominatim_lock:
            wait = NOMINATIM_GAP - (time.monotonic() - _nominatim_last[0])
            if wait > 0:
                time.sleep(wait)
            _nominatim_last[0] = time.monotonic()
    if q is not None:
        params = {"q": q, "format": "geojson", "addressdetails": 1, "limit": LIMIT, "countrycodes": "us",
                  "viewbox": f"{BOX[0]},{BOX[3]},{BOX[2]},{BOX[1]}", "bounded": 1}
        data = _get_json(f"{base}/search?{urllib.parse.urlencode(params)}")
    else:
        data = _get_json(f"{base}/reverse?{urllib.parse.urlencode({'lat': lat, 'lon': lon, 'format': 'geojson', 'addressdetails': 1})}")
    out = []
    for f in data.get("features") or []:
        p, a = f.get("properties") or {}, (f.get("properties") or {}).get("address") or {}
        flon, flat = f["geometry"]["coordinates"]
        name = p.get("name") if p.get("name") and p.get("name") != a.get("road") else None
        out.append(feature(flat, flon, housenumber=a.get("house_number"), street=a.get("road"), name=name,
                           city=a.get("city") or a.get("town") or a.get("village") or a.get("hamlet") or a.get("county"),
                           state=STATE.get(a.get("state"), a.get("state")), postcode=a.get("postcode"), source="nominatim"))
    return out


def _tomtom(q=None, lat=None, lon=None):
    key = os.environ["RIDEGURU_TOMTOM_KEY"]
    if q is not None:
        params = {"key": key, "countrySet": "US", "lat": CENTER[0], "lon": CENTER[1], "radius": 120000,
                  "limit": LIMIT, "typeahead": "true"}
        data = _get_json(f"https://api.tomtom.com/search/2/search/{urllib.parse.quote(q, safe='')}.json?{urllib.parse.urlencode(params)}")
        rows = data.get("results") or []
    else:
        data = _get_json(f"https://api.tomtom.com/search/2/reverseGeocode/{lat},{lon}.json?{urllib.parse.urlencode({'key': key})}")
        rows = [dict(a, position=_latlon(a.get("position"))) for a in data.get("addresses") or []]
    out = []
    for r in rows:
        a, pos = r.get("address") or {}, r.get("position") or {}
        if "lat" not in pos:
            continue
        out.append(feature(pos["lat"], pos["lon"], housenumber=a.get("streetNumber"), street=a.get("streetName"),
                           name=(r.get("poi") or {}).get("name"), city=a.get("municipality"),
                           state=a.get("countrySubdivision"), postcode=a.get("postalCode"), source="tomtom"))
    return out


def _latlon(position):
    """TomTom reverse geocoding gives "lat,lon" as text."""
    if isinstance(position, str) and "," in position:
        lat, lon = position.split(",", 1)
        return {"lat": float(lat), "lon": float(lon)}
    return position or {}


def _here(q=None, lat=None, lon=None):
    key = os.environ["RIDEGURU_HERE_KEY"]
    if q is not None:
        params = {"q": q, "at": f"{CENTER[0]},{CENTER[1]}", "in": "countryCode:USA", "limit": LIMIT, "apiKey": key}
        data = _get_json(f"https://geocode.search.hereapi.com/v1/geocode?{urllib.parse.urlencode(params)}")
    else:
        data = _get_json(f"https://revgeocode.search.hereapi.com/v1/revgeocode?{urllib.parse.urlencode({'at': f'{lat},{lon}', 'apiKey': key})}")
    out = []
    for item in data.get("items") or []:
        a, pos = item.get("address") or {}, item.get("position") or {}
        if "lat" not in pos:
            continue
        name = item.get("title") if item.get("resultType") == "place" else None
        out.append(feature(pos["lat"], pos["lng"], housenumber=a.get("houseNumber"), street=a.get("street"), name=name,
                           city=a.get("city"), state=a.get("stateCode") or a.get("state"), postcode=a.get("postalCode"),
                           source="here"))
    return out


PROVIDERS = {"photon": _photon, "nominatim": _nominatim, "tomtom": _tomtom, "here": _here}


# ---------- search ----------
def _house_number(q):
    m = re.match(r"\s*(\d+[A-Za-z]?)\s+\S", q)
    return m.group(1).lower() if m else None


def _has_house(features, number):
    return any((f["properties"].get("housenumber") or "").lower() == number for f in features)


def _street_level(q, number, features):
    """Newer streets often have no house numbers in open map data. When the rider typed a
    number we didn't find but we did find their street, offer "<number> <street>" pinned
    on the street and marked approximate; the driver sees the number the rider typed."""
    words = set(re.findall(r"[a-z]+", q.lower()))
    for f in features:
        p = f["properties"]
        street = p.get("street") or (p.get("name") if not p.get("housenumber") else None)
        if p.get("housenumber") or not street:
            continue
        main = [w for w in re.findall(r"[a-z]+", street.lower()) if len(w) > 2]
        if main and main[0] in words:
            lon, lat = f["geometry"]["coordinates"]
            return feature(lat, lon, housenumber=number.upper(), street=street, city=p.get("city"), state=p.get("state"),
                           postcode=p.get("postcode"), source=p.get("source", "street"), approximate=True)
    return None


def _cached(key, compute):
    """compute() gives (value, complete). Only complete answers are kept, so a provider
    that was down for a moment isn't remembered as "nothing found" for a day."""
    now = time.monotonic()
    with _lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < CACHE_SECONDS:
            _cache.move_to_end(key)
            return hit[1]
    value, complete = compute()
    if not complete:
        return value
    with _lock:
        _cache[key] = (now, value)
        while len(_cache) > CACHE_SIZE:
            _cache.popitem(last=False)
    return value


def search(q):
    q = " ".join((q or "").split())[:120]
    if len(q) < 3:
        return {"type": "FeatureCollection", "features": []}
    def run():
        number, found, asked, errors, chain = _house_number(q), [], 0, 0, providers()
        for name in chain:
            # Nominatim only fills in a house number the providers before it missed.
            if name == "nominatim" and len(chain) > 1 and (not number or _has_house(found, number)):
                continue
            asked += 1
            try:
                got = PROVIDERS[name](q=q)
            except (OSError, ValueError, KeyError, TypeError, IndexError):
                errors += 1
                continue
            # An exact house match goes first.
            if number and _has_house(got, number):
                found = [f for f in got if (f["properties"].get("housenumber") or "").lower() == number] + found + \
                        [f for f in got if (f["properties"].get("housenumber") or "").lower() != number]
                break
            found += got
        if errors and errors == asked:
            raise Problem(502, "Address search is busy; try again in a moment.")
        seen, unique = set(), []
        for f in found:
            lon, lat = f["geometry"]["coordinates"]
            p = f["properties"]
            k = (round(lat, 4), round(lon, 4), p.get("housenumber"), p.get("name"))
            if k not in seen:
                seen.add(k)
                unique.append(f)
        if number and not _has_house(unique, number):
            near = _street_level(q, number, unique)
            if near:
                unique.insert(0, near)
        return {"type": "FeatureCollection", "features": unique[:LIMIT]}, errors == 0
    return _cached(("search", q.lower(), tuple(providers())), run)


def reverse(lat, lon):
    try:
        lat, lon = round(float(lat), 5), round(float(lon), 5)
    except (TypeError, ValueError):
        raise Problem(400, "lat and lon are needed")
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise Problem(400, "Invalid coordinates")
    def run():
        errors, chain = 0, providers()
        for name in chain:
            try:
                got = PROVIDERS[name](lat=lat, lon=lon)
            except (OSError, ValueError, KeyError, TypeError, IndexError):
                errors += 1
                continue
            if got:
                return {"type": "FeatureCollection", "features": got[:1]}, True
        if errors == len(chain):
            raise Problem(502, "Address search is busy; try again in a moment.")
        return {"type": "FeatureCollection", "features": []}, errors == 0
    return _cached(("reverse", round(lat, 4), round(lon, 4), tuple(providers())), run)


def allow(client):
    """A simple per-client limit, so one device can't use up the shared quota."""
    now = time.monotonic()
    with _lock:
        recent = [t for t in _clients.get(client, []) if now - t < 60]
        if len(recent) >= CLIENT_BURST:
            _clients[client] = recent
            return False
        recent.append(now)
        _clients[client] = recent
        if len(_clients) > 10000:
            _clients.clear()
    return True


def handle(path, client):
    """(status, body) for GET /geo/api/?q=... and /geo/reverse?lat=..&lon=.."""
    parsed = urllib.parse.urlsplit(path)
    args = {k: v[0] for k, v in urllib.parse.parse_qs(parsed.query).items()}
    if not allow(client):
        return 429, {"error": "Too many searches; wait a moment."}
    try:
        if parsed.path in ("/geo/api", "/geo/api/"):
            return 200, search(args.get("q", ""))
        if parsed.path == "/geo/reverse":
            return 200, reverse(args.get("lat"), args.get("lon"))
    except Problem as e:
        return e.status, {"error": e.message}
    return 404, {"error": "Not found"}
