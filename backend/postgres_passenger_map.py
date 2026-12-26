# SPDX-License-Identifier: AGPL-3.0-only
"""#243 map-first passenger journey on the protected PostgreSQL + Redis runtime.

Search, routes and tiles come from the local OpenStreetMap dataset (backend/houston_map). Nearby cars
are anonymous per-service-area counts from bounded Redis GEO reads, each driver re-authorized
against current PostgreSQL eligibility (the same predicate as discovery). Dispatch, offers, holds,
payment and every existing transaction are unchanged: an exact place only refines a ride whose
service areas were already set through the existing commands.

Fail closed: without the dataset, search, routing and the map answer UNAVAILABLE with a reason,
and booking by service area still works. Nothing here calls another host.
"""
import gzip
import hashlib
import json
import re
import unicodedata
from math import asin, cos, radians, sin, sqrt

from .houston_map import MapUnavailable, current
from .houston_map import router
from .local_routing import POINTS
from .postgres_pilot_accounts import _digest, _principal
from .postgres_reservations import PostgresReservations, ReservationError, bounded, identifier
from .redis_geo_presence import RedisGeoPresence

AIRPORT_RADIUS_M = {"IAH": 4800, "HOU": 3200}       # the same service rules as places_geo (#86)
SERVICE_RADIUS_M = 32000
AREA_SNAP_M = 4000                                    # an airport's area centre is on the airfield
AREA_RADIUS_M = 1500                                  # drivers publish their service-area centre
NEARBY_RADIUS_M = 30000                               # dispatch's discovery radius
MIN_TRIP_M = 500
SEARCH_LIMIT = 8
MAX_COUNT = 64
LABEL_MAX = 160
SHORT = {"street": "st", "avenue": "ave", "boulevard": "blvd", "drive": "dr", "road": "rd", "lane": "ln",
         "court": "ct", "parkway": "pkwy", "freeway": "fwy", "highway": "hwy", "place": "pl", "circle": "cir",
         "north": "n", "south": "s", "east": "e", "west": "w", "saint": "st", "expressway": "expy",
         "terrace": "ter", "trail": "trl", "square": "sq"}
NEARBY_NOTE = ("Online, verified cars by service area. Positions are the area, never a car's location; "
               "who receives your request depends on dispatch rules.")
CATEGORY = {"aeroway": "Airport", "amenity": "Place", "shop": "Shop", "tourism": "Attraction", "leisure": "Leisure",
            "office": "Office", "healthcare": "Health", "public_transport": "Transit", "railway": "Transit",
            "building": "Building", "place": "Neighbourhood", "man_made": "Landmark", "historic": "Landmark"}


def metres(a, b):
    (la1, lo1), (la2, lo2) = a, b
    x, y, p, q = map(radians, (la1, lo1, la2, lo2))
    h = sin((p - x) / 2) ** 2 + cos(x) * cos(p) * sin((q - y) / 2) ** 2
    return 2 * 6371008.8 * asin(sqrt(h))


def normalize(text):
    text = unicodedata.normalize("NFKD", str(text)).encode("ascii", "ignore").decode().lower()
    words = re.findall(r"[a-z0-9]+", text)
    return [SHORT.get(w, w) for w in words]


def area_of(lat, lon):
    """The service area a point belongs to, or None outside the service area."""
    for airport, radius in AIRPORT_RADIUS_M.items():
        if metres((lat, lon), POINTS[airport]) <= radius:
            return airport
    zones = [z for z in POINTS if z not in AIRPORT_RADIUS_M]
    nearest = min(zones, key=lambda z: metres((lat, lon), POINTS[z]))
    return nearest if metres((lat, lon), POINTS[nearest]) <= SERVICE_RADIUS_M else None


def point(value, label=False):
    if type(value) is not dict or set(value) - {"lat", "lon", "label"} or not {"lat", "lon"} <= set(value) or \
            (label and "label" not in value):
        raise ReservationError("INVALID_POINT")
    lat, lon = value["lat"], value["lon"]
    if type(lat) not in (int, float) or type(lon) not in (int, float) or not (29.0 <= lat <= 30.5) or \
            not (-96.3 <= lon <= -94.5):
        raise ReservationError("OUTSIDE_SERVICE_AREA")
    out = {"lat": round(float(lat), 6), "lon": round(float(lon), 6)}
    if "label" in value:
        text = value["label"]
        if type(text) is not str or not 1 <= len(text.strip()) <= LABEL_MAX or any(ord(c) < 32 for c in text):
            raise ReservationError("INVALID_POINT")
        out["label"] = " ".join(text.split())
    return out


