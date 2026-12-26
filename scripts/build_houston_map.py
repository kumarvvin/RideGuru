# SPDX-License-Identifier: AGPL-3.0-only
"""Build RideGuru's local Houston map dataset from an OpenStreetMap extract (#243).

    python3 scripts/build_houston_map.py --pbf /path/texas-latest.osm.pbf --out /var/lib/rideguru/map

Input: any OSM extract that covers the service area (Geofabrik's Texas extract is the documented one).
It is cut to the Houston service box with osmium-tool first (`apt-get install osmium-tool`), then read
with pyosmium (`pip install -r requirements-mapdata.txt`). Nothing is downloaded by this script.

Output, one folder (RIDEGURU_MAP_DATA_DIR for the runtime):
  manifest.json      source file, its sha256 and OSM timestamp, licence (ODbL 1.0), bbox, counts, dataset_id
  roads/*.npy        drivable road graph: junction nodes, directed-capable edges, edge geometry, names
  shapes/*.npy       water, parks, airports (polygons) and waterways, runways (lines) for the map tiles
  places.tsv.gz      named places and street addresses, loaded into PostgreSQL by load_houston_places.py

The data is © OpenStreetMap contributors, available under the Open Database Licence (ODbL 1.0).
The map shows that attribution; this repository does not commit the data.
"""
import argparse
import gzip
import hashlib
import io
import json
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

# Service box: every RideGuru area centre is within it, with margin (Galveston to Cypress, Katy to Baytown).
BBOX = (-96.10, 29.20, -94.70, 30.30)          # west, south, east, north
FORMAT = 1

# Road classes: (code, free-flow km/h). Links run at 60% of their road. Service roads only when public.
CLASSES = {"motorway": (1, 105), "trunk": (2, 90), "primary": (3, 70), "secondary": (4, 60), "tertiary": (5, 50),
           "unclassified": (6, 45), "residential": (7, 40), "living_street": (8, 15), "service": (9, 20)}
LINK = 0x10
NO_SERVICE = {"parking_aisle", "driveway", "drive-through", "emergency_access"}
NO_ACCESS = {"no", "private", "customers", "delivery", "agricultural", "forestry", "destination_private"}
SHAPE_KINDS = {"water": 1, "park": 2, "airport": 3, "waterway": 4, "runway": 5, "taxiway": 6}
POI_KEYS = ("aeroway", "amenity", "tourism", "leisure", "shop", "office", "healthcare", "public_transport",
            "railway", "building", "place", "man_made", "historic")
POI_AEROWAY = {"terminal", "aerodrome"}


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def clean(text, limit=120):
    text = " ".join(str(text or "").split())
    return "".join(c for c in text if c.isprintable() and c not in "\t\r\n")[:limit]


def speed(tags, base):
    raw = tags.get("maxspeed", "")
    try:
        value = float(raw.split()[0])
        if "mph" in raw:
            value *= 1.609
        if 5 <= value <= 140:
            return value
    except (ValueError, IndexError):
        pass
    return base


