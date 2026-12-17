# SPDX-License-Identifier: AGPL-3.0-only
"""Bounded optional OSRM matrix and H3 zone metadata, synthetic centres only.

Never send ride identifiers, booking times, exact addresses or GPS to a route service.
An OSRM table is routing evidence, not actual traffic or dispatch authorization.
"""
from dataclasses import dataclass
from decimal import Decimal, ROUND_CEILING
import json
from threading import Lock
from time import monotonic
from urllib.error import URLError
from urllib.request import Request, build_opener, ProxyHandler

from .local_routing import POINTS, NoRedirect


@dataclass(frozen=True)
class Matrix:
    source: str
    legs: dict
    notice: str

    def leg(self, origin, destination):
        return self.legs.get((origin, destination))


def modeled(configured=False):
    return Matrix("MODELED_CORRIDOR_FALLBACK" if configured else "MODELED_CORRIDOR", {},
                  "Local OSRM unavailable; modeled corridor estimates only." if configured
                  else "Modeled corridor estimates only; local OSRM not configured.")


def fetch_matrix(port, opener=None):
    if port is None:
        return modeled()
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("Invalid loopback OSRM port")
    zones = tuple(POINTS)
    coordinates = ";".join(f"{POINTS[z][1]:.6f},{POINTS[z][0]:.6f}" for z in zones)
    url = f"http://127.0.0.1:{port}/table/v1/driving/{coordinates}?annotations=duration,distance"
    # No redirects, environment proxies, external destinations or caller-provided coordinates.
    opener = opener or build_opener(NoRedirect(), ProxyHandler({}))
    try:
        with opener.open(Request(url, headers={"Accept": "application/json"}), timeout=3) as res:
            raw = res.read(131073)
        if len(raw) > 131072:
            raise ValueError("Matrix too large")
        obj = json.loads(raw)
        if not isinstance(obj, dict) or obj.get("code") != "Ok":
            raise ValueError("Invalid matrix status")
        distances, durations = obj["distances"], obj["durations"]
        n = len(zones)
        if any(not isinstance(grid, list) or len(grid) != n or
               any(not isinstance(row, list) or len(row) != n for row in grid)
               for grid in (distances, durations)):
            raise ValueError("Invalid matrix dimensions")
        def convert(value, limit, divisor):
            if type(value) not in (int, float):
                raise ValueError("Invalid numeric matrix value")
            d = Decimal(str(value))
            if not d.is_finite() or not 0 <= d <= limit:
                raise ValueError("Invalid matrix value")
            return int((d / divisor).to_integral_value(rounding=ROUND_CEILING))
        legs = {}
        for i, origin in enumerate(zones):
            for j, dest in enumerate(zones):
                distance, duration = distances[i][j], durations[i][j]
                if distance is None and duration is None:
                    if i == j:raise ValueError("Missing diagonal")
                    continue  # explicitly unreachable, not an invented route
                m = convert(distance, 1_000_000, Decimal("160.9344"))
                t = convert(duration, 86_400, Decimal(60))
                if i == j:
                    if m or t:raise ValueError("Unexpected diagonal")
                elif not m or not t:
                    raise ValueError("Zero travel between distinct zones")
                legs[(origin, dest)] = (m, t)
        return Matrix("OSRM_LOCAL_MATRIX", legs,
                      "Road estimates between illustrative zone centres; no live traffic or exact pickup.")
    except (URLError, OSError, ValueError, KeyError, IndexError, TypeError, ArithmeticError):
        return modeled(configured=True)


class MatrixCache:
    """One bounded fixed-centre network request per cache window, never inside a DB transaction."""
    def __init__(self, port, clock=monotonic, fetch=fetch_matrix):
        self.port, self.clock, self.fetch = port, clock, fetch
        self._lock, self._data, self._until = Lock(), None, 0
    def get(self):
        with self._lock:
            if self._data is None or self.clock() >= self._until:
                self._data = self.fetch(self.port)
                self._until = self.clock() + (120 if self._data.source == "OSRM_LOCAL_MATRIX" else 30)
            return self._data


def zone_index(airport, destination, dropoffs, adapter=None):
    """Uber H3 coarse zone indexing for analysis, never a distance/safety gate."""
    if adapter is None:
        try:
            import h3 as adapter
        except ImportError:
            return {"source": "H3_UNAVAILABLE", "resolution": 7, "zones": {}}
    try:
        names = sorted({airport, destination, *dropoffs})
        cells = {name: adapter.latlng_to_cell(*POINTS[name], 7) for name in names}
        if any(not adapter.is_valid_cell(cell) for cell in cells.values()):
            raise ValueError("Unexpected H3 cell")
        return {"source":"H3", "resolution":7, "zones":cells}
    except (AttributeError, KeyError, TypeError, ValueError, RuntimeError):
        return {"source":"H3_UNAVAILABLE", "resolution":7, "zones":{}}
