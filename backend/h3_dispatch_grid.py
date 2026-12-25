# SPDX-License-Identifier: AGPL-3.0-only
"""Optional in-process synthetic H3 advisory; no dispatch decisions or storage.

Only trusted pre-dispatch snapshots may enter this module. Redis GEO and
PostgreSQL remain the discovery and booking authorities respectively.
"""
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from math import isfinite
import re

from backend.h3_candidates import CandidateIndex, Observation, FRESH, MAX_ROWS, RESOLUTION


FLAG = "RIDEGURU_H3_ENABLED"
COARSE_RESOLUTION = 7
MIN_GROUP = 3
MAX_WINDOW = timedelta(hours=1)
_SCOPE = re.compile(r"rg_test_[a-z0-9_]{1,40}")
_AUTO = object()


def _aware(value):
    return isinstance(value, datetime) and value.utcoffset() is not None


def _valid_coords(lat, lon):
    return (type(lat) in (int, float) and type(lon) in (int, float)
            and -90 <= lat <= 90 and -180 <= lon <= 180
            and isfinite(lat) and isfinite(lon))


@dataclass(frozen=True)
class DemandObservation:
    request: str
    scope: str
    lat: float
    lon: float
    requested_at: datetime
    source: str = "SIMULATOR"


@dataclass(frozen=True)
class CellCount:
    cell: str
    available_supply: int | None
    request_count: int | None


@dataclass(frozen=True)
class GridResult:
    status: str
    cells: tuple[CellCount, ...] = ()


class _CapacityExceeded(ValueError):
    pass


def _unique(rows, kind, key, scope):
    """Bound even invalid input; conflicting same-scope IDs never count."""
    unique = {}
    duplicates = set()
    for n, row in enumerate(rows, 1):
        if n > MAX_ROWS:
            raise _CapacityExceeded()
        if not isinstance(row, kind) or row.scope != scope:
            continue
        value = getattr(row, key)
        if not isinstance(value, str) or not 1 <= len(value) <= 128:
            continue
        if value in unique or value in duplicates:
            duplicates.add(value)
            unique.pop(value, None)
        else:
            unique[value] = row
    return unique


@dataclass(frozen=True)
class H3DispatchGrid:
    """Server startup choice, with optional adapter injection for local tests.

    Disabled methods return before importing H3 or consuming snapshots.
    No request-controlled flags, secondary Redis index, coordinates persisted
    or extra provider calls. The caller must keep the existing dispatcher.
    """
    enabled: bool
    _adapter: object = field(default=_AUTO, repr=False, compare=False)

    def __post_init__(self):
        if type(self.enabled) is not bool:
            raise ValueError("H3 startup flag must be boolean")

    @classmethod
    def from_env(cls, env):
        value = env.get(FLAG, "0")
        if value not in ("0", "1") or type(value) is not str:
            raise ValueError("Invalid RIDEGURU_H3_ENABLED: expected 0 or 1")
        return cls(value == "1")

    def _library(self):
        if self._adapter is not _AUTO:
            return self._adapter
        try:
            import h3
            return h3
        except Exception:
            # Optional dependency/ABI failure only, never policy exceptions.
            return None

    def proximity(self, observations, *, scope, now):
        """Optional exact-radius advisory snapshot, never a dispatch filter."""
        if not self.enabled:
            return None
        if not isinstance(scope, str) or not _SCOPE.fullmatch(scope):
            raise ValueError("Isolated synthetic scope required")
        return CandidateIndex(observations, scope=scope, now=now,
                              enabled=True, adapter=self._library())

    def aggregate(self, supply, demand, *, scope, now, window_start, window_end,
                  authorize_supply, authorize_request):
        """Supply as of now, demand during [window_start, window_end).

        IDs are used only for deduplication and current server authorization;
        returned rows contain only coarse cell/counts. Small supply and demand
        counts are independently suppressed, including zero. Not anonymity,
        not historical GPS, not available through an HTTP endpoint.
        """
        if not self.enabled:
            return GridResult("DISABLED")
        if (not isinstance(scope, str) or not _SCOPE.fullmatch(scope)
                or not all(_aware(t) for t in (now, window_start, window_end))
                or not now-MAX_WINDOW <= window_start < window_end <= now
                or not callable(authorize_supply) or not callable(authorize_request)):
            raise ValueError("Invalid trusted aggregate snapshot or window")
        adapter = self._library()
        if adapter is None:
            return GridResult("H3_UNAVAILABLE")
        try:
            drivers = _unique(supply, Observation, "driver", scope)
            requests = _unique(demand, DemandObservation, "request", scope)
        except _CapacityExceeded:
            return GridResult("CAPACITY_EXCEEDED")

        # Never catch failures in authoritative callbacks as H3 failures.
        points = []
        for key, row in drivers.items():
            if (row.source == "SIMULATOR" and row.available is True
                    and _aware(row.observed_at) and _aware(row.consent_until)
                    and row.observed_at <= now < row.observed_at+FRESH
                    and now < row.consent_until and _valid_coords(row.lat, row.lon)
                    and authorize_supply(key) is True):
                points.append((row.lat, row.lon, 0))
        for key, row in requests.items():
            if (row.source == "SIMULATOR" and _aware(row.requested_at)
                    and window_start <= row.requested_at < window_end
                    and _valid_coords(row.lat, row.lon)
                    and authorize_request(key) is True):
                points.append((row.lat, row.lon, 1))
        counts = {}
        try:
            for lat, lon, kind in points:
                fine = adapter.latlng_to_cell(lat, lon, RESOLUTION)
                if not adapter.is_valid_cell(fine) or adapter.get_resolution(fine) != RESOLUTION:
                    raise ValueError("Invalid H3 fine cell")
                parent = adapter.cell_to_parent(fine, COARSE_RESOLUTION)
                if (not isinstance(parent, str) or not adapter.is_valid_cell(parent)
                        or adapter.get_resolution(parent) != COARSE_RESOLUTION):
                    raise ValueError("Invalid H3 parent cell")
                counts.setdefault(parent, [0, 0])[kind] += 1
        except Exception:
            return GridResult("H3_ERROR")  # discard partial output entirely
        cells = tuple(CellCount(cell, n if n >= MIN_GROUP else None,
                                m if m >= MIN_GROUP else None)
                      for cell, (n, m) in sorted(counts.items())
                      if n >= MIN_GROUP or m >= MIN_GROUP)
        return GridResult("H3_OK", cells)
