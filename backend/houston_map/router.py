# SPDX-License-Identifier: AGPL-3.0-only
"""Shortest-time car route on the local OpenStreetMap road graph (A*), with honest bounds.

Times are modeled free-flow drive times from each road's class or posted maxspeed. There is no live
traffic, turn restriction or signal delay in them, and every answer says so. A point more than
SNAP_M from a drivable road, or a route the search cannot finish within its budget, is reported as
such: never a straight line passed off as a road.
"""
from heapq import heappop, heappush
from math import cos, radians, sqrt

try:
    import numpy as np
except ImportError:          # map features then answer MAP_RUNTIME_MISSING; the rest of the runtime is unaffected
    np = None

from .dataset import CELL

SNAP_M = 250.0
MAX_SETTLED = 1_500_000
MAX_POINTS = 1500
EARTH_M = 6371008.8
SOURCE = "LOCAL_OSM_ROUTER"
BASIS = "Modeled free-flow drive time from OpenStreetMap road classes and speed limits; no live traffic."


class RouteError(Exception):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def _metres(lat0):
    return radians(1) * EARTH_M, radians(1) * EARTH_M * cos(radians(lat0))


def snap(ds, lat, lon, max_m=SNAP_M):
    """(edge, fraction along edge, snapped lat, lon, distance m) for the nearest drivable road."""
    if not ds.inside(lat, lon):
        raise RouteError("OUTSIDE_MAP")
    grid = ds.grid()
    cy, cx = int(np.floor(lat / CELL)), int(np.floor(lon / CELL))
    candidates = set()
    ring = max(1, int(np.ceil(max_m / (CELL * 96000.0))))       # cells to cover max_m (a cell is >= ~480 m)
    for dy in range(-ring, ring + 1):
        for dx in range(-ring, ring + 1):
            found = grid.get((cy + dy) * 100000 + (cx + dx))
            if found is not None:
                candidates.update(int(e) for e in found)
    if not candidates:
        raise RouteError("NO_ROAD_NEARBY")
    my, mx = _metres(lat)
    best = None
    for edge in candidates:
        pts = ds.edge_coords(edge)
        y, x = (pts[:, 0] - lat) * my, (pts[:, 1] - lon) * mx
        ay, ax, by, bx = y[:-1], x[:-1], y[1:], x[1:]
        dy, dx = by - ay, bx - ax
        seg = dy * dy + dx * dx
        t = np.where(seg > 0, np.clip(-(ay * dy + ax * dx) / np.where(seg > 0, seg, 1), 0, 1), 0)
        py, px = ay + t * dy, ax + t * dx
        dist = np.sqrt(py * py + px * px)
        i = int(np.argmin(dist))
        if best is None or dist[i] < best[0]:
            lengths = np.sqrt(seg)
            along = float(lengths[:i].sum() + t[i] * lengths[i])
            total = float(lengths.sum()) or 1.0
            best = (float(dist[i]), edge, along / total, lat + py[i] / my, lon + px[i] / mx, i, float(t[i]))
    if best[0] > max_m:
        raise RouteError("NO_ROAD_NEARBY")
    d, edge, frac, slat, slon, seg_i, seg_t = best
    return {"edge": edge, "fraction": frac, "lat": slat, "lon": slon, "distance_m": d, "segment": seg_i,
            "segment_t": seg_t}


def _partial(ds, s, forward):
    """Geometry from the snapped point to the edge's end (forward) or start (backward), lat/lon rows."""
    pts = ds.edge_coords(s["edge"])
    here = np.array([[s["lat"], s["lon"]]])
    i = s["segment"]
    if forward:
        return np.vstack([here, pts[i + 1:]])
    return np.vstack([here, pts[:i + 1][::-1]])


