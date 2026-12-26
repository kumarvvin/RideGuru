# SPDX-License-Identifier: AGPL-3.0-only
"""#249 assigned-driver live location, bound to one trip, on the protected PostgreSQL + Redis runtime.

The driver of a ride's held reservation opts in per trip. Their browser sends device fixes; only the
latest one is kept, in Redis, for at most FIX_TTL_MS. PostgreSQL is the authority on every read and
write: only that driver may write, only that ride's passenger may read, and only while the ride is
assigned, arrived or in progress. Nothing location-related is written to PostgreSQL, logs or audit.

No position is ever made up: no interpolation, no snapping, no extrapolation, no default point. When a
trip ends the consent and fix are deleted; every read and write also rechecks the ride, so a late fix
or a missed delete still returns nothing. Arrival and start stay driver-confirmed ride transitions.
"""
from datetime import datetime, timezone
import time

from .postgres_passenger_map import metres
from .postgres_pilot_accounts import _digest, _principal
from .postgres_reservations import PostgresReservations, ReservationError, identifier
from .redis_geo_presence import RedisGeoPresence

ACTIVE = ("ASSIGNED_TEST", "ARRIVED_TEST", "IN_PROGRESS_TEST")
FIX_TTL_MS = 60_000          # a fix disappears a minute after it was received
CONSENT_TTL_MS = 4 * 3600_000  # backstop only; the trip's end deletes consent first
MIN_INTERVAL_MS = 3_000      # at most one accepted fix every 3 s per ride
MAX_FIX_AGE_S = 15           # a fix must reach the server within 15 s of being taken
MAX_FUTURE_S = 2             # allowed device clock lead
STALE_S = 30                 # after this the passenger sees "last updated N s ago"
MAX_ACCURACY_M = 200
AT_PICKUP_M = 75
NEARBY_M = 300
NOTE = "Shared by your driver for this trip only. Distances are straight-line, not road distance; no traffic."

# Consent and fix are written together only while consent belongs to this driver. Ending a trip deletes
# consent first, so a fix in flight after the end is refused here, atomically.
_POST = """
if redis.call('GET',KEYS[1]) ~= ARGV[1] then return 'NOT_SHARING' end
local now = tonumber(ARGV[6])
local last = tonumber(redis.call('HGET',KEYS[2],'recv') or '0')
if now - last < tonumber(ARGV[7]) then return 'TOO_FREQUENT' end
redis.call('HSET',KEYS[2],'lat',ARGV[2],'lon',ARGV[3],'acc',ARGV[4],'obs',ARGV[5],'recv',ARGV[6])
redis.call('PEXPIRE',KEYS[2],tonumber(ARGV[8]))
return 'OK'
"""


# Every Redis call is one script (the same narrow client surface as presence) and never inside a
# PostgreSQL transaction.
_SHARE = """
if ARGV[1] == '1' then redis.call('SET',KEYS[1],ARGV[2],'PX',tonumber(ARGV[3])) return 'ON' end
redis.call('DEL',KEYS[1],KEYS[2])
return 'OFF'
"""
_READ = """
local c = redis.call('GET',KEYS[1])
return {c or '', redis.call('HGETALL',KEYS[2])}
"""
_END = "redis.call('DEL',KEYS[1],KEYS[2]) return 1"


def _s(value):
    return value.decode() if isinstance(value, bytes) else value


def _now_ms():
    return int(time.time() * 1000)


def _miles(m):
    return f"{m / 1609.344:.1f} mi"


