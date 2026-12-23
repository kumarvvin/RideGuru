# SPDX-License-Identifier: AGPL-3.0-only
"""Trusted synthetic dispatcher bridge: prefetch outside market transactions.

The current simulator must own the discovery-consent registry independently of
ride location sharing. This module never fetches Redis during partition and does
not install itself on a running app. A hint is never a booking decision.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta
from .app import dt
from .city_routes import endpoints
from .dispatch_proximity import Partition, RADIUS_M
from .local_routing import POINTS
from .navigation_policy import map_budget
from .redis_geo_presence import GeoLease, RedisGeoPresence

_TTL = timedelta(seconds=5)


@dataclass(frozen=True)
class DiscoveryConsent:
    scope: str
    version: int
    until: datetime


def _searching(ride):
    return (isinstance(ride, dict) and ride.get("status") in ("REQUESTED","RECOVERY_PENDING")
            and map_budget("SEARCHING").discover)


def _allowed(scope, driver, version, now, available, consents):
    state = available.get(driver, {})
    lease = consents.get(driver)
    return (
        isinstance(lease, DiscoveryConsent) and lease.scope == scope
        and type(lease.version) is int and lease.version == version
        and lease.until > now and state.get("available") is True
        and type(state.get("version")) is int and state["version"] == version
        and dt(state["until"]) > now
    )


@dataclass(frozen=True)
class RedisDispatchProximity:
    scope: str
    ride_id: str
    ride_version: int
    origin: str
    prepared_at: datetime
    leases: tuple[GeoLease, ...]
    source: str
    examined: int
    # Shared trusted in-process consent registry; revoke via removal/replacement.
    # Never pass a network-backed mapping; market partition is local-only.
    consents: dict

    @classmethod
    def prepare(cls, presence, ride, *, now, availability, consents):
        """Call BEFORE acquiring a market lock, with a trusted ride snapshot.

        Availability is a snapshot for the Redis read. The actual market
        availability and independent consent registry are checked again when the
        result is used. A snapshot cannot extend a member's actual Redis lease.
        """
        if not isinstance(presence, RedisGeoPresence) or type(consents) is not dict:
            raise ValueError("Trusted Redis adapter and in-process consent registry required")
        if not isinstance(now, datetime) or now.utcoffset() is None:
            raise ValueError("Timezone-aware prefetch time required")
        ride_id = ride.get("id") if isinstance(ride, dict) else None
        ride_version = ride.get("version") if isinstance(ride, dict) else None
        if (not isinstance(ride_id, str) or not 1 <= len(ride_id) <= 128
                or type(ride_version) is not int or ride_version < 1):
            raise ValueError("Trusted synthetic ride ID and version required")
        if not _searching(ride):
            return cls(presence.scope, ride_id, ride_version, "", now, (), "REDIS_PHASE_SKIPPED", 0, consents)
        try:
            origin, _ = endpoints(ride)
            lat, lon = POINTS[origin]
            result = presence.nearby(lat=lat, lon=lon, radius_m=RADIUS_M, limit=64,
                authorize=lambda driver, version: _allowed(
                    presence.scope, driver, version, now, availability, consents))
            return cls(presence.scope, ride_id, ride_version, origin, now, result.leases,
                       result.source, result.examined, consents)
        except Exception:
            return cls(presence.scope, ride_id, ride_version, "", now, (), "REDIS_UNAVAILABLE", 0, consents)

    def partition(self, ride, *, now, driver_ids, availability):
        """Local-only revalidation, matching the existing H3 partition contract."""
        if not _searching(ride):
            return Partition((), "REDIS_PHASE_SKIPPED", 0)
        if self.source != "REDIS_GEO":
            return Partition((), self.source, self.examined)
        try:
            origin, _ = endpoints(ride)
            if (len(self.leases) > 64 or ride.get("id") != self.ride_id or origin != self.origin
                    or ride.get("version") != self.ride_version
                    or not self.prepared_at <= now < self.prepared_at + _TTL):
                return Partition((), "REDIS_SNAPSHOT_STALE", 0)
            current = set(driver_ids)
            now_ms = int(now.timestamp()*1000)
            near = tuple(
                lease.driver for lease in self.leases
                if lease.driver in current and now_ms < lease.expires_ms
                and _allowed(self.scope, lease.driver, lease.version,
                             now, availability, self.consents)
            )
            return Partition(near, "REDIS_GEO", self.examined)
        except Exception:
            return Partition((), "REDIS_UNAVAILABLE", 0)
