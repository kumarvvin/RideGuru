# SPDX-License-Identifier: AGPL-3.0-only
"""Synthetic, internal Redis-compatible candidate hint; never booking authority.

Namespace is explicitly test-only. A trusted caller supplies current
authorization for each version at write AND read. No route ETA, GPS history,
public location exposure, direct client writes or live service wiring.
"""
from dataclasses import dataclass
from datetime import datetime
from math import isfinite
import re

from .h3_candidates import Observation

MAX_MEMBERS = 10_000
MAX_CANDIDATES = 64
MAX_RADIUS_M = 100_000
FRESH_MS = 60_000
WATERMARK_MS = 300_000
MAX_VERSION = 2**53 - 1  # Lua's exact integer range
LAT_LIMIT = 85.05112878  # Redis GEO's supported latitude
_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")
_SCOPE = re.compile(r"rg_test_[a-z0-9_]{1,40}")

# All four keys share one hash tag. The expiry zset bounds live GEO membership;
# the second zset reaps version/timestamp watermarks (including tombstones).
# Each operation cleans at most 128 of each, and reads also check individual
# leases, so delayed cleanup cannot return stale locations.
_COMMON = """
local time = redis.call('TIME')
local now = tonumber(time[1])*1000 + math.floor(tonumber(time[2])/1000)
local function cleanup()
  local stale = redis.call('ZRANGEBYSCORE',KEYS[2],'-inf',now,'LIMIT',0,128)
  for _,id in ipairs(stale) do
    redis.call('ZREM',KEYS[1],id)
    redis.call('ZREM',KEYS[2],id)
  end
  local old = redis.call('ZRANGEBYSCORE',KEYS[4],'-inf',now,'LIMIT',0,128)
  for _,id in ipairs(old) do
    redis.call('HDEL',KEYS[3],id)
    redis.call('ZREM',KEYS[4],id)
  end
end
local function state(id)
  local s = redis.call('HGET',KEYS[3],id)
  if not s then return nil,nil,nil end
  local v,t,a = string.match(s,'^(%d+):(%d+):([01])$')
  return tonumber(v),tonumber(t),a
end
local function watermark(id,v,t,a)
  redis.call('HSET',KEYS[3],id,string.format('%.0f:%.0f:%s',v,t,a))
  redis.call('ZADD',KEYS[4],now+300000,id)
  for _,k in ipairs(KEYS) do redis.call('PEXPIRE',k,300000) end
end
cleanup()
"""

_PUT = _COMMON + """
local id,v,observed,consent = ARGV[1],tonumber(ARGV[2]),tonumber(ARGV[3]),tonumber(ARGV[4])
local expiry = math.min(observed+60000,consent)
if observed>now or expiry<=now then return 'EXPIRED' end
local oldv,oldt,active = state(id)
if oldv and (v<oldv or (v==oldv and (active=='0' or observed<=oldt))) then return 'STALE' end
if not oldv and redis.call('HLEN',KEYS[3])>=10000 then return 'CAPACITY' end
redis.call('GEOADD',KEYS[1],ARGV[5],ARGV[6],id)
redis.call('ZADD',KEYS[2],expiry,id)
watermark(id,v,observed,'1')
return 'UPDATED'
"""

_REMOVE = _COMMON + """
local id,v = ARGV[1],tonumber(ARGV[2])
local oldv = state(id)
if oldv and oldv>v then return 'STALE' end
redis.call('ZREM',KEYS[1],id)
redis.call('ZREM',KEYS[2],id)
if not oldv and redis.call('HLEN',KEYS[3])>=10000 then return 'CAPACITY' end
watermark(id,v,now,'0')
return 'REMOVED'
"""

_QUERY = _COMMON + """
-- A missing or partially evicted cache is unknown, not proof of no drivers.
-- Ordinary expiry/removal keeps the two membership counts equal.
if redis.call('EXISTS',KEYS[3])==0
   or redis.call('ZCARD',KEYS[1])~=redis.call('ZCARD',KEYS[2])
   or redis.call('HLEN',KEYS[3])~=redis.call('ZCARD',KEYS[4]) then return {-1} end
local rows = redis.call('GEOSEARCH',KEYS[1],'FROMLONLAT',ARGV[1],ARGV[2],
                       'BYRADIUS',ARGV[3],'m','ASC','COUNT',ARGV[4])
local result={#rows}
for _,id in ipairs(rows) do
  local v,t,a = state(id)
  local expires = redis.call('ZSCORE',KEYS[2],id)
  if v and a=='1' and expires and tonumber(expires)>now and t<=now and now<t+60000 then
    table.insert(result,id)
    table.insert(result,string.format('%.0f',v))
    table.insert(result,string.format('%.0f',tonumber(expires)))
  end
end
return result
"""


# Single-member read only. Unlike discovery, this never runs cleanup, returns
# coordinates, changes TTLs, or scans candidate membership.
_OWN_PUBLICATION = """
local id,expected = ARGV[1],tonumber(ARGV[2])
local time = redis.call('TIME')
local now = tonumber(time[1])*1000 + math.floor(tonumber(time[2])/1000)
local raw = redis.call('HGET',KEYS[3],id)
if not raw then return 0 end
local v,t,a = string.match(raw,'^(%d+):(%d+):([01])$')
v,t = tonumber(v),tonumber(t)
if not v or not t or v~=expected or a~='1' or t>now or now>=t+60000 then return 0 end
local expiry = tonumber(redis.call('ZSCORE',KEYS[2],id) or '0')
local watermark = tonumber(redis.call('ZSCORE',KEYS[4],id) or '0')
if expiry<=now or expiry>t+60000 or watermark<=now
    or not redis.call('ZSCORE',KEYS[1],id) then return 0 end
return string.format('%.0f',expiry)
"""