class PostgresTripTracking:
    def __init__(self, connect, schema, presence):
        self._db = PostgresReservations(connect, schema)
        if not isinstance(presence, RedisGeoPresence) or presence.scope != self._db.schema:
            raise ValueError("Matching isolated Redis namespace required")
        self._redis = presence.client
        self._prefix = "rideguru:{" + presence.scope + "}:trip:"
        # Rides this process saw sharing turned on, so ride commands that never shared touch no Redis.
        # Not an authority: every read and write rechecks the ride in PostgreSQL, and fixes expire in 60 s.
        self._shared = set()

    def _keys(self, ride):
        return self._prefix + ride + ":consent", self._prefix + ride + ":fix"

    def _ride(self, token, ride, *roles):
        """(role, actor, status, places) for a caller allowed to see this ride at all; else NOT_FOUND."""
        ride = identifier(ride)
        with self._db.transaction() as cur:
            _, role, actor = _principal(cur, _digest(token))
            if role not in roles:
                raise ReservationError("FORBIDDEN")
            cur.execute("""SELECT r.status,r.rider_id,
                                  (SELECT h.driver_id FROM reservation h JOIN synthetic_assignment_snapshot a
                                     ON a.reservation_id=h.id WHERE h.ride_id=r.id AND h.status='HELD_TEST'),
                                  p.pickup_lat,p.pickup_lon,p.dropoff_lat,p.dropoff_lon
                           FROM ride r LEFT JOIN ride_place p ON p.ride_id=r.id
                           WHERE r.id=%s FOR SHARE OF r""", (ride,))
            row = cur.fetchone()
        if row is None:
            raise ReservationError("NOT_FOUND")
        status, rider, driver = row[0], str(row[1]), row[2] and str(row[2])
        if (role == "passenger" and rider != actor) or (role == "driver" and driver != actor):
            # A driver who is not (or no longer) this ride's assigned driver learns nothing about it.
            raise ReservationError("NOT_FOUND")
        places = None if row[3] is None else {"pickup": (row[3], row[4]), "dropoff": (row[5], row[6])}
        return ride, role, actor, status, places, driver

    # --- driver -----------------------------------------------------------------------------------
    def share(self, token, ride, share):
        ride, _, actor, status, _, _ = self._ride(token, ride, "driver")
        if status not in ACTIVE:
            raise ReservationError("TRIP_NOT_ACTIVE")
        consent, fix = self._keys(ride)
        try:
            if share:
                self._shared.add(ride)
            self._redis.eval(_SHARE, 2, consent, fix, "1" if share else "0", actor, str(CONSENT_TTL_MS))
        except Exception:
            raise ReservationError("TRACKING_UNAVAILABLE") from None
        if share:
            self._recheck(token, ride)
        return {"ride_id": ride, "sharing": bool(share), "synthetic": True}

    def post(self, token, ride, where, accuracy_m, observed_at):
        ride, _, actor, status, _, _ = self._ride(token, ride, "driver")
        if status not in ACTIVE:
            raise ReservationError("TRIP_NOT_ACTIVE")
        now = _now_ms()
        observed = int(observed_at.timestamp() * 1000)
        if observed > now + MAX_FUTURE_S * 1000:
            raise ReservationError("FIX_IN_FUTURE")
        if now - observed > MAX_FIX_AGE_S * 1000:
            raise ReservationError("FIX_TOO_OLD")
        if not 1 <= accuracy_m <= MAX_ACCURACY_M:
            raise ReservationError("FIX_TOO_INACCURATE")
        consent, fix = self._keys(ride)
        try:
            result = self._redis.eval(_POST, 2, consent, fix, actor, repr(where["lat"]), repr(where["lon"]),
                                      str(int(accuracy_m)), str(observed), str(now), str(MIN_INTERVAL_MS),
                                      str(FIX_TTL_MS))
        except Exception:
            raise ReservationError("TRACKING_UNAVAILABLE") from None
        result = _s(result)
        if result != "OK":
            raise ReservationError(result if result in ("NOT_SHARING", "TOO_FREQUENT") else "TRACKING_UNAVAILABLE")
        self._recheck(token, ride)
        return {"ride_id": ride, "accepted": True, "synthetic": True}

    def _recheck(self, token, ride):
        """After a Redis write: the trip may have ended (in this process or another) between the
        PostgreSQL check and the write. If it is no longer this driver's active trip, delete what was
        just written and refuse, so nothing outlives the trip."""
        try:
            _, _, _, status, _, _ = self._ride(token, ride, "driver")
            if status not in ACTIVE:
                raise ReservationError("TRIP_NOT_ACTIVE")
        except ReservationError:
            self.end(ride, force=True)
            raise

    # --- both -------------------------------------------------------------------------------------
    def location(self, token, ride):
        ride, role, actor, status, places, driver = self._ride(token, ride, "passenger", "driver")
        base = {"ride_id": ride, "status": status, "synthetic": True, "note": NOTE}
        if status not in ACTIVE:
            if status in ("REQUESTED", "RESERVED_TEST"):     # not assigned yet, or the assignment was released
                return {**base, "state": "NOT_ASSIGNED", "label": "Live location starts once a driver is assigned."}
            self.end(ride, force=True)                       # completed or canceled: nothing may remain
            return {**base, "state": "ENDED", "label": "Trip ended. Location sharing stopped."}
        consent, fix = self._keys(ride)
        try:
            sharing, flat = self._redis.eval(_READ, 2, consent, fix)
        except Exception:
            return {**base, "state": "UNAVAILABLE", "label": "Live location unavailable right now."}
        # Consent counts only if it belongs to the ride's current assigned driver.
        sharing = _s(sharing) == driver
        raw = {_s(flat[i]): _s(flat[i + 1]) for i in range(0, len(flat), 2)}
        if not sharing:
            label = ("Your driver confirmed arrival at the pickup." if status == "ARRIVED_TEST"
                     else "Your driver isn't sharing live location.")
            return {**base, "state": "NOT_SHARED", "label": label if role == "passenger" else "Not sharing."}
        if not raw:
            return {**base, "state": "WAITING", "label": "Waiting for your driver's first location."
                    if role == "passenger" else "Sharing on. Waiting for your device's location."}
        age = max(0, round((_now_ms() - int(raw["obs"])) / 1000))
        state = "STALE" if age > STALE_S else "LIVE"
        if role == "driver":
            # The driver knows where they are; they only see that sharing works.
            return {**base, "state": state, "age_s": age, "label": f"Sharing. Last sent {age} s ago."}
        here = (float(raw["lat"]), float(raw["lon"]))
        target, distance = None, None
        if places is not None:
            target = "DROPOFF" if status == "IN_PROGRESS_TEST" else "PICKUP"
            distance = round(metres(here, places["dropoff" if target == "DROPOFF" else "pickup"]))
        if state == "STALE":
            label = f"Location last updated {age} s ago."
        elif status == "ARRIVED_TEST":
            label = "Your driver is at the pickup."
        elif target == "PICKUP" and distance <= AT_PICKUP_M:
            label = "Your driver is at your pickup."
        elif target == "PICKUP" and distance <= NEARBY_M:
            label = "Your driver is nearby."
        elif target == "PICKUP":
            label = f"Your driver is about {_miles(distance)} away (straight line)."
        elif target == "DROPOFF":
            label = f"{_miles(distance)} to your drop-off (straight line)."
        else:
            label = "Your driver's live location."
        return {**base, "state": state, "label": label, "age_s": age, "accuracy_m": int(raw["acc"]),
                "point": {"lat": here[0], "lon": here[1]}, "target": target, "distance_m": distance}

    def end(self, ride, force=False):
        """Trusted trip end: delete consent and fix. Best effort; reads recheck the ride anyway."""
        ride = identifier(ride)
        if not force and ride not in self._shared:
            return
        self._shared.discard(ride)
        try:
            self._redis.eval(_END, 2, *self._keys(ride))
        except Exception:
            pass