def _label(row):
    _, precision, category, name, number, street, postcode, lat, lon = row
    address = " ".join(x for x in (number, street) if x)
    if precision == "ADDRESS":
        return address, ("Street address" + (f" · {postcode}" if postcode else ""))
    group = CATEGORY.get(category.split("=", 1)[0], "Place")
    return name, " · ".join(x for x in (group, address) if x)


def load_places(db, ds):
    """Load the dataset's gazetteer into PostgreSQL once and make it the active dataset."""
    with db.transaction() as cur:
        cur.execute("SELECT active FROM geo_dataset WHERE id=%s", (ds.id,))
        row = cur.fetchone()
        if row and row[0]:
            return False
        cur.execute("UPDATE geo_dataset SET active=false WHERE active")
        if row is None:
            src = ds.manifest["source"]
            cur.execute("""INSERT INTO geo_dataset(id,source,license,osm_timestamp,places)
                           VALUES (%s,%s,%s,%s,0)""", (ds.id, src["name"][:120], src["license"][:40],
                                                      (src.get("osm_timestamp") or None)))
            count = 0
            with gzip.open(ds.folder / "places.tsv.gz", "rt", encoding="utf-8") as f, \
                    cur.copy("COPY geo_place (dataset_id,id,osm_ref,precision,category,name,housenumber,street,"
                             "postcode,lat,lon,search) FROM STDIN") as places:
                tokens = []
                for line in f:
                    p = line.rstrip("\n").split("\t")
                    if len(p) != 9:
                        continue
                    osm, precision, category, name, number, street, postcode, lat, lon = p
                    words = normalize(" ".join((name, number, street, postcode)))
                    search = " " + " ".join(words) + " "
                    if not 3 <= len(search) <= 260 or not re.fullmatch(r"[nw][0-9]{1,15}", osm):
                        continue
                    if not (29.0 <= float(lat) <= 30.5 and -96.3 <= float(lon) <= -94.5):
                        continue
                    count += 1
                    places.write_row((ds.id, count, osm, precision, category[:90], name, number, street, postcode,
                                      float(lat), float(lon), search))
                    tokens.extend((t, count) for t in set(words) if len(t) <= 40)
            with cur.copy("COPY geo_place_token (dataset_id,token,place_id) FROM STDIN") as out:
                for token, place in tokens:
                    out.write_row((ds.id, token, place))
            cur.execute("UPDATE geo_dataset SET places=%s WHERE id=%s", (count, ds.id))
        cur.execute("UPDATE geo_dataset SET active=true WHERE id=%s", (ds.id,))
        return True


