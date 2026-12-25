# SPDX-License-Identifier: AGPL-3.0-only
"""PostgreSQL-authoritative synthetic dispatch; Redis holds ephemeral hints only.

Trusted local harness; no HTTP, real coordinates, provider calls or live booking.
All Redis calls occur after database transactions close. The DB rechecks
authority again on invitation, offer and hold insertion (migration 006).
"""
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from .h3_candidates import Observation
from .local_routing import POINTS
from .postgres_pilot_accounts import _digest, _principal
from .postgres_reservations import (PostgresReservations, ReservationError, bounded,
                                    business_rejection, identifier)
from .redis_geo_presence import RedisGeoPresence, MAX_CANDIDATES, MAX_MEMBERS, MAX_VERSION

MAX_INVITATIONS = 32
RADIUS_M = 30_000
SCHEDULED_LEAD = timedelta(hours=1)


class PostgresDispatchPresence:
    def __init__(self, connect, schema, presence):
        self._db = PostgresReservations(connect, schema)
        if not isinstance(presence, RedisGeoPresence) or presence.scope != self._db.schema:
            raise ValueError("Matching isolated Redis namespace required")
        self._geo = presence

    @contextmanager
    def _transaction(self):
        try:
            with self._db.transaction() as cur:
                yield cur
        except ReservationError:
            raise
        except Exception as exc:
            code = getattr(exc, "sqlstate", None)
            if code == "RG001":
                raise ReservationError("DISPATCH_STALE") from None
            if code in ("40001", "40P01", "55P03", "57014") or \
                    type(exc).__name__ in ("OperationalError", "ConnectionTimeout"):
                raise ReservationError("DISPATCH_UNAVAILABLE") from None
            raise

    @staticmethod
    def _actor(cur, token, role):
        _, actual, actor = _principal(cur, _digest(token))
        if actual != role:
            raise ReservationError("FORBIDDEN")
        return actor

    @staticmethod
    def _ride(cur, token, ride):
        rider = PostgresDispatchPresence._actor(cur, token, "passenger")
        row = PostgresReservations._ride(cur, ride)
        PostgresReservations._owner(row, rider)
        return row

    def set_pickup(self, token, ride, version, pickup, mode="NEARBY"):
        """Bind an existing owned test request to an immutable catalog location."""
        ride, version = identifier(ride), bounded(version, 1, 2**63-1)
        if type(pickup) is not str or pickup not in POINTS or mode not in ("NEARBY", "SCHEDULED"):
            raise ReservationError("INVALID_DISPATCH_CONTEXT")
        with self._transaction() as cur:
            row = self._ride(cur, token, ride)
            PostgresReservations._version(row, version, "REQUESTED")
            cur.execute("SELECT pickup_catalog,mode FROM synthetic_dispatch_context WHERE ride_id=%s", (ride,))
            prior = cur.fetchone()
            if prior is not None:
                if prior != (pickup, mode):
                    raise ReservationError("DISPATCH_CONTEXT_IMMUTABLE")
            else:
                cur.execute("""INSERT INTO synthetic_dispatch_context(ride_id,pickup_catalog,mode)
                               VALUES (%s,%s,%s)""", (ride,pickup,mode))
        return {"ride_id":ride, "version":version, "mode":mode, "synthetic":True}

    @staticmethod
    def _available_driver(cur, driver):
        # Driver row is the serialization point for eligibility, holds, and
        # revocation. Never hold it while touching Redis.
        cur.execute("""SELECT verified_until,available_until
                       FROM driver WHERE id=%s AND eligible
                       AND verified_until>clock_timestamp()
                       AND available_from<=clock_timestamp()
                       AND available_until>clock_timestamp() FOR UPDATE""", (driver,))
        row = cur.fetchone()
        if row is None:
            return None
        cur.execute("""SELECT driver_dispatch_blocked(%s,NULL::uuid) IS FALSE
                       AND EXISTS (SELECT 1 FROM synthetic_vehicle v WHERE v.driver_id=%s
                       AND v.ready AND v.verified_until>clock_timestamp()
                       AND driver_dispatch_blocked(v.driver_id,v.id) IS FALSE)
                       AND NOT EXISTS (SELECT 1 FROM reservation WHERE driver_id=%s AND status='HELD_TEST')
                       AND NOT EXISTS (SELECT 1 FROM active_driver_trip WHERE driver_id=%s)""",
                    (driver,driver,driver,driver))
        return row if cur.fetchone()[0] else None

    def _status_snapshot(self, token):
        with self._transaction() as cur:
            driver = self._actor(cur,token,"driver")
            # Driver lock serializes profile/hold/epoch transitions; release it
            # before touching Redis, then acquire and revalidate afterwards.
            cur.execute("SELECT id FROM driver WHERE id=%s FOR UPDATE",(driver,))
            if cur.fetchone() is None:
                raise ReservationError("NOT_FOUND")
            cur.execute("""SELECT epoch,online_until,consent_until FROM driver_discovery
                           WHERE driver_id=%s""",(driver,))
            lease = cur.fetchone()
            cur.execute("""SELECT EXISTS (SELECT 1 FROM reservation
                           WHERE driver_id=%s AND status='HELD_TEST')
                           OR EXISTS (SELECT 1 FROM active_driver_trip WHERE driver_id=%s)""",
                        (driver,driver))
            busy = cur.fetchone()[0]
            available = None if busy else self._available_driver(cur,driver)
            cur.execute("SELECT clock_timestamp()")
            now = cur.fetchone()[0]
            epoch,online,consent = lease or (None,None,None)
            state = ("BUSY" if busy else "UNAVAILABLE" if available is None else
                     "OFFLINE" if online is None or consent is None or min(online,consent)<=now else
                     "ACTIVE_LEASE")
            deadline = min(online,consent,*available) if state=="ACTIVE_LEASE" else None
            if deadline is not None and deadline<=now:
                state,deadline = "OFFLINE",None
            return driver,deadline,{"state":state,"epoch":epoch,"online_until":online,
                    "consent_until":consent,"publication":"UNKNOWN" if state=="ACTIVE_LEASE" else "NOT_APPLICABLE",
                    "published_until":None,"as_of":now,"synthetic":True}

    def online_status(self, token):
        driver, deadline, result = self._status_snapshot(token)
        if deadline is None:
            return result
        expiry = self._geo.own_publication(driver,version=result["epoch"])
        current_driver,current_deadline,current = self._status_snapshot(token)
        if (expiry is not None and current_deadline is not None and driver==current_driver
                and result["epoch"]==current["epoch"]):
            published = datetime.fromtimestamp(expiry/1000,timezone.utc)
            if current["as_of"]<published<=current_deadline:
                current.update(publication="CONFIRMED",published_until=published)
        return current

    def enable(self, token, *, consent_seconds, online_seconds):
        """Explicit short consent and availability lease; a fresh epoch each time."""
        consent_seconds = bounded(consent_seconds, 1, 300)
        online_seconds = bounded(online_seconds, 1, min(60, consent_seconds))
        with self._transaction() as cur:
            driver = self._actor(cur,token,"driver")
            state = self._available_driver(cur,driver)
            if state is None:
                raise ReservationError("DRIVER_INELIGIBLE")
            cur.execute("SELECT clock_timestamp()")
            now = cur.fetchone()[0]
            consent = now+timedelta(seconds=consent_seconds)
            online = min(consent,now+timedelta(seconds=online_seconds),*state)
            if online<=now:
                raise ReservationError("DRIVER_INELIGIBLE")
            cur.execute("""INSERT INTO driver_discovery(driver_id,epoch,consent_until,online_until)
                    VALUES (%s,1,%s,%s) ON CONFLICT(driver_id) DO UPDATE
                    SET epoch=driver_discovery.epoch+1,consent_until=EXCLUDED.consent_until,
                        online_until=EXCLUDED.online_until RETURNING epoch""", (driver,consent,online))
            epoch = cur.fetchone()[0]
        return {"epoch":epoch,"online_until":online,"consent_until":consent,"synthetic":True}

    def revoke(self, token):
        with self._transaction() as cur:
            driver = self._actor(cur,token,"driver")
            cur.execute("SELECT id FROM driver WHERE id=%s FOR UPDATE",(driver,))
            cur.execute("""INSERT INTO driver_discovery(driver_id,epoch) VALUES (%s,1)
                    ON CONFLICT(driver_id) DO UPDATE SET epoch=driver_discovery.epoch+1,
                    consent_until=NULL,online_until=NULL RETURNING epoch""",(driver,))
            epoch = cur.fetchone()[0]
        # The authoritative revocation remains committed even if Redis is lost.
        cache = self._geo.remove(driver,version=epoch)
        return {"revoked":True,"epoch":epoch,"cache_status":cache,"synthetic":True}

    def publish(self, token, observation, *, epoch):
        """Only trusted simulator observations, bounded by PostgreSQL consent."""
        epoch = bounded(epoch,1,MAX_VERSION)
        if not isinstance(observation,Observation) or observation.scope!=self._geo.scope:
            raise ReservationError("INVALID_OBSERVATION")
        with self._transaction() as cur:
            driver = self._actor(cur,token,"driver")
            if observation.driver != driver:
                raise ReservationError("FORBIDDEN")
            state = self._available_driver(cur,driver)
            cur.execute("""SELECT LEAST(consent_until,online_until) FROM driver_discovery
                            WHERE driver_id=%s AND epoch=%s AND online_until>clock_timestamp()
                              AND consent_until>clock_timestamp()""",(driver,epoch))
            lease = cur.fetchone()
            if state is None or lease is None:
                return "NOT_AUTHORIZED"
            deadline = min(lease[0],*state)
        # Don't let simulated observations extend the server's lease. An
        # in-flight update after revocation can only be a stale cache hint.
        if not isinstance(observation.consent_until,datetime) or observation.consent_until.utcoffset() is None:
            raise ReservationError("INVALID_OBSERVATION")
        bounded_observation = replace(observation,consent_until=min(observation.consent_until,deadline))
        return self._geo.update(bounded_observation,version=epoch,
                                authorize=lambda actor,v: actor==driver and v==epoch)

    @staticmethod
    def _business_enabled(cur):
        # Look only in the exact isolated schema, not any public search_path
        # fallback. An installed but incomplete business authority fails closed.
        cur.execute("""SELECT to_regclass(format('%I.driver_business',current_schema())) IS NOT NULL,
                    to_regclass(format('%I.ride_driver_preference',current_schema())) IS NOT NULL,
                    to_regprocedure(format('%I.ride_driver_dispatch_blocked(uuid,uuid)',
                                           current_schema())) IS NOT NULL,
                    to_regprocedure(format('%I.ride_driver_dispatch_reason_locked(uuid,uuid)',
                                           current_schema())) IS NOT NULL""")
        installed=cur.fetchone()
        if all(installed):
            return True
        if any(installed):
            raise ReservationError("DISPATCH_UNAVAILABLE")
        return False

    @staticmethod
    def _authority_snapshot(cur, row, ride, business):
        # Bounded single query; no raw coordinates, no per-cache-member DB
        # connection. Scale benchmark and indexed batch candidate validation
        # are follow-ons before runtime rollout.
        policy = " AND ride_driver_dispatch_blocked(%s::uuid,d.id) IS FALSE" if business else ""
        params = (row[4],row[4],row[5],row[4],row[5],ride,row[2]) + ((ride,) if business else ()) + (MAX_MEMBERS+1,)
        cur.execute("""SELECT p.driver_id,p.epoch FROM driver_discovery p
                    JOIN driver d ON d.id=p.driver_id
                    WHERE p.online_until>clock_timestamp() AND p.consent_until>clock_timestamp()
                    AND d.eligible AND d.available_from<=clock_timestamp()
                    AND d.available_until>= %s AND d.verified_until>= %s
                    AND d.seat_capacity>= %s
                    AND driver_dispatch_blocked(d.id,NULL::uuid) IS FALSE
                    AND EXISTS (SELECT 1 FROM pilot_principal x WHERE x.driver_id=d.id
                                AND x.role='driver' AND NOT x.disabled)
                    AND EXISTS (SELECT 1 FROM synthetic_vehicle v WHERE v.driver_id=d.id AND v.ready
                                AND v.verified_until>= %s AND v.seat_capacity>= %s
                                AND driver_dispatch_blocked(d.id,v.id) IS FALSE)
                    AND NOT EXISTS (SELECT 1 FROM reservation h WHERE h.driver_id=d.id AND h.status='HELD_TEST')
                    AND NOT EXISTS (SELECT 1 FROM active_driver_trip a WHERE a.driver_id=d.id)
                    AND NOT EXISTS (SELECT 1 FROM invitation_decline x WHERE x.ride_id=%s
                        AND x.ride_version=%s AND x.driver_id=d.id)
                    """+policy+" ORDER BY p.driver_id LIMIT %s",params)
        rows=cur.fetchall()
        return None if len(rows)>MAX_MEMBERS else {str(d):v for d,v in rows}

    @staticmethod
    def _scheduled(cur,row,ride,limit,business):
        # A schedule query is not a proximity result; no GPS/consent assertion.
        policy = " AND ride_driver_dispatch_blocked(%s::uuid,d.id) IS FALSE" if business else ""
        params=(row[4],row[3],row[4],row[5],row[4],row[5],row[3],row[4],ride,row[2]) + ((ride,) if business else ()) + (limit+1,)
        cur.execute("""SELECT d.id FROM driver d
                    WHERE d.eligible AND d.verified_until>=%s AND d.available_from<=%s
                      AND d.available_until>=%s AND d.seat_capacity>=%s
                      AND driver_dispatch_blocked(d.id,NULL::uuid) IS FALSE
                      AND EXISTS (SELECT 1 FROM pilot_principal p WHERE p.driver_id=d.id
                                  AND p.role='driver' AND NOT p.disabled)
                      AND EXISTS (SELECT 1 FROM synthetic_vehicle v WHERE v.driver_id=d.id
                                  AND v.ready AND v.verified_until>=%s AND v.seat_capacity>=%s
                                  AND driver_dispatch_blocked(d.id,v.id) IS FALSE)
                      AND NOT EXISTS (SELECT 1 FROM active_driver_trip a WHERE a.driver_id=d.id)
                      AND NOT EXISTS (SELECT 1 FROM reservation h WHERE h.driver_id=d.id AND h.status='HELD_TEST'
                           AND tstzrange(h.window_start,h.window_end,'[)') && tstzrange(%s,%s,'[)'))
                      AND NOT EXISTS (SELECT 1 FROM invitation_decline x WHERE x.ride_id=%s
                          AND x.ride_version=%s AND x.driver_id=d.id)
                    """+policy+" ORDER BY d.id LIMIT %s",params)
        rows=cur.fetchall()
        return [str(x[0]) for x in rows[:limit]],len(rows)>limit

    @staticmethod
    def _result(source,created=0,truncated=False):
        return {"source":source,"created":created,"truncated":truncated,"synthetic":True}

    def discover(self, token, ride, version, *, limit=MAX_INVITATIONS):
        ride,version=identifier(ride),bounded(version,1,2**63-1)
        limit=bounded(limit,1,MAX_INVITATIONS)
        with self._transaction() as cur:
            row=self._ride(cur,token,ride)
            if row[1]!="REQUESTED":
                return self._result("PHASE_SKIPPED")
            PostgresReservations._version(row,version,"REQUESTED")
            cur.execute("SELECT pickup_catalog,mode FROM synthetic_dispatch_context WHERE ride_id=%s",(ride,))
            ctx=cur.fetchone()
            if ctx is None:
                raise ReservationError("DISPATCH_CONTEXT_REQUIRED")
            cur.execute("SELECT clock_timestamp()")
            if row[3]<=cur.fetchone()[0]:
                return self._result("PICKUP_WINDOW_CLOSED")
            business=self._business_enabled(cur)
            authority=self._authority_snapshot(cur,row,ride,business)

        # Redis is never queried from inside a PG transaction.
        pickup,mode=ctx
        if authority is None:
            source,leases,truncated="AUTHORITY_CAPACITY",(),True
        else:
            lat,lon=POINTS[pickup]
            # Business preferences can exclude the geographically nearest
            # drivers. Use one bounded wider fetch, then apply the requested
            # invitation limit to the authorized results. The raw Redis cap
            # still reports truncation; never fabricate a preferred location.
            found=self._geo.nearby(lat=lat,lon=lon,radius_m=RADIUS_M,
                                   limit=MAX_CANDIDATES if business else limit,
                                   authorize=lambda driver,epoch:authority.get(driver)==epoch)
            source,leases,truncated=found.source,found.leases[:limit],found.truncated or len(found.leases)>limit

        with self._transaction() as cur:
            row=self._ride(cur,token,ride)
            PostgresReservations._version(row,version,"REQUESTED")
            cur.execute("SELECT clock_timestamp()")
            now=cur.fetchone()[0]
            if row[3]<=now:
                return self._result("PICKUP_WINDOW_CLOSED")
            business=self._business_enabled(cur)
            if not leases and mode=="SCHEDULED" and row[3]>=now+SCHEDULED_LEAD:
                drivers,more=self._scheduled(cur,row,ride,limit,business)
                candidates=[(d,None,min(now+timedelta(minutes=5),row[3])) for d in drivers]
                source,truncated="SCHEDULED_DB",more
            else:
                candidates=[(x.driver,x.version,min(datetime.fromtimestamp(x.expires_ms/1000,timezone.utc),
                                                    row[3])) for x in leases]
            created=0
            # Deterministic driver row lock order across parallel requests.
            for driver,epoch,deadline in sorted(candidates):
                # A competing worker may have already invited this driver.
                cur.execute("SELECT 1 FROM invitation WHERE ride_id=%s AND ride_version=%s AND driver_id=%s",
                            (ride,version,driver))
                if cur.fetchone() is not None:
                    continue
                cur.execute("SELECT dispatch_candidate_allowed(%s,%s,%s,%s,%s,%s)",
                            (ride,version,driver,source,epoch,deadline))
                if not cur.fetchone()[0]:
                    continue
                # The dispatch guard locked ride then driver. Serialize
                # the final business recheck in driver -> business order;
                # advisory preselection deliberately takes no business lock.
                if business:
                    cur.execute("SELECT ride_driver_dispatch_reason_locked(%s::uuid,%s::uuid) IS NULL",(ride,driver))
                    if not cur.fetchone()[0]:
                        continue
                # A candidate-local authority rejection must not poison the
                # batch, nor leave its deferred-FK provenance behind. Unexpected
                # database/integration errors still roll back the entire batch.
                cur.execute("SAVEPOINT dispatch_candidate")
                try:
                    cur.execute("""INSERT INTO dispatch_invitation_provenance
                            (ride_id,ride_version,driver_id,source,discovery_epoch) VALUES (%s,%s,%s,%s,%s)""",
                                (ride,version,driver,source,epoch))
                    cur.execute("""INSERT INTO invitation(ride_id,ride_version,driver_id,expires_at)
                            VALUES (%s,%s,%s,%s)""",(ride,version,driver,deadline))
                except Exception as exc:
                    if getattr(exc,"sqlstate",None)!="RG001" and business_rejection(exc) is None:
                        raise
                    cur.execute("ROLLBACK TO SAVEPOINT dispatch_candidate")
                    cur.execute("RELEASE SAVEPOINT dispatch_candidate")
                    continue
                cur.execute("RELEASE SAVEPOINT dispatch_candidate")
                created+=1
        return self._result(source,created,truncated)
