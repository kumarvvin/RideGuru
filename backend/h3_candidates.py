# SPDX-License-Identifier: AGPL-3.0-only
"""Opt-in, read-only synthetic proximity index (not dispatch or an authorization API).

Build from a trusted, scoped availability snapshot, never assigned-trip telemetry.
A match is only a candidate within a defined spherical radius, not a road ETA or
a promise of a ride. Existing dispatch stays authoritative and unchanged.
"""
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from datetime import datetime, timedelta
from math import cos, isfinite, radians, sin, sqrt
from typing import Callable, Iterable

EARTH_RADIUS_M = 6_371_008.8
RESOLUTION = 8
FRESH = timedelta(seconds=60)
MAX_ROWS = 10_000
MAX_RADIUS_M = 100_000
_AUTO = object()


@dataclass(frozen=True)
class Observation:
    driver: str
    scope: str
    lat: float
    lon: float
    observed_at: datetime
    consent_until: datetime
    available: bool
    source: str = "SIMULATOR"


@dataclass(frozen=True)
class Result:
    drivers: tuple[str, ...]
    source: str
    examined: int


@dataclass(frozen=True)
class _Point:
    driver: str
    xyz: tuple[float, float, float]
    observed_at: datetime
    consent_until: datetime


@dataclass(frozen=True)
class _Bucket:
    low: tuple[float, float, float]
    high: tuple[float, float, float]
    points: tuple[_Point, ...]


def _aware(value):
    return isinstance(value, datetime) and value.utcoffset() is not None


def _finite(value, low, high):
    return type(value) in (int, float) and low <= value <= high and isfinite(value)


def _vector(lat, lon):
    if not (_finite(lat, -90, 90) and _finite(lon, -180, 180)):
        raise ValueError("Invalid synthetic coordinates")
    a, b = radians(lat), radians(lon)
    return cos(a) * cos(b), cos(a) * sin(b), sin(a)


def _fresh(point, now):
    return point.observed_at <= now < point.observed_at + FRESH and now < point.consent_until


def _distance2(a, b):
    x, y, z = a[0]-b[0], a[1]-b[1], a[2]-b[2]
    return x*x + y*y + z*z


def _box_distance2(box, xyz):
    # Minimum possible squared Euclidean chord distance to this occupied cell's
    # *actual points'* bounding box. No assumption about H3 edge width, pentagons,
    # poles, or grids crossing the antimeridian. A cell can be skipped only when
    # this lower bound exceeds the radius; adjacent cells are considered too.
    total = 0.0
    for i, q in enumerate(xyz):
        gap = max(box.low[i]-q, q-box.high[i], 0.0)
        total += gap*gap
    return total


