# SPDX-License-Identifier: AGPL-3.0-only
"""Mapbox Vector Tiles (MVT v2) cut on request from the local dataset, cached in memory.

Layers: roads (class, name), water, park, airport (polygons), waterway, runway (lines), poi and
neighbourhood labels (points). Served same-origin at /map/tiles/{z}/{x}/{y}.mvt, so drawing the map
sends nothing to any other host.
"""
import threading
from collections import OrderedDict
from math import atan, exp, log, pi, radians, sinh, tan

try:
    import numpy as np
except ImportError:          # map features then answer MAP_RUNTIME_MISSING; the rest of the runtime is unaffected
    np = None

EXTENT = 4096
MIN_Z, MAX_Z = 8, 16
CACHE = 4096
TILE_CELL = 0.02
ROAD_CLASS = {1: "motorway", 2: "trunk", 3: "primary", 4: "secondary", 5: "tertiary", 6: "minor", 7: "minor",
              8: "minor", 9: "service"}
ROAD_MIN_Z = {1: 0, 2: 0, 3: 11, 4: 12, 5: 13, 6: 14, 7: 14, 8: 15, 9: 15}
SHAPE_LAYER = {1: "water", 2: "park", 3: "airport", 4: "waterway", 5: "runway", 6: "runway"}
SHAPE_POLY = {1, 2, 3}
POI_GROUPS = (("aeroway=", "airport"), ("amenity=hospital", "hospital"), ("amenity=university", "education"),
              ("amenity=college", "education"), ("tourism=museum", "culture"), ("tourism=attraction", "culture"),
              ("leisure=stadium", "stadium"), ("shop=mall", "shopping"), ("tourism=hotel", "hotel"),
              ("railway=station", "transit"), ("public_transport=station", "transit"), ("leisure=park", "park"))
PLACE_KINDS = {"place=suburb", "place=neighbourhood", "place=quarter", "place=town", "place=city", "place=village"}


def lonlat_to_tile(lon, lat, z):
    n = 2 ** z
    x = (lon + 180) / 360 * n
    y = (1 - log(tan(radians(lat)) + 1 / np.cos(radians(lat))) / pi) / 2 * n
    return x, y


def tile_bounds(z, x, y):
    n = 2 ** z
    def lat(t):
        return atan(sinh(pi * (1 - 2 * t / n))) * 180 / pi
    return x / n * 360 - 180, lat(y + 1), (x + 1) / n * 360 - 180, lat(y)        # w, s, e, n


# --- protobuf ------------------------------------------------------------------------------------------
def _varint(n):
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        out.append(b | (0x80 if n else 0))
        if not n:
            return bytes(out)


def _field(no, wire, payload):
    key = _varint((no << 3) | wire)
    return key + (_varint(payload) if wire == 0 else _varint(len(payload)) + payload)


def _zig(n):
    return (n << 1) ^ (n >> 63)


class _Layer:
    def __init__(self, name):
        self.name, self.features, self.keys, self.values = name, [], {}, {}

    def _tag(self, key, value):
        k = self.keys.setdefault(key, len(self.keys))
        v = self.values.setdefault(value, len(self.values))
        return [k, v]

    def add(self, kind, geometry, props):
        tags = []
        for key, value in props.items():
            if value not in (None, ""):
                tags += self._tag(key, value)
        body = _field(2, 2, b"".join(_varint(t) for t in tags)) if tags else b""
        body += _field(3, 0, kind) + _field(4, 2, b"".join(_varint(c) for c in geometry))
        self.features.append(body)

    def encode(self):
        out = _field(15, 0, 2) + _field(1, 2, self.name.encode())
        out += b"".join(_field(2, 2, f) for f in self.features)
        out += b"".join(_field(3, 2, k.encode()) for k in self.keys)
        for v in self.values:
            out += _field(4, 2, _field(7, 0, int(v)) if isinstance(v, bool) else _field(1, 2, str(v).encode()))
        return out + _field(5, 0, EXTENT)


def _commands(rings, polygon):
    cmds, cx, cy = [], 0, 0
    for ring in rings:
        if polygon and len(ring) > 1 and (ring[0] == ring[-1]).all():
            ring = ring[:-1]
        if len(ring) < (3 if polygon else 2):
            continue
        x0, y0 = int(ring[0][0]), int(ring[0][1])
        cmds += [(1 & 7) | (1 << 3), _zig(x0 - cx), _zig(y0 - cy)]
        cx, cy = x0, y0
        cmds.append((2 & 7) | ((len(ring) - 1) << 3))
        for x, y in ring[1:]:
            x, y = int(x), int(y)
            cmds += [_zig(x - cx), _zig(y - cy)]
            cx, cy = x, y
        if polygon:
            cmds.append((7 & 7) | (1 << 3))
    return cmds


