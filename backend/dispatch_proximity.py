# SPDX-License-Identifier: AGPL-3.0-only
"""Internal, opt-in synthetic dispatch proximity partition.

No client inputs, tracking data, shared-trip locations, persisted coordinates,
or external network requests. Near candidates are a scheduling hint only: the
ordinary dispatcher still checks every candidate and preserves fair invitation
order, including drivers who have not consented to geographic discovery.
"""
from dataclasses import dataclass
from .app import Problem, dt
from .city_routes import endpoints
from .h3_candidates import CandidateIndex, MAX_ROWS, Observation
from .local_routing import POINTS

# Each fixture market owns its own ephemeral snapshot. No cross-market reuse.
SYNTHETIC_SCOPE = "local-synthetic-dispatch"
RADIUS_M = 5000


@dataclass(frozen=True)
class Partition:
    near: tuple[str, ...]
    source: str
    examined: int


class DispatchProximity:
    """Snapshot provisioned only by trusted in-process test/simulator code.

    Observations attest independent marketplace-location consent by their
    scope/source/consent_until, not just whether the driver is online.
    Capture availability versions to invalidate an old observation on any
    subsequent availability change. Replacement (including empty snapshot)
    or clear revokes consent immediately. No identifiers enter diagnostics.
    """
    def __init__(self, rows, *, now, availability):
        scoped_rows = []
        versions = {}
        for n, row in enumerate(rows, 1):
            if n > MAX_ROWS:
                raise ValueError("Synthetic proximity snapshot exceeds limit")
            if not isinstance(row, Observation) or row.scope != SYNTHETIC_SCOPE:
                continue
            if not isinstance(row.driver, str):
                continue
            state = availability.get(row.driver, {})
            if state.get("available") is not True:
                continue
            version = state.get("version")
            if type(version) is not int:
                continue
            # Keep duplicate rows for CandidateIndex's conflict rejection.
            scoped_rows.append(row)
            versions[row.driver] = version
        self._versions = versions
        self._index = CandidateIndex(scoped_rows, scope=SYNTHETIC_SCOPE,
                                     now=now, enabled=True)

    def partition(self, ride, *, now, driver_ids, availability):
        """Only locality partition; current trip-specific policy is applied next."""
        try:
            origin, _ = endpoints(ride)
            lat, lon = POINTS[origin]
            current = set(driver_ids)

            def authorized(driver):
                state = availability.get(driver, {})
                return (
                    driver in current and driver in self._versions
                    and state.get("available") is True
                    and type(state.get("version")) is int
                    and state["version"] == self._versions[driver]
                    and dt(state["until"]) > now
                )

            found = self._index.query(scope=SYNTHETIC_SCOPE, lat=lat, lon=lon,
                                      radius_m=RADIUS_M, now=now, authorize=authorized)
            # A degraded/absent index must not affect dispatch evaluation order.
            if found.source != "H3":
                return Partition((), found.source, found.examined)
            return Partition(found.drivers, found.source, found.examined)
        except (ValueError, TypeError, KeyError, OverflowError, AttributeError, RuntimeError, Problem):
            # Invalid/stale trusted snapshot or unsupported zone: preserve baseline.
            return Partition((), "BASELINE_UNAVAILABLE", 0)