class CandidateIndex:
    """Immutable, bounded, short-lived snapshot for internal analytical queries.

    `scope` and records come from authenticated server-side selection, not UI.
    `authorize` (mandatory at query time) must check current consent, scope and
    existing ride-specific authorization/eligibility/availability/business rules.
    It may reject stale or revoked observations. Exceptions abort the query.
    Incomplete snapshots or missing locations must NOT narrow real dispatch;
    callers continue using the existing dispatcher. No state is written here.
    """

    def __init__(self, observations: Iterable[Observation], *, scope: str,
                 now: datetime, enabled: bool = False, adapter=_AUTO):
        if not isinstance(scope, str) or not scope or not _aware(now):
            raise ValueError("Trusted scope and aware snapshot time required")
        if type(enabled) is not bool:
            raise ValueError("Boolean opt-in required")
        self._scope = scope
        self._built_at = now
        by_driver = {}
        duplicates = set()
        for count, row in enumerate(observations, 1):
            if count > MAX_ROWS:
                # No silent truncation: use current dispatcher, not partial results.
                raise ValueError("Synthetic candidate snapshot too large")
            if not isinstance(row, Observation) or row.scope != scope:
                continue
            if not isinstance(row.driver, str) or not row.driver or len(row.driver) > 128:
                continue
            if row.driver in by_driver or row.driver in duplicates:
                duplicates.add(row.driver)
                by_driver.pop(row.driver, None)
                continue
            # Record every ID, even when invalid, so conflicting duplicates are
            # never allowed to hide an unavailable or revoked observation.
            by_driver[row.driver] = None
            if (row.source != "SIMULATOR" or row.available is not True or
                not _aware(row.observed_at) or not _aware(row.consent_until)):
                continue
            try:
                xyz = _vector(row.lat, row.lon)
                point = _Point(row.driver, xyz, row.observed_at, row.consent_until)
                if _fresh(point, now):
                    by_driver[row.driver] = (point, row.lat, row.lon)
            except (TypeError, ValueError, OverflowError):
                continue
        rows = tuple(item for item in by_driver.values() if item is not None)
        self._points = tuple(item[0] for item in rows)
        self._buckets = ()
        self._axes = ()
        self._source = "LINEAR_DISABLED"
        if not enabled:
            return
        if adapter is _AUTO:
            try:
                import h3 as adapter
            except ImportError:
                adapter = None
        if adapter is None:
            self._source = "LINEAR_UNAVAILABLE"
            return
        try:
            groups = {}
            for point, lat, lon in rows:
                cell = adapter.latlng_to_cell(lat, lon, RESOLUTION)
                if not adapter.is_valid_cell(cell) or adapter.get_resolution(cell) != RESOLUTION:
                    raise ValueError("Invalid H3 cell")
                groups.setdefault(cell, []).append(point)
            self._buckets = tuple(
                _Bucket(tuple(min(p.xyz[i] for p in group) for i in range(3)),
                        tuple(max(p.xyz[i] for p in group) for i in range(3)),
                        tuple(group))
                for group in groups.values())
            # Axis interval index over the occupied-cell boxes. For any intersecting
            # box, min must be within [query-r-max_span, query+r] on every axis.
            # Pick the narrowest interval before the exact conservative box test.
            axes = []
            for i in range(3):
                ordered = tuple(sorted(self._buckets, key=lambda box: box.low[i]))
                minimum = tuple(box.low[i] for box in ordered)
                span = max((box.high[i]-box.low[i] for box in ordered), default=0.0)
                axes.append((ordered, minimum, span))
            self._axes = tuple(axes)
            self._source = "H3"
        except Exception:
            # Optional external library boundary only. Discard any partial index.
            # Never swallow authorization failures or bypass a policy check.
            self._buckets = ()
            self._axes = ()
            self._source = "LINEAR_INDEX_ERROR"

    def query(self, *, scope: str, lat: float, lon: float, radius_m: float,
              now: datetime, authorize: Callable[[str], bool],
              baseline: bool = False) -> Result:
        if scope != self._scope:
            raise PermissionError("Candidate scope mismatch")
        if not _aware(now) or now < self._built_at:
            raise ValueError("Invalid query time")
        if now >= self._built_at + FRESH:
            raise ValueError("Snapshot expired; rebuild or use existing dispatcher")
        if not callable(authorize) or type(baseline) is not bool:
            raise ValueError("Current server-side authorization required")
        if not _finite(radius_m, 1, MAX_RADIUS_M):
            raise ValueError("Invalid proximity radius")
        xyz = _vector(lat, lon)
        # Great-circle radius mapped monotonically to unit-sphere chord distance.
        # Both index and baseline apply the same exact spherical filter/tolerance.
        limit = (2*sin(radius_m/(2*EARTH_RADIUS_M)))**2
        limit += max(1e-18, limit*1e-12)
        if self._source == "H3" and not baseline:
            chord = sqrt(limit)
            ranges = []
            for i, (ordered, minimum, span) in enumerate(self._axes):
                # Tiny outward widening only affects candidate boxes, not exact match.
                lo = bisect_left(minimum, xyz[i]-chord-span-1e-14)
                hi = bisect_right(minimum, xyz[i]+chord+1e-14)
                ranges.append((hi-lo, i, lo, hi))
            _, axis, lo, hi = min(ranges)
            points = (p for box in self._axes[axis][0][lo:hi]
                      if _box_distance2(box, xyz) <= limit for p in box.points)
            source = "H3"
        else:
            points = iter(self._points)
            source = "LINEAR_BASELINE" if baseline else self._source
        found = []
        examined = 0
        for point in points:
            examined += 1
            if (_distance2(point.xyz, xyz) <= limit and _fresh(point, now)
                and authorize(point.driver) is True):
                found.append(point.driver)
        return Result(tuple(sorted(found)), source, examined)