def collect(path):
    import osmium

    class Handler(osmium.SimpleHandler):
        def __init__(self):
            super().__init__()
            self.ways, self.use = [], {}
            self.shapes, self.places = [], []

        def place(self, tags, lat, lon, osm):
            name = clean(tags.get("name"))
            number, street = clean(tags.get("addr:housenumber"), 20), clean(tags.get("addr:street"), 80)
            kind = None
            for key in POI_KEYS:
                value = tags.get(key)
                if value and value != "no":
                    kind = f"{key}={clean(value, 40)}"
                    break
            if kind and kind.startswith("aeroway=") and tags.get("aeroway") not in POI_AEROWAY:
                kind = None                      # runways, gates and taxiways are drawn, not searched
            if name and kind:
                self.places.append((osm, "PLACE", kind, name, number, street, clean(tags.get("addr:postcode"), 10),
                                    round(lat, 6), round(lon, 6)))
            elif number and street:
                self.places.append((osm, "ADDRESS", "address", "", number, street,
                                    clean(tags.get("addr:postcode"), 10), round(lat, 6), round(lon, 6)))

        def node(self, n):
            if len(n.tags) and n.location.valid():
                self.place(n.tags, n.location.lat, n.location.lon, f"n{n.id}")

        def way(self, w):
            tags = w.tags
            highway = tags.get("highway", "")
            base = highway.removesuffix("_link")
            if base in CLASSES and tags.get("area") != "yes":
                if tags.get("access") in NO_ACCESS or tags.get("motor_vehicle") in NO_ACCESS:
                    return
                # Unnamed service roads stay: airport terminal curbs and pickup loops are usually unnamed.
                # Driveways, parking aisles, drive-throughs and emergency lanes never carry a ride.
                if base == "service" and tags.get("service") in NO_SERVICE:
                    return
                try:
                    nodes = [(n.ref, n.location.lat, n.location.lon) for n in w.nodes]
                except osmium.InvalidLocationError:
                    return
                if len(nodes) < 2:
                    return
                code, kph = CLASSES[base]
                link = highway.endswith("_link")
                oneway = tags.get("oneway", "")
                direction = 1 if oneway in ("yes", "true", "1") or base == "motorway" or \
                    (tags.get("junction") == "roundabout" and oneway != "no") else -1 if oneway == "-1" else 0
                if direction == -1:
                    nodes.reverse()
                    direction = 1
                name = clean(tags.get("name") or tags.get("ref"), 80)
                self.ways.append((nodes, code | (LINK if link else 0), speed(tags, kph) * (.6 if link else 1),
                                  direction, name))
                for ref, _, _ in nodes:
                    self.use[ref] = self.use.get(ref, 0) + 1
                self.use[nodes[0][0]] = self.use.get(nodes[0][0], 0) + 1
                self.use[nodes[-1][0]] = self.use.get(nodes[-1][0], 0) + 1
                return
            line = {"river": "waterway", "stream": "waterway", "canal": "waterway"}.get(tags.get("waterway"))
            line = line or {"runway": "runway", "taxiway": "taxiway"}.get(tags.get("aeroway"))
            if line and not w.is_closed():
                try:
                    coords = [(n.location.lon, n.location.lat) for n in w.nodes]
                except osmium.InvalidLocationError:
                    return
                self.shapes.append((SHAPE_KINDS[line], [(coords, True)], clean(tags.get("name"), 80)))

        def area(self, a):
            tags = a.tags
            kind = None
            if tags.get("natural") == "water" or tags.get("waterway") == "riverbank" or \
                    tags.get("landuse") in ("reservoir", "basin"):
                kind = "water"
            elif tags.get("leisure") in ("park", "nature_reserve", "golf_course", "garden") or \
                    tags.get("landuse") in ("recreation_ground", "forest") or tags.get("boundary") == "national_park":
                kind = "park"
            elif tags.get("aeroway") == "aerodrome":
                kind = "airport"
            try:
                rings = []
                for outer in a.outer_rings():
                    rings.append(([(n.lon, n.lat) for n in outer], True))
                    for inner in a.inner_rings(outer):
                        rings.append(([(n.lon, n.lat) for n in inner], False))
            except Exception:
                return
            if not rings or not rings[0][0]:
                return
            if kind:
                self.shapes.append((SHAPE_KINDS[kind], rings, clean(tags.get("name"), 80)))
            if a.from_way() and (tags.get("name") or tags.get("addr:housenumber")):
                ring = rings[0][0]
                lon = sum(p[0] for p in ring) / len(ring)
                lat = sum(p[1] for p in ring) / len(ring)
                self.place(tags, lat, lon, f"w{a.orig_id()}")

    handler = Handler()
    handler.apply_file(str(path), locations=True, idx="flex_mem")
    return handler


def graph(ways, use):
    """Split ways at shared nodes into edges between junctions."""
    junction, lat, lon = {}, [], []

    def node(ref, y, x):
        if ref not in junction:
            junction[ref] = len(lat)
            lat.append(round(y * 1e6))
            lon.append(round(x * 1e6))
        return junction[ref]

    e_from, e_to, e_len, e_class, e_speed, e_oneway, e_name, g_off, coords = [], [], [], [], [], [], [], [0], []
    names, name_ids = [""], {"": 0}
    for nodes, code, kph, oneway, name in ways:
        start = 0
        for i in range(1, len(nodes)):
            if i == len(nodes) - 1 or use.get(nodes[i][0], 0) > 1:
                part = nodes[start:i + 1]
                if len(part) >= 2 and part[0][0] != part[-1][0]:
                    pts = np.array([(p[1], p[2]) for p in part])
                    y, x = np.radians(pts[:, 0]), np.radians(pts[:, 1])
                    h = np.sin(np.diff(y) / 2) ** 2 + np.cos(y[:-1]) * np.cos(y[1:]) * np.sin(np.diff(x) / 2) ** 2
                    length = float((2 * 6371008.8 * np.arcsin(np.sqrt(h))).sum())
                    e_from.append(node(*part[0]))
                    e_to.append(node(*part[-1]))
                    e_len.append(length)
                    e_class.append(code)
                    e_speed.append(round(kph))
                    e_oneway.append(oneway)
                    if name not in name_ids:
                        name_ids[name] = len(names)
                        names.append(name)
                    e_name.append(name_ids[name])
                    coords.extend((round(p[1] * 1e6), round(p[2] * 1e6)) for p in part)
                    g_off.append(len(coords))
                start = i
    return {
        "node_lat": np.array(lat, np.int32), "node_lon": np.array(lon, np.int32),
        "edge_from": np.array(e_from, np.int32), "edge_to": np.array(e_to, np.int32),
        "edge_len": np.array(e_len, np.float32), "edge_class": np.array(e_class, np.uint8),
        "edge_speed": np.array(e_speed, np.uint8), "edge_oneway": np.array(e_oneway, np.uint8),
        "edge_name": np.array(e_name, np.int32), "geom_off": np.array(g_off, np.int64),
        "geom": np.array(coords, np.int32).reshape(-1, 2),
    }, names


