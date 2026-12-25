# SPDX-License-Identifier: AGPL-3.0-only
"""Read a dataset folder written by scripts/build_houston_map.py and keep it loaded once per process."""
import json
import os
import threading
from array import array
from pathlib import Path

try:
    import numpy as np
except ImportError:          # map features then answer MAP_RUNTIME_MISSING; the rest of the runtime is unaffected
    np = None

FORMAT = 1
ROAD_FILES = ("node_lat", "node_lon", "edge_from", "edge_to", "edge_len", "edge_class", "edge_speed",
              "edge_oneway", "edge_name", "geom_off", "geom")
SHAPE_FILES = ("kind", "ring_index", "ring_off", "ring_outer", "coords")
CELL = 0.005                      # snapping grid, degrees (about 500 m)


class MapUnavailable(Exception):
    """The local map dataset is missing, unreadable or a different version."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


class Dataset:
    def __init__(self, folder):
        folder = Path(folder)
        try:
            manifest = json.loads((folder / "manifest.json").read_text())
        except (OSError, ValueError):
            raise MapUnavailable("MAP_DATA_MISSING") from None
        if manifest.get("format") != FORMAT or not isinstance(manifest.get("dataset_id"), str):
            raise MapUnavailable("MAP_DATA_VERSION")
        try:
            r = {k: np.load(folder / "roads" / f"{k}.npy", mmap_mode="r") for k in ROAD_FILES}
            s = {k: np.load(folder / "shapes" / f"{k}.npy", mmap_mode="r") for k in SHAPE_FILES}
            self.road_names = json.loads((folder / "roads" / "names.json").read_text())
            self.shape_names = json.loads((folder / "shapes" / "names.json").read_text())
        except (OSError, ValueError):
            raise MapUnavailable("MAP_DATA_INVALID") from None
        edges = len(r["edge_from"])
        if not edges or len(r["geom_off"]) != edges + 1 or int(r["geom_off"][-1]) != len(r["geom"]) or \
                any(len(r[k]) != edges for k in ("edge_to", "edge_len", "edge_class", "edge_speed", "edge_oneway",
                                                  "edge_name")) or len(r["node_lat"]) != len(r["node_lon"]):
            raise MapUnavailable("MAP_DATA_INVALID")
        self.folder, self.manifest, self.roads, self.shapes = folder, manifest, r, s
        self.id = manifest["dataset_id"]
        self.bbox = tuple(manifest["bbox"])
        self._lock = threading.Lock()
        self._graph = self._grid = self._pois = None

    # --- public facts ---------------------------------------------------------------------------------
    def describe(self):
        src = self.manifest["source"]
        return {"dataset_id": self.id, "source": src["name"], "osm_timestamp": src.get("osm_timestamp"),
                "license": src["license"], "attribution": src["attribution"], "bbox": list(self.bbox),
                "built_at": self.manifest.get("built_at")}

    def inside(self, lat, lon):
        w, s, e, n = self.bbox
        return w <= lon <= e and s <= lat <= n

    # --- road graph (built lazily, once) ----------------------------------------------------------------
    def graph(self):
        with self._lock:
            if self._graph is None:
                r = self.roads
                n = len(r["node_lat"])
                frm, to = np.asarray(r["edge_from"], np.int64), np.asarray(r["edge_to"], np.int64)
                both = np.asarray(r["edge_oneway"]) == 0
                ids = np.arange(len(frm))
                # Directed arcs: every edge forward; two-way edges also backward (stored as -1 - edge).
                tail = np.concatenate([frm, to[both]])
                head = np.concatenate([to, frm[both]])
                arc = np.concatenate([ids, -1 - ids[both]])
                order = np.argsort(tail, kind="stable")
                off = np.zeros(n + 1, np.int64)
                np.add.at(off, tail + 1, 1)
                off = np.cumsum(off)
                secs = np.asarray(r["edge_len"], np.float64) / (np.maximum(np.asarray(r["edge_speed"]), 5) / 3.6)
                self._graph = {
                    "off": array("q", off.tobytes()), "head": array("q", head[order].tobytes()),
                    "arc": array("q", arc[order].tobytes()), "secs": array("d", secs.tobytes()),
                    "lat": array("d", (np.asarray(r["node_lat"]) / 1e6).tobytes()),
                    "lon": array("d", (np.asarray(r["node_lon"]) / 1e6).tobytes()),
                    "vmax": float((np.asarray(r["edge_speed"]).max()) / 3.6),
                }
            return self._graph

    def grid(self):
        """Cell -> edge ids, for snapping a point to the nearest drivable road."""
        with self._lock:
            if self._grid is None:
                r = self.roads
                geom, off = np.asarray(r["geom"]), np.asarray(r["geom_off"])
                owner = np.repeat(np.arange(len(off) - 1), np.diff(off))
                cy = np.floor(geom[:, 0] / 1e6 / CELL).astype(np.int64)
                cx = np.floor(geom[:, 1] / 1e6 / CELL).astype(np.int64)
                keys = cy * 100000 + cx
                pairs = np.unique(np.stack([keys, owner], 1), axis=0)
                cells = {}
                split = np.flatnonzero(np.diff(pairs[:, 0])) + 1
                for chunk in np.split(pairs, split):
                    cells[int(chunk[0, 0])] = chunk[:, 1]
                self._grid = cells
            return self._grid

    def edge_coords(self, edge):
        r = self.roads
        a, b = int(r["geom_off"][edge]), int(r["geom_off"][edge + 1])
        return np.asarray(r["geom"][a:b], np.float64) / 1e6          # (lat, lon) rows


_current = {"folder": None, "dataset": None, "error": None}
_current_lock = threading.Lock()


def current():
    """The dataset at RIDEGURU_MAP_DATA_DIR, loaded once; raises MapUnavailable with a stable reason."""
    folder = os.environ.get("RIDEGURU_MAP_DATA_DIR", "").strip()
    if not folder:
        raise MapUnavailable("MAP_DATA_NOT_CONFIGURED")
    if np is None:
        raise MapUnavailable("MAP_RUNTIME_MISSING")
    with _current_lock:
        if _current["folder"] != folder:
            _current.update(folder=folder, dataset=None, error=None)
            try:
                _current["dataset"] = Dataset(folder)
            except MapUnavailable as exc:
                _current["error"] = exc.reason
        if _current["dataset"] is None:
            raise MapUnavailable(_current["error"] or "MAP_DATA_MISSING")
        return _current["dataset"]