def route(ds, a, b, snap_a=SNAP_M):
    """Car route from point a to b ({lat, lon}). Returns geometry [[lon, lat]...], metres, seconds.

    snap_a widens the search for a's road: only for a public service-area centre (an airport centre
    lies on the airfield), never for a passenger's own pin.
    """
    g = ds.graph()
    r = ds.roads
    sa, sb = snap(ds, a["lat"], a["lon"], snap_a), snap(ds, b["lat"], b["lon"])
    ea, eb = sa["edge"], sb["edge"]
    la, lb = float(r["edge_len"][ea]), float(r["edge_len"][eb])
    secs = g["secs"]
    two_a, two_b = int(r["edge_oneway"][ea]) == 0, int(r["edge_oneway"][eb]) == 0
    # Same edge, in the allowed direction: no graph search.
    if ea == eb and (sb["fraction"] >= sa["fraction"] or two_a):
        pts = ds.edge_coords(ea)
        lo, hi = sorted((sa, sb), key=lambda s: (s["segment"], s["segment_t"]))
        middle = pts[lo["segment"] + 1:hi["segment"] + 1]
        geom = np.vstack([[[lo["lat"], lo["lon"]]], middle, [[hi["lat"], hi["lon"]]]])
        if lo is sb:
            geom = geom[::-1]
        metres = abs(sb["fraction"] - sa["fraction"]) * la
        return _result(geom, metres, metres / la * secs[ea] if la else 0.0)
    frm, to = int(r["edge_from"][ea]), int(r["edge_to"][ea])
    starts = [(to, (1 - sa["fraction"]) * secs[ea], (1 - sa["fraction"]) * la, True)]
    if two_a:
        starts.append((frm, sa["fraction"] * secs[ea], sa["fraction"] * la, False))
    bf, bt = int(r["edge_from"][eb]), int(r["edge_to"][eb])
    goals = {bf: (sb["fraction"] * secs[eb], sb["fraction"] * lb, True)}           # enter at start, go forward
    if two_b:
        goals.setdefault(bt, ((1 - sb["fraction"]) * secs[eb], (1 - sb["fraction"]) * lb, False))
        if goals[bt][0] > (1 - sb["fraction"]) * secs[eb]:
            goals[bt] = ((1 - sb["fraction"]) * secs[eb], (1 - sb["fraction"]) * lb, False)
    lat, lon, off, head, arc = g["lat"], g["lon"], g["off"], g["head"], g["arc"]
    tlat, tlon = b["lat"], b["lon"]
    my, mx = _metres(tlat)
    vmax = g["vmax"]

    def h(n):
        dy, dx = (lat[n] - tlat) * my, (lon[n] - tlon) * mx
        return sqrt(dy * dy + dx * dx) / vmax

    best, prev, heap = {}, {}, []
    for node, cost, _, fwd in starts:
        if cost < best.get(node, float("inf")):
            best[node] = cost
            prev[node] = (None, fwd)
            heappush(heap, (cost + h(node), cost, node))
    settled, done = 0, None
    finish = float("inf")
    while heap:
        f, cost, u = heappop(heap)
        if cost > best.get(u, float("inf")):
            continue
        if f >= finish:
            break
        settled += 1
        if settled > MAX_SETTLED:
            raise RouteError("ROUTE_SEARCH_LIMIT")
        goal = goals.get(u)
        if goal is not None and cost + goal[0] < finish:
            finish, done = cost + goal[0], u
        for k in range(off[u], off[u + 1]):
            a_ = arc[k]
            e = a_ if a_ >= 0 else -1 - a_
            v = head[k]
            nc = cost + secs[e]
            if nc < best.get(v, float("inf")):
                best[v] = nc
                prev[v] = (a_, u)
                heappush(heap, (nc + h(v), nc, v))
    if done is None:
        raise RouteError("NO_ROUTE")
    # Rebuild: arcs from the start node to `done`.
    arcs, node = [], done
    while True:
        step = prev[node]
        if step[0] is None:
            start_forward = step[1]
            break
        arcs.append(step[0])
        node = step[1]
    arcs.reverse()
    parts = [_partial(ds, sa, start_forward)]
    metres = sa_len = (1 - sa["fraction"]) * la if start_forward else sa["fraction"] * la
    for a_ in arcs:
        e = a_ if a_ >= 0 else -1 - a_
        pts = ds.edge_coords(e)
        parts.append(pts if a_ >= 0 else pts[::-1])
        metres += float(r["edge_len"][e])
    goal_secs, goal_m, goal_forward = goals[done]
    tail = _partial(ds, sb, not goal_forward)[::-1]
    parts.append(tail)
    metres += goal_m
    del sa_len
    return _result(np.vstack(parts), metres, finish)


def _result(geom, metres, seconds):
    keep = np.ones(len(geom), bool)
    keep[1:] = np.any(np.diff(geom, axis=0) != 0, axis=1)
    geom = geom[keep]
    if len(geom) > MAX_POINTS:
        idx = np.unique(np.concatenate([np.linspace(0, len(geom) - 1, MAX_POINTS).round().astype(int)]))
        geom = geom[idx]
    return {"geometry": [[round(float(p[1]), 5), round(float(p[0]), 5)] for p in geom],
            "distance_m": round(metres), "duration_s": round(seconds), "source": SOURCE, "basis": BASIS}