@dataclass(frozen=True)
class GeoLease:
    driver: str
    version: int
    expires_ms: int


@dataclass(frozen=True)
class GeoCandidates:
    drivers: tuple[str, ...]
    source: str
    examined: int
    truncated: bool
    leases: tuple[GeoLease, ...] = ()


def _version(value):
    if type(value) is not int or not 1 <= value <= MAX_VERSION:
        raise ValueError("Invalid trusted availability version")
    return value


def _id(value):
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise ValueError("Invalid synthetic driver ID")
    return value


def _millis(value):
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("Timezone-aware observation required")
    millis = int(value.timestamp() * 1000)
    if not 0 <= millis <= MAX_VERSION:
        raise ValueError("Invalid timestamp")
    return millis


def _number(value, low, high):
    if type(value) not in (int, float) or not isfinite(value) or not low <= value <= high:
        raise ValueError("Invalid GEO coordinate or radius")
    return value


def _str(value):
    return value.decode("ascii") if isinstance(value, bytes) else str(value)


class RedisGeoPresence:
    """Redis-py compatible client, configured externally for isolated tests.

    `authorize(driver, version)` must consult current trusted scoped consent,
    eligibility and availability, not Redis. Candidate lists are bounded hints,
    never a complete driver count or a safe substitute for durable dispatch.
    """
    def __init__(self, client, *, scope):
        if not isinstance(scope, str) or not _SCOPE.fullmatch(scope):
            raise ValueError("Synthetic Redis namespace required")
        self.client, self.scope = client, scope
        prefix = "rideguru:{" + scope + "}:"
        self.keys = tuple(prefix + key for key in ("geo", "lease", "state", "watermark"))

    def _eval(self, script, *values):
        return self.client.eval(script, len(self.keys), *self.keys, *values)

    def update(self, observation, *, version, authorize):
        if (not isinstance(observation, Observation) or observation.scope != self.scope
                or observation.source != "SIMULATOR" or observation.available is not True):
            raise ValueError("Trusted, available synthetic observation required")
        driver, version = _id(observation.driver), _version(version)
        lon = _number(observation.lon, -180, 180)
        lat = _number(observation.lat, -LAT_LIMIT, LAT_LIMIT)
        observed, consent = _millis(observation.observed_at), _millis(observation.consent_until)
        if not callable(authorize):
            raise ValueError("Current authority required")
        try:
            if authorize(driver, version) is not True:
                return "NOT_AUTHORIZED"
            result = _str(self._eval(_PUT, driver, version, observed, consent, lon, lat))
            return result if result in ("UPDATED", "STALE", "EXPIRED", "CAPACITY") else "UNAVAILABLE"
        except Exception:
            # No raw connection errors, credentials or locations in diagnostics.
            return "UNAVAILABLE"

    def remove(self, driver, *, version):
        """Trusted authoritative availability transition; tombstone this epoch."""
        driver, version = _id(driver), _version(version)
        try:
            result = _str(self._eval(_REMOVE, driver, version))
            return result if result in ("REMOVED", "STALE", "CAPACITY") else "UNAVAILABLE"
        except Exception:
            return "UNAVAILABLE"

    def own_publication(self, driver, *, version):
        """Return own current publication expiry in milliseconds, or unknown.

        The caller must already have established and then recheck durable
        authority for this exact driver/epoch. A cache hit is not authorization.
        """
        driver, version = _id(driver), _version(version)
        try:
            expiry = int(self._eval(_OWN_PUBLICATION,driver,version))
            return expiry if 0 < expiry <= MAX_VERSION else None
        except Exception:
            return None

    def nearby(self, *, lat, lon, radius_m, limit, authorize):
        lat = _number(lat, -LAT_LIMIT, LAT_LIMIT)
        lon = _number(lon, -180, 180)
        radius_m = _number(radius_m, 1, MAX_RADIUS_M)
        if type(limit) is not int or not 1 <= limit <= MAX_CANDIDATES or not callable(authorize):
            raise ValueError("Bounded candidate limit and current authority required")
        fetch = limit * 4
        try:
            rows = self._eval(_QUERY, lon, lat, radius_m, fetch)
            examined = int(rows[0])
            if not 0 <= examined <= fetch or (len(rows)-1)%3 or len(rows)>1+3*examined:
                raise ValueError("Invalid cache response")
            qualified = []
            for i in range(1, len(rows), 3):
                driver = _id(_str(rows[i]))
                version = _version(int(rows[i+1]))
                expires_ms = _version(int(rows[i+2]))
                if authorize(driver, version) is True:
                    qualified.append(GeoLease(driver, version, expires_ms))
            leases = tuple(qualified[:limit])
            return GeoCandidates(tuple(x.driver for x in leases), "REDIS_GEO", examined,
                                 examined == fetch or len(qualified) > limit, leases)
        except Exception:
            # No partial answers on authority/cache failure. Existing safe
            # dispatcher may use its baseline or report unavailable.
            return GeoCandidates((), "REDIS_UNAVAILABLE", 0, True)
