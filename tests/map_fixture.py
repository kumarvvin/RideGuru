# SPDX-License-Identifier: AGPL-3.0-only
"""A SYNTHETIC test road network for the #243 map pipeline, router and tiles. Not real streets.

Every way and place is tagged note=synthetic-test-fixture and named "Fixture ...". The coordinates
sit inside the Houston service box only so that service-area rules can be exercised; the runtime
reports this dataset's source as a test fixture, never as OpenStreetMap.

Layout:
- "Fixture Expressway" (motorway, two-way here) from the IAH test area to the Katy test area
- a 5 x 5 residential grid at each end, 300 m apart, with street addresses on the grid
- one one-way street, a park, a lake, a terminal and a neighbourhood label
"""
from pathlib import Path

IAH = (29.9902, -95.3368)
KATY = (29.7858, -95.8244)
STEP = 0.0027                        # about 300 m


def build(path):
    nodes, ways, nid, wid = [], [], [1], [1]

    def node(lat, lon, **tags):
        i = nid[0]
        nid[0] += 1
        nodes.append((i, lat, lon, tags))
        return i

    def way(refs, **tags):
        i = wid[0]
        wid[0] += 1
        ways.append((i, refs, {"note": "synthetic-test-fixture", **tags}))
        return i

    def grid(lat0, lon0, label):
        ids = [[node(lat0 + r * STEP, lon0 + c * STEP) for c in range(5)] for r in range(5)]
        for r in range(5):
            way(ids[r], highway="residential", name=f"Fixture {label} Street {r + 1}")
        for c in range(5):
            tags = {"highway": "residential", "name": f"Fixture {label} Avenue {c + 1}"}
            if c == 4:
                tags["oneway"] = "yes"                     # north-bound only
            way([ids[r][c] for r in range(5)], **tags)
        for r in range(5):
            for c in range(5):
                node(lat0 + r * STEP + 0.0002, lon0 + c * STEP + 0.0002, **{
                    "addr:housenumber": str(100 + 10 * c), "addr:street": f"Fixture {label} Street {r + 1}",
                    "addr:postcode": "77000", "note": "synthetic-test-fixture"})
        return ids

    a = grid(IAH[0] - 2 * STEP, IAH[1] - 2 * STEP, "North")
    b = grid(KATY[0] - 2 * STEP, KATY[1] - 2 * STEP, "West")
    # Expressway from the north grid's centre to the west grid's centre, in 40 straight steps.
    start, end = a[2][2], b[2][2]
    (la, lo), (lb, lob) = (IAH[0], IAH[1]), (KATY[0], KATY[1])
    mid = [node(la + (lb - la) * t / 40, lo + (lob - lo) * t / 40) for t in range(1, 40)]
    way([start, *mid, end], highway="motorway", oneway="no", name="Fixture Expressway", ref="FX 1")
    node(IAH[0] + 0.0005, IAH[1] + 0.0005, aeroway="terminal", name="Fixture Terminal A",
         note="synthetic-test-fixture")
    node(IAH[0] + 3 * STEP, IAH[1], place="neighbourhood", name="Fixture Heights", note="synthetic-test-fixture")

    def square(lat0, lon0, size, **tags):
        refs = [node(lat0, lon0), node(lat0, lon0 + size), node(lat0 + size, lon0 + size), node(lat0 + size, lon0)]
        way(refs + [refs[0]], **tags)

    square(IAH[0] + 0.02, IAH[1] + 0.02, 0.004, leisure="park", name="Fixture Park")
    square(IAH[0] - 0.03, IAH[1] + 0.02, 0.006, natural="water", name="Fixture Lake")
    out = ['<?xml version="1.0" encoding="UTF-8"?>', '<osm version="0.6" generator="rideguru-test-fixture">']
    esc = lambda v: str(v).replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;")
    for i, lat, lon, tags in nodes:
        attrs = f'id="{i}" lat="{lat:.7f}" lon="{lon:.7f}" version="1"'
        if tags:
            out.append(f"<node {attrs}>" + "".join(f'<tag k="{k}" v="{esc(v)}"/>' for k, v in tags.items()) + "</node>")
        else:
            out.append(f"<node {attrs}/>")
    for i, refs, tags in ways:
        out.append(f'<way id="{i}" version="1">' + "".join(f'<nd ref="{r}"/>' for r in refs) +
                   "".join(f'<tag k="{k}" v="{esc(v)}"/>' for k, v in tags.items()) + "</way>")
    out.append("</osm>")
    Path(path).write_text("\n".join(out))
    return path


def dataset(folder):
    """Build the fixture dataset into folder/data with the real pipeline; returns the manifest."""
    import sys
    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root / "scripts"))
    import build_houston_map
    osm = build(Path(folder) / "fixture.osm")
    return build_houston_map.build(osm, Path(folder) / "data", extract=False,
                                   source_name="SYNTHETIC TEST FIXTURE (not real streets)")