def shapes(items):
    kind, off, ring_off, outer, coords, names = [], [0], [0], [], [], []
    for k, rings, name in items:
        kind.append(k)
        names.append(name)
        for ring, is_outer in rings:
            coords.extend((round(y * 1e6), round(x * 1e6)) for x, y in ring)
            ring_off.append(len(coords))
            outer.append(is_outer)
        off.append(len(ring_off) - 1)
    return {"kind": np.array(kind, np.uint8), "ring_index": np.array(off, np.int64),
            "ring_off": np.array(ring_off, np.int64), "ring_outer": np.array(outer, np.bool_),
            "coords": np.array(coords, np.int32).reshape(-1, 2)}, names


def osm_timestamp(path):
    try:
        import osmium
        header = osmium.io.Reader(str(path), osmium.osm.osm_entity_bits.NOTHING).header()
        stamp = header.get("osmosis_replication_timestamp") or header.get("timestamp")
        return stamp or None
    except Exception:
        return None


def build(pbf, out, bbox=BBOX, extract=True, source_name=None):
    pbf, out = Path(pbf), Path(out)
    with tempfile.TemporaryDirectory() as tmp:
        cut = pbf
        if extract:
            cut = Path(tmp) / "houston.osm.pbf"
            subprocess.run(["osmium", "extract", "-b", ",".join(map(str, bbox)), "--strategy", "complete_ways",
                            "-o", str(cut), str(pbf)], check=True)
        data = collect(cut)
    roads, names = graph(data.ways, data.use)
    shape_arrays, shape_names = shapes(data.shapes)
    stage = out.with_name(out.name + ".building")
    if stage.exists():
        shutil.rmtree(stage)
    (stage / "roads").mkdir(parents=True)
    (stage / "shapes").mkdir()
    for key, value in roads.items():
        np.save(stage / "roads" / f"{key}.npy", value)
    (stage / "roads" / "names.json").write_text(json.dumps(names, ensure_ascii=False))
    for key, value in shape_arrays.items():
        np.save(stage / "shapes" / f"{key}.npy", value)
    (stage / "shapes" / "names.json").write_text(json.dumps(shape_names, ensure_ascii=False))
    lo, la = bbox[0] * 1e6, bbox[1] * 1e6
    hi, ha = bbox[2] * 1e6, bbox[3] * 1e6
    places = sorted({p for p in data.places if lo <= p[8] * 1e6 <= hi and la <= p[7] * 1e6 <= ha})
    # A fixed gzip header (no file name or time), so the same extract always builds the same bytes and
    # the same dataset_id (#250 reproducible packaging).
    with open(stage / "places.tsv.gz", "wb") as raw, \
            gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as gz, \
            io.TextIOWrapper(gz, encoding="utf-8") as f:
        for p in places:
            f.write("\t".join(str(v) for v in p) + "\n")
    digest = hashlib.sha256()
    for file in sorted(stage.rglob("*")):
        if file.is_file():
            digest.update(file.relative_to(stage).as_posix().encode())
            digest.update(sha256(file).encode())
    manifest = {
        "format": FORMAT, "dataset_id": digest.hexdigest()[:32],
        "source": {"name": source_name or "OpenStreetMap", "file": pbf.name, "sha256": sha256(pbf),
                   "osm_timestamp": osm_timestamp(pbf), "license": "ODbL-1.0",
                   "attribution": "© OpenStreetMap contributors"},
        "bbox": list(bbox), "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "counts": {"nodes": int(len(roads["node_lat"])), "edges": int(len(roads["edge_from"])),
                   "shapes": int(len(shape_arrays["kind"])), "places": len(places),
                   "addresses": sum(1 for p in places if p[1] == "ADDRESS")},
    }
    (stage / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False))
    if out.exists():
        shutil.rmtree(out)
    stage.rename(out)
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--pbf", required=True, help="OSM extract (.osm.pbf or .osm) covering the service area")
    parser.add_argument("--out", required=True, help="dataset folder to create (replaced atomically)")
    parser.add_argument("--no-extract", action="store_true", help="input is already cut to the service box")
    args = parser.parse_args()
    if not args.no_extract and not shutil.which("osmium"):
        sys.exit("osmium-tool is required to cut the extract (apt-get install osmium-tool), or pass --no-extract")
    manifest = build(args.pbf, args.out, extract=not args.no_extract)
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