class PostgresPassengerMap:
    def __init__(self, connect, schema, presence):
        self._db = PostgresReservations(connect, schema)
        if not isinstance(presence, RedisGeoPresence) or presence.scope != self._db.schema:
            raise ValueError("Matching isolated Redis namespace required")
        self._geo = presence

    # --- helpers ------------------------------------------------------------------------------------
    def _role(self, cur, token, *roles):
        _, role, actor = _principal(cur, _digest(token))
        if role not in roles:
            raise ReservationError("FORBIDDEN")
        return role, actor

    @staticmethod
    def _dataset():
        try:
            return current(), None
        except MapUnavailable as exc:
            return None, exc.reason

    def _active(self, cur, ds):
        cur.execute("SELECT id FROM geo_dataset WHERE active")
        row = cur.fetchone()
        if ds is None or row is None:
            return None, "SEARCH_DATA_NOT_LOADED" if ds is not None else None
        if row[0] != ds.id:
            return None, "SEARCH_DATA_VERSION"
        return row[0], None

    def _route(self, ds, a, b, snap_a=router.SNAP_M):
        if ds is None:
            return None
        try:
            return router.route(ds, a, b, snap_a=snap_a)
        except router.RouteError as exc:
            return {"unavailable": exc.reason}

    # --- actions ------------------------------------------------------------------------------------
    def status(self, token):
        ds, reason = self._dataset()
        with self._db.transaction() as cur:
            self._role(cur, token, "passenger", "driver")
            active, search_reason = self._active(cur, ds)
        if ds is None:
            return {"available": False, "reason": reason, "search": False, "routing": False,
                    "areas": self._areas(), "synthetic": True}
        return {"available": True, **ds.describe(), "search": active is not None,
                "search_reason": search_reason, "routing": True, "areas": self._areas(),
                "tiles": "/map/tiles/{z}/{x}/{y}.mvt", "glyphs": "/map/fonts/{fontstack}/{range}.pbf",
                "synthetic_actors": True}

    @staticmethod
    def _areas():
        return [{"area": k, "lat": v[0], "lon": v[1], "airport": k in AIRPORT_RADIUS_M} for k, v in POINTS.items()]

    def search(self, token, q, near):
        words = normalize(q)
        if not words or len(" ".join(words)) < 3:
            raise ReservationError("QUERY_TOO_SHORT")
        words = words[:6]
        ds, reason = self._dataset()
        with self._db.transaction() as cur:
            self._role(cur, token, "passenger")
            active, search_reason = self._active(cur, ds)
            if active is None:
                return {"available": False, "reason": reason or search_reason, "results": [], "synthetic": True}
            anchor = max(words, key=lambda w: (len(w), not w.isdigit()))
            near = near or {"lat": POINTS["Downtown"][0], "lon": POINTS["Downtown"][1]}
            numeric = words[0].isdigit()
            cur.execute("""SELECT p.osm_ref,p.precision,p.category,p.name,p.housenumber,p.street,p.postcode,p.lat,p.lon
                           FROM geo_place p WHERE p.dataset_id=%s AND p.id IN (
                               SELECT place_id FROM geo_place_token WHERE dataset_id=%s AND token LIKE %s
                               LIMIT 5000)
                             AND p.search LIKE ALL(%s)
                           ORDER BY (p.precision='ADDRESS') <> %s,
                                    -- a place whose name starts with the words typed comes before one that only
                                    -- mentions them ("Hotel near ... Airport"), then the nearest
                                    p.search NOT LIKE %s,
                                    (p.lat-%s)^2 + ((p.lon-%s)*0.87)^2, length(p.name), p.id
                           LIMIT %s""",
                        (active, active, anchor.replace("%", "") + "%", [f"% {w}%" for w in words], numeric,
                         " " + " ".join(w.replace("%", "") for w in words) + "%",
                         near["lat"], near["lon"], SEARCH_LIMIT))
            rows = cur.fetchall()
        results = []
        for row in rows:
            title, detail = _label(row)
            lat, lon = float(row[7]), float(row[8])
            results.append({"ref": row[0], "title": title, "detail": detail, "precision": row[1],
                            "lat": lat, "lon": lon, "area": area_of(lat, lon)})
        return {"available": True, "results": results, "dataset_id": active, "source": "OpenStreetMap",
                "synthetic": True}

    def reverse(self, token, where):
        ds, reason = self._dataset()
        with self._db.transaction() as cur:
            self._role(cur, token, "passenger")
            active, _ = self._active(cur, ds)
            row = None
            if active is not None:
                d = 0.0015
                cur.execute("""SELECT osm_ref,precision,category,name,housenumber,street,postcode,lat,lon
                               FROM geo_place WHERE dataset_id=%s AND lat BETWEEN %s AND %s AND lon BETWEEN %s AND %s
                               ORDER BY (lat-%s)^2 + ((lon-%s)*0.87)^2 LIMIT 1""",
                            (active, where["lat"] - d, where["lat"] + d, where["lon"] - d, where["lon"] + d,
                             where["lat"], where["lon"]))
                row = cur.fetchone()
        area = area_of(where["lat"], where["lon"])
        if row is not None and metres((where["lat"], where["lon"]), (row[7], row[8])) <= 120:
            title, detail = _label(row)
            return {"title": title, "detail": "Near " + detail if detail else "Pinned location", "area": area,
                    "precision": "NEAR_" + row[1], "synthetic": True}
        street = None
        if ds is not None:
            try:
                s = router.snap(ds, where["lat"], where["lon"])
                street = ds.road_names[int(ds.roads["edge_name"][s["edge"]])] or None
            except router.RouteError:
                pass
        title = f"Pinned location near {street}" if street else "Pinned location"
        return {"title": title, "detail": f"{where['lat']:.5f}, {where['lon']:.5f}", "area": area,
                "precision": "PIN", "available": ds is not None, "reason": reason, "synthetic": True}

    def _authority(self, cur, seats):
        cur.execute("""SELECT p.driver_id,p.epoch FROM driver_discovery p JOIN driver d ON d.id=p.driver_id
                    WHERE p.online_until>clock_timestamp() AND p.consent_until>clock_timestamp()
                    AND d.eligible AND d.available_from<=clock_timestamp() AND d.available_until>clock_timestamp()
                    AND d.verified_until>clock_timestamp() AND d.seat_capacity>=%s
                    AND driver_dispatch_blocked(d.id,NULL::uuid) IS FALSE
                    AND EXISTS (SELECT 1 FROM pilot_principal x WHERE x.driver_id=d.id AND x.role='driver'
                                AND NOT x.disabled)
                    AND EXISTS (SELECT 1 FROM synthetic_vehicle v WHERE v.driver_id=d.id AND v.ready
                                AND v.verified_until>clock_timestamp() AND v.seat_capacity>=%s
                                AND driver_dispatch_blocked(d.id,v.id) IS FALSE)
                    AND NOT EXISTS (SELECT 1 FROM reservation h WHERE h.driver_id=d.id AND h.status='HELD_TEST')
                    AND NOT EXISTS (SELECT 1 FROM active_driver_trip a WHERE a.driver_id=d.id)
                    ORDER BY p.driver_id LIMIT 10001""", (seats, seats))
        rows = cur.fetchall()
        return None if len(rows) > 10000 else {str(d): v for d, v in rows}

    def nearby(self, token, where, seats):
        with self._db.transaction() as cur:
            self._role(cur, token, "passenger")
            authority = self._authority(cur, seats)
        # Redis only after the PostgreSQL transaction has closed (as discovery does).
        if authority is None:
            return {"available": False, "reason": "AUTHORITY_CAPACITY", "areas": [], "total": 0, "synthetic": True}
        areas, total, degraded = [], 0, False
        for area, (lat, lon) in POINTS.items():
            if metres((where["lat"], where["lon"]), (lat, lon)) > NEARBY_RADIUS_M:
                continue
            found = self._geo.nearby(lat=lat, lon=lon, radius_m=AREA_RADIUS_M, limit=MAX_COUNT,
                                     authorize=lambda driver, epoch: authority.get(driver) == epoch)
            if found.source != "REDIS_GEO":
                degraded = True
                continue
            count = len(found.leases)
            if count:
                areas.append({"area": area, "lat": lat, "lon": lon, "count": count,
                              "more": bool(found.truncated)})
                total += count
        ds, _ = self._dataset()
        eta = None
        if areas and ds is not None:
            best = None
            for a in sorted(areas, key=lambda a: metres((where["lat"], where["lon"]), (a["lat"], a["lon"])))[:3]:
                r = self._route(ds, {"lat": a["lat"], "lon": a["lon"]}, where, snap_a=AREA_SNAP_M)
                if r and "duration_s" in r and (best is None or r["duration_s"] < best["duration_s"]):
                    best = {**r, "from_area": a["area"]}
            if best:
                low = max(1, round(best["duration_s"] / 60))
                eta = {"minutes_low": low, "minutes_high": low + 5, "from_area": best["from_area"],
                       "basis": "From the centre of that car's service area; " + router.BASIS}
        return {"available": not degraded or bool(areas), "degraded": degraded, "areas": areas, "total": total,
                "eta": eta, "note": NEARBY_NOTE, "synthetic": True}

    def quote(self, token, pickup, dropoff, seats):
        pa, da = area_of(pickup["lat"], pickup["lon"]), area_of(dropoff["lat"], dropoff["lon"])
        if pa is None or da is None:
            raise ReservationError("OUTSIDE_SERVICE_AREA")
        if metres((pickup["lat"], pickup["lon"]), (dropoff["lat"], dropoff["lon"])) < MIN_TRIP_M:
            raise ReservationError("TRIP_TOO_SHORT")
        with self._db.transaction() as cur:
            self._role(cur, token, "passenger")
        ds, reason = self._dataset()
        route = self._route(ds, pickup, dropoff) if ds else {"unavailable": reason}
        cars = self.nearby(token, pickup, seats)
        return {"pickup_area": pa, "dropoff_area": da, "route": route, "nearby": cars,
                "pricing": "Drivers send their own fare offers for this trip; you choose one or none. "
                           "No surge, discount or platform fee is added in this test runtime.",
                "synthetic": True}

    def set_places(self, token, ride, version, pickup, dropoff):
        ride, version = identifier(ride), bounded(version, 1, 2**63 - 1)
        pa, da = area_of(pickup["lat"], pickup["lon"]), area_of(dropoff["lat"], dropoff["lon"])
        if pa is None or da is None:
            raise ReservationError("OUTSIDE_SERVICE_AREA")
        ds, reason = self._dataset()
        if ds is None:
            raise ReservationError("MAP_UNAVAILABLE")
        route = self._route(ds, pickup, dropoff)
        ok = route is not None and "distance_m" in route
        digest = hashlib.sha256(json.dumps(route["geometry"]).encode()).hexdigest() if ok else None
        values = (ride, version, ds.id, pickup["lat"], pickup["lon"], pickup["label"], pa, dropoff["lat"],
                  dropoff["lon"], dropoff["label"], da, "LOCAL_OSM_ROUTER" if ok else "UNAVAILABLE",
                  max(1, route["distance_m"]) if ok else None, max(1, route["duration_s"]) if ok else None, digest)
        try:
            with self._db.transaction() as cur:
                _, actor = self._role(cur, token, "passenger")
                cur.execute("SELECT rider_id FROM ride WHERE id=%s FOR SHARE", (ride,))
                owner = cur.fetchone()
                if owner is None or str(owner[0]) != actor:
                    raise ReservationError("NOT_FOUND")
                cur.execute("SELECT active FROM geo_dataset WHERE id=%s", (ds.id,))
                if not (cur.fetchone() or (False,))[0]:
                    raise ReservationError("MAP_UNAVAILABLE")
                cur.execute("""SELECT ride_version,pickup_lat,pickup_lon,pickup_label,dropoff_lat,dropoff_lon,
                               dropoff_label FROM ride_place WHERE ride_id=%s""", (ride,))
                prior = cur.fetchone()
                if prior is not None:
                    same = prior == (version, pickup["lat"], pickup["lon"], pickup["label"], dropoff["lat"],
                                     dropoff["lon"], dropoff["label"])
                    if not same:
                        raise ReservationError("PLACES_IMMUTABLE")
                else:
                    cur.execute("""INSERT INTO ride_place (ride_id,ride_version,dataset_id,pickup_lat,pickup_lon,
                                   pickup_label,pickup_area,dropoff_lat,dropoff_lon,dropoff_label,dropoff_area,
                                   route_source,distance_m,duration_s,route_sha256)
                                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""", values)
        except ReservationError:
            raise
        except Exception as exc:
            if getattr(exc, "sqlstate", None) == "RG001":
                # Not an uninvited request of this version, or a point outside the ride's own areas.
                raise ReservationError("PLACES_UNAVAILABLE") from None
            raise
        return {"ride_id": ride, "pickup_area": pa, "dropoff_area": da, "route": route, "synthetic": True}

    def ride_route(self, token, ride):
        """Exact places and road route of one ride, only for whom and when each is allowed."""
        ride = identifier(ride)
        with self._db.transaction() as cur:
            role, actor = self._role(cur, token, "passenger", "driver")
            cur.execute("""SELECT r.status,r.rider_id,p.pickup_lat,p.pickup_lon,p.pickup_label,p.pickup_area,
                                  p.dropoff_lat,p.dropoff_lon,p.dropoff_label,p.dropoff_area,p.route_source,
                                  p.distance_m,p.duration_s,p.dataset_id,
                                  (SELECT h.driver_id FROM reservation h JOIN synthetic_assignment_snapshot a
                                     ON a.reservation_id=h.id WHERE h.ride_id=r.id AND h.status='HELD_TEST')
                           FROM ride r LEFT JOIN ride_place p ON p.ride_id=r.id WHERE r.id=%s FOR SHARE OF r""", (ride,))
            row = cur.fetchone()
        if row is None:
            raise ReservationError("NOT_FOUND")
        status, rider = row[0], str(row[1])
        pickup = {"lat": row[2], "lon": row[3], "label": row[4], "area": row[5]}
        dropoff = {"lat": row[6], "lon": row[7], "label": row[8], "area": row[9]}
        if role == "passenger":
            if rider != actor:
                raise ReservationError("NOT_FOUND")
            show_pickup = show_dropoff = True
        else:
            if row[14] is None or str(row[14]) != actor:
                raise ReservationError("NOT_FOUND")
            show_pickup = status in ("ASSIGNED_TEST", "ARRIVED_TEST")
            show_dropoff = status == "IN_PROGRESS_TEST"
        if row[13] is None:          # booked by service area only: nothing exact to show
            return {"ride_id": ride, "status": status, "places": False, "pickup": None, "dropoff": None,
                    "route": None, "recorded": None, "synthetic": True}
        ds, reason = self._dataset()
        route = None
        if show_pickup and show_dropoff and ds is not None and ds.id == row[13]:
            route = self._route(ds, pickup, dropoff)
        elif ds is None:
            route = {"unavailable": reason}
        return {"ride_id": ride, "status": status, "places": True, "pickup": pickup if show_pickup else None,
                "dropoff": dropoff if show_dropoff else None, "route": route,
                "recorded": {"source": row[10], "distance_m": row[11], "duration_s": row[12]}
                if role == "passenger" else None, "synthetic": True}