class Tiles:
    def __init__(self, ds):
        self.ds = ds
        self._lock = threading.Lock()
        self._cache = OrderedDict()
        self._index = None
        self._min_z = None

    def _build_index(self):
        r, s = self.ds.roads, self.ds.shapes
        geom, off = np.asarray(r["geom"]), np.asarray(r["geom_off"])
        owner = np.repeat(np.arange(len(off) - 1), np.diff(off))
        keys = np.floor(geom[:, 0] / 1e6 / TILE_CELL).astype(np.int64) * 100000 + \
            np.floor(geom[:, 1] / 1e6 / TILE_CELL).astype(np.int64)
        roads = self._cells(keys, owner)
        coords = np.asarray(s["coords"])
        ring_off, ring_index = np.asarray(s["ring_off"]), np.asarray(s["ring_index"])
        point_ring = np.repeat(np.arange(len(ring_off) - 1), np.diff(ring_off))
        ring_shape = np.repeat(np.arange(len(ring_index) - 1), np.diff(ring_index))
        shape_bbox = []
        shapes = {}
        if len(coords):
            pshape = ring_shape[point_ring]
            lat, lon = coords[:, 0] / 1e6, coords[:, 1] / 1e6
            n = len(ring_index) - 1
            mins_lat = np.full(n, np.inf); maxs_lat = np.full(n, -np.inf)
            mins_lon = np.full(n, np.inf); maxs_lon = np.full(n, -np.inf)
            np.minimum.at(mins_lat, pshape, lat); np.maximum.at(maxs_lat, pshape, lat)
            np.minimum.at(mins_lon, pshape, lon); np.maximum.at(maxs_lon, pshape, lon)
            shape_bbox = np.stack([mins_lon, mins_lat, maxs_lon, maxs_lat], 1)
            for i, (w, so, e, no) in enumerate(shape_bbox):
                if not np.isfinite(w):
                    continue
                for cy in range(int(np.floor(so / TILE_CELL)), int(np.floor(no / TILE_CELL)) + 1):
                    for cx in range(int(np.floor(w / TILE_CELL)), int(np.floor(e / TILE_CELL)) + 1):
                        shapes.setdefault(cy * 100000 + cx, []).append(i)
        self._min_z = np.array([ROAD_MIN_Z.get(c, 14) for c in range(16)], np.int64)
        self._index = {"roads": roads, "shapes": shapes, "shape_bbox": shape_bbox, "pois": self._pois()}

    @staticmethod
    def _cells(keys, owner):
        pairs = np.unique(np.stack([keys, owner], 1), axis=0)
        split = np.flatnonzero(np.diff(pairs[:, 0])) + 1
        return {int(c[0, 0]): c[:, 1] for c in np.split(pairs, split)} if len(pairs) else {}

    def _pois(self):
        import gzip as gz
        rows = []
        try:
            with gz.open(self.ds.folder / "places.tsv.gz", "rt", encoding="utf-8") as f:
                for line in f:
                    p = line.rstrip("\n").split("\t")
                    if len(p) != 9 or p[1] != "PLACE":
                        continue
                    kind = p[2]
                    group = "place" if kind in PLACE_KINDS else next((g for k, g in POI_GROUPS if kind.startswith(k)),
                                                                      None)
                    if group:
                        rows.append((float(p[7]), float(p[8]), p[3], group))
        except OSError:
            pass
        return rows

    def tile(self, z, x, y):
        if not (MIN_Z <= z <= MAX_Z and 0 <= x < 2 ** z and 0 <= y < 2 ** z):
            return None
        w, so, e, n = tile_bounds(z, x, y)
        bw, bs, be, bn = self.ds.bbox
        if e < bw or w > be or n < bs or so > bn:
            return None                       # outside the dataset: no tile, not an empty one
        key = (z, x, y)
        with self._lock:
            if key in self._cache:
                self._cache.move_to_end(key)
                return self._cache[key]
            if self._index is None:
                self._build_index()
        data = self._render(z, x, y)
        with self._lock:
            self._cache[key] = data
            while len(self._cache) > CACHE:
                self._cache.popitem(last=False)
        return data

    def _project(self, latlon, z, x, y, grid=1):
        """(lat, lon) rows -> tile pixel ints on a `grid`-unit lattice, consecutive duplicates removed."""
        n = 2 ** z
        lat = np.radians(latlon[:, 0])
        px = ((latlon[:, 1] + 180) / 360 * n - x) * EXTENT
        py = ((1 - np.log(np.tan(lat) + 1 / np.cos(lat)) / pi) / 2 * n - y) * EXTENT
        pts = (np.stack([np.round(px / grid), np.round(py / grid)], 1) * grid).astype(np.int64)
        keep = np.ones(len(pts), bool)
        keep[1:] = np.any(np.diff(pts, axis=0) != 0, axis=1)
        return pts[keep]

    def _render(self, z, x, y):
        w, s, e, n = tile_bounds(z, x, y)
        pad = (e - w) * 0.05
        w, s, e, n = w - pad, s - pad, e + pad, n + pad
        cells = [cy * 100000 + cx for cy in range(int(np.floor(s / TILE_CELL)), int(np.floor(n / TILE_CELL)) + 1)
                 for cx in range(int(np.floor(w / TILE_CELL)), int(np.floor(e / TILE_CELL)) + 1)]
        idx, ds = self._index, self.ds
        r = ds.roads
        # A 4096-unit tile is drawn at 512 px: below z14, half a display pixel is the finest detail kept.
        grid = 1 if z >= 14 else 4
        min_span = (e - w) / 256 if z < 14 else 0      # polygons under two display pixels are not drawn
        layers = []
        # Polygons and lines first, so roads draw over them.
        shp = ds.shapes
        found = set()
        for c in cells:
            found.update(idx["shapes"].get(c, ()))
        by_layer = {}
        for i in sorted(found):
            k = int(shp["kind"][i])
            name = SHAPE_LAYER[k]
            if k in (4, 5, 6) and z < 12:                 # streams and runways once zoomed in
                continue
            bb = idx["shape_bbox"][i]
            if min_span and k in SHAPE_POLY and max(bb[2] - bb[0], bb[3] - bb[1]) < min_span:
                continue
            layer = by_layer.setdefault(name, _Layer(name))
            rings = []
            for ri in range(int(shp["ring_index"][i]), int(shp["ring_index"][i + 1])):
                a, b = int(shp["ring_off"][ri]), int(shp["ring_off"][ri + 1])
                pts = self._project(np.asarray(shp["coords"][a:b], np.float64) / 1e6, z, x, y, grid)
                if k in SHAPE_POLY:
                    if len(pts) < 4:
                        continue
                    area = np.sum(pts[:-1, 0] * pts[1:, 1] - pts[1:, 0] * pts[:-1, 1])
                    outer = bool(shp["ring_outer"][ri])
                    if (area > 0) != outer:          # MVT: exterior rings clockwise in tile space (positive area)
                        pts = pts[::-1]
                rings.append(pts)
            cmds = _commands(rings, k in SHAPE_POLY)
            if cmds:
                layer.add(3 if k in SHAPE_POLY else 2, cmds, {"name": ds.shape_names[i] if z >= 13 else None,
                                                              "kind": "taxiway" if k == 6 else None})
        layers += [by_layer[n_] for n_ in ("water", "park", "airport", "waterway", "runway") if n_ in by_layer]
        roads = _Layer("roads")
        found = set()
        for c in cells:
            hit = idx["roads"].get(c)
            if hit is not None:
                found.update(hit.tolist())
        found = np.array(sorted(found), np.int64)
        if len(found):
            base_all = np.asarray(r["edge_class"])[found] & 0x0F
            found = found[self._min_z[base_all] <= z]                     # classes shown at this zoom only
        for edge in found.tolist():
            code = int(r["edge_class"][edge])
            base = code & 0x0F
            pts = self._project(ds.edge_coords(edge), z, x, y, grid)
            if len(pts) < 2:
                continue
            roads.add(2, _commands([pts], False),
                      {"class": ROAD_CLASS.get(base, "minor"), "link": bool(code & 0x10) or None,
                       "oneway": bool(int(r["edge_oneway"][edge])) or None,
                       "name": ds.road_names[int(r["edge_name"][edge])] or None})
        layers.append(roads)
        labels = _Layer("labels")
        for lat, lon, name, group in idx["pois"]:
            if not (s <= lat <= n and w <= lon <= e):
                continue
            if group == "place" and z < 11 or group not in ("place", "airport") and z < 14 or group == "airport" and z < 10:
                continue
            pts = self._project(np.array([[lat, lon]]), z, x, y)
            labels.add(1, [(1 & 7) | (1 << 3), _zig(int(pts[0][0])), _zig(int(pts[0][1]))],
                       {"name": name, "group": group})
        layers.append(labels)
        return b"".join(_field(3, 2, layer.encode()) for layer in layers if layer.features)
