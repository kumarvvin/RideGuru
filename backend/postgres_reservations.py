# SPDX-License-Identifier: AGPL-3.0-only
"""P1a: isolated PostgreSQL synthetic reservation storage, not an HTTP service.

All caller IDs come from a trusted test harness. Authentication/identity, route
buffers, booking policy, payment holds and actual driver verification belong to
later adapters. A HELD_TEST reservation is not a confirmed ride.
"""
from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
from uuid import UUID, uuid4


class ReservationError(Exception):
    """A bounded domain error; no raw database details exposed."""
    def __init__(self, code):
        self.code = code
        super().__init__(code)


# Explicit domain contract with the driver-business migration (#189).
# Never return arbitrary database diagnostic text to a caller.
_BUSINESS_REJECTIONS = frozenset({
    "PREFERRED_DRIVER", "OWN_CUSTOMERS_ONLY", "OUTSIDE_WORKING_HOURS",
    "BUFFER", "DAILY_LIMIT",
})


def business_rejection(exc):
    if getattr(exc,"sqlstate",None)!="RGB01":
        return None
    reason = getattr(getattr(exc,"diag",None),"message_primary",None)
    return reason if reason in _BUSINESS_REJECTIONS else None


def identifier(value):
    try:
        return str(UUID(str(value)))
    except (TypeError, ValueError, AttributeError):
        raise ReservationError("INVALID_ID") from None


def instant(value):
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ReservationError("INVALID_TIME")
    return value.astimezone(timezone.utc)


def bounded(value, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ReservationError("INVALID_NUMBER")
    return value


def fingerprint(payload):
    return sha256(json.dumps(payload, sort_keys=True, separators=(",", ":"),
                            allow_nan=False).encode("utf-8")).hexdigest()


def schema_name(name):
    # Deliberately test-only: no public or production schema can be selected.
    if not isinstance(name, str) or not re.fullmatch(r"rg_test_[a-z0-9_]{1,40}", name):
        raise ValueError("A dedicated synthetic test schema is required")
    return name


MIGRATIONS = Path(__file__).with_name("pg_migrations")
MIGRATION_LOCK = 740166200


class PostgresReservations:
    def __init__(self, connect, schema):
        self.connect = connect
        self.schema = schema_name(schema)

    @contextmanager
    def transaction(self, setup=False):
        # connect() must supply a fresh, dedicated, non-autocommit connection.
        # A future pool needs its own checkout/return lifecycle.
        conn = self.connect()
        committed = False
        try:
            if conn.autocommit:
                raise RuntimeError("Transactions required")
            with conn.cursor() as cur:
                cur.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
                cur.execute("SET LOCAL statement_timeout = '15s'")
                cur.execute("SET LOCAL lock_timeout = '5s'")
                if not setup:
                    cur.execute(f'SET LOCAL search_path TO "{self.schema}", public')
                yield cur
            conn.commit()
            committed = True
        except BaseException:
            # Rollback may itself fail on a broken connection. Do not replace
            # the original exception or emit raw database diagnostics.
            try:
                if not conn.closed and not conn.autocommit:
                    conn.rollback()
            except BaseException:
                pass
            raise
        finally:
            # psycopg's connection context manager may skip close() when
            # commit raises (e.g. a deferred constraint violation).
            try:
                if not conn.closed:
                    conn.close()
            except BaseException:
                if committed:
                    raise
                # Preserve the original body/commit error.

    def migrate(self, directory=MIGRATIONS):
        migrations = sorted(Path(directory).glob("*.sql"))
        if not migrations or any(not re.fullmatch(r"[0-9]{3}_[a-z0-9_]+\.sql", p.name)
                                 for p in migrations):
            raise RuntimeError("Invalid migration inventory")
        if [int(p.name[:3]) for p in migrations] != list(range(1, len(migrations) + 1)):
            raise RuntimeError("Migration versions must be contiguous")
        expected = {p.name: sha256(p.read_bytes()).hexdigest() for p in migrations}
        with self.transaction(setup=True) as cur:
            cur.execute("SELECT pg_advisory_xact_lock(%s)", (MIGRATION_LOCK,))
            cur.execute("SELECT 1 FROM pg_namespace WHERE nspname=%s", (self.schema,))
            if cur.fetchone() is None:
                cur.execute(f'CREATE SCHEMA "{self.schema}"')
                cur.execute(f'CREATE TABLE "{self.schema}".schema_migration ('
                            'name text PRIMARY KEY, sha256 text NOT NULL, '
                            'applied_at timestamptz NOT NULL DEFAULT clock_timestamp())')
            else:
                cur.execute("SELECT to_regclass(%s)", (self.schema + ".schema_migration",))
                if cur.fetchone()[0] is None:
                    raise RuntimeError("Refusing to adopt unrecognized schema")
            cur.execute(f'SET LOCAL search_path TO "{self.schema}", public')
            cur.execute("SELECT name,sha256 FROM schema_migration ORDER BY name")
            applied = dict(cur.fetchall())
            if list(applied) != list(expected)[:len(applied)] or any(
                    expected.get(name) != digest for name,digest in applied.items()):
                raise RuntimeError("Migration checksum/order mismatch")
            for p in migrations[len(applied):]:
                cur.execute(p.read_text(encoding="utf-8"), prepare=False)
                cur.execute("INSERT INTO schema_migration(name,sha256) VALUES (%s,%s)",
                            (p.name, expected[p.name]))

    def _authorize_actor(self, cur, actor, command):
        # P1a accepts trusted fixture actors only. Session-bound adapters override
        # this inside the transaction, including before a replay is returned.
        pass

    def _command(self, actor, command, key, payload, action):
        actor, key = identifier(actor), identifier(key)
        digest = fingerprint(payload)
        try:
            with self.transaction() as cur:
                self._authorize_actor(cur, actor, command)
                cur.execute("""INSERT INTO command_receipt(actor_id,command,idempotency_key,payload_sha256)
                    VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING actor_id""",
                            (actor,command,key,digest))
                inserted = cur.fetchone() is not None
                if not inserted:
                    cur.execute("""SELECT payload_sha256,response FROM command_receipt
                        WHERE actor_id=%s AND command=%s AND idempotency_key=%s""",
                                (actor,command,key))
                    prior, response = cur.fetchone()
                    if prior != digest:
                        raise ReservationError("IDEMPOTENCY_MISMATCH")
                    if response is None:
                        raise RuntimeError("Incomplete committed command receipt")
                    return response
                result = action(cur, actor)
                cur.execute("""UPDATE command_receipt SET response=%s::jsonb
                    WHERE actor_id=%s AND command=%s AND idempotency_key=%s""",
                            (json.dumps(result),actor,command,key))
                return result
        except Exception as exc:
            # Constraints are the last line of defense even across independent workers.
            code = getattr(exc, "sqlstate", None)
            if code == "RG001":
                raise ReservationError("DISPATCH_STALE") from None
            if code == "RGB01":
                raise ReservationError(business_rejection(exc) or "BUSINESS_RULES") from None
            if code in ("23P01", "23505"):
                raise ReservationError("RESERVATION_CONFLICT") from None
            if code in ("40001", "40P01", "55P03", "57014"):
                raise ReservationError("RETRY_SAME_KEY") from None
            raise

    @staticmethod
    def _event(cur, ride, version, actor, kind):
        event_id = str(uuid4())
        cur.execute("""INSERT INTO audit_event(id,ride_id,ride_version,actor_id,kind)
                       VALUES (%s,%s,%s,%s,%s)""", (event_id,ride,version,actor,kind))
        cur.execute("INSERT INTO outbox(event_id) VALUES (%s)", (event_id,))

    @staticmethod
    def _ride(cur, ride):
        cur.execute("""SELECT rider_id,status,version,window_start,window_end,seats
                       FROM ride WHERE id=%s FOR UPDATE""", (ride,))
        result = cur.fetchone()
        if result is None:
            raise ReservationError("NOT_FOUND")
        return result

    @staticmethod
    def _owner(row, actor):
        if str(row[0]) != actor:
            raise ReservationError("NOT_FOUND")

    @staticmethod
    def _version(row, version, status):
        if row[2] != version or row[1] != status:
            raise ReservationError("STALE_RIDE")

    @staticmethod
    def _driver(cur, driver, start, end, seats):
        # Lock driver profile to serialize eligibility/availability updates.
        cur.execute("""SELECT eligible AND verified_until >= %s AND available_from <= %s
                       AND available_until >= %s AND seat_capacity >= %s
                       FROM driver WHERE id=%s FOR UPDATE""", (end,start,end,seats,driver))
        row = cur.fetchone()
        if row is None or not row[0]:
            raise ReservationError("DRIVER_INELIGIBLE")

    @staticmethod
    def _request_window(start, end, seats):
        start, end = instant(start), instant(end)
        seats = bounded(seats,1,6)
        if end <= start or (end-start).total_seconds() > 86400:
            raise ReservationError("INVALID_WINDOW")
        return start,end,seats

    @staticmethod
    def _create_ride(cur, rider, start, end, seats):
        """Internal only: caller owns authorization and command receipt.

        Used inside the caller's existing transaction, including an atomic
        business proposal confirmation. Never commits or opens a connection.
        """
        rider = identifier(rider)
        start,end,seats = PostgresReservations._request_window(start,end,seats)
        cur.execute("SELECT 1 FROM rider WHERE id=%s",(rider,))
        if cur.fetchone() is None:
            raise ReservationError("NOT_FOUND")
        cur.execute("SELECT clock_timestamp() < %s",(start,))
        if not cur.fetchone()[0]:
            raise ReservationError("INVALID_WINDOW")
        ride = str(uuid4())
        cur.execute("""INSERT INTO ride(id,rider_id,service_type,window_start,window_end,seats)
            VALUES (%s,%s,'AIRPORT_TRANSFER',%s,%s,%s)""",(ride,rider,start,end,seats))
        PostgresReservations._event(cur,ride,1,rider,"REQUESTED")
        return {"ride_id":ride,"version":1,"status":"REQUESTED"}

    def request(self, rider, key, start, end, seats):
        start,end,seats = self._request_window(start,end,seats)
        def action(cur, actor):
            return self._create_ride(cur,actor,start,end,seats)
        return self._command(rider,"request",key,[start.isoformat(),end.isoformat(),seats],action)

    def offer(self, driver, key, ride, version, fare_cents):
        ride = identifier(ride)
        version, fare_cents = bounded(version,1,2**63-1), bounded(fare_cents,1,1000000)
        def action(cur, actor):
            row = self._ride(cur,ride)
            cur.execute("""SELECT expires_at FROM invitation WHERE ride_id=%s AND ride_version=%s
                           AND driver_id=%s AND expires_at > clock_timestamp() FOR UPDATE""",
                        (ride,version,actor))
            invite = cur.fetchone()
            if invite is None:
                raise ReservationError("NOT_FOUND")
            self._version(row,version,"REQUESTED")
            self._driver(cur,actor,row[3],row[4],row[5])
            offer = str(uuid4())
            cur.execute("""INSERT INTO offer(id,ride_id,ride_version,driver_id,fare_cents,expires_at)
                SELECT %s,%s,%s,%s,%s,LEAST(%s,clock_timestamp()+interval '5 minutes',%s)
                WHERE clock_timestamp() < LEAST(%s,%s) RETURNING id""",
                        (offer,ride,version,actor,fare_cents,invite[0],row[3],invite[0],row[3]))
            if cur.fetchone() is None:
                raise ReservationError("OFFER_EXPIRED")
            self._event(cur,ride,version,actor,"OFFERED")
            return {"offer_id":offer,"ride_id":ride,"version":version,"fare_cents":fare_cents}
        return self._command(driver,"offer",key,[ride,version,fare_cents],action)

    def decline_invitation(self, driver, key, ride, version):
        """Decline an unbid current invitation, without affecting the ride."""
        ride, version = identifier(ride), bounded(version, 1, 2**63-1)
        def action(cur, actor):
            row = self._ride(cur, ride)
            cur.execute("""SELECT expires_at FROM invitation WHERE ride_id=%s
                           AND ride_version=%s AND driver_id=%s
                           AND expires_at>clock_timestamp() FOR UPDATE""", (ride,version,actor))
            if cur.fetchone() is None:
                raise ReservationError("NOT_FOUND")
            self._version(row, version, "REQUESTED")
            cur.execute("""SELECT EXISTS (SELECT 1 FROM offer WHERE ride_id=%s
                               AND ride_version=%s AND driver_id=%s),
                               EXISTS (SELECT 1 FROM invitation_decline WHERE ride_id=%s
                               AND ride_version=%s AND driver_id=%s)""",
                        (ride,version,actor,ride,version,actor))
            offered, declined = cur.fetchone()
            if offered or declined:
                raise ReservationError("DISPATCH_STALE")
            cur.execute("""INSERT INTO invitation_decline(ride_id,ride_version,driver_id)
                           VALUES (%s,%s,%s) RETURNING declined_at""", (ride,version,actor))
            declined_at = cur.fetchone()[0]
            self._event(cur, ride, version, actor, "INVITATION_DECLINED")
            return {"ride_id":ride,"version":version,"status":"DECLINED",
                    "declined_at":declined_at.isoformat(),"synthetic":True}
        return self._command(driver,"decline_invitation",key,[ride,version],action)

    def set_dropoff(self, rider, key, ride, version, dropoff):
        """Set an immutable coarse test destination before any invitation."""
        from .local_routing import POINTS
        ride, version = identifier(ride), bounded(version, 1, 2**63-1)
        if type(dropoff) is not str or dropoff not in POINTS:
            raise ReservationError("INVALID_FIELDS")
        def action(cur, actor):
            row = self._ride(cur, ride)
            self._owner(row, actor)
            self._version(row, version, "REQUESTED")
            cur.execute("""SELECT EXISTS (SELECT 1 FROM invitation WHERE ride_id=%s),
                           EXISTS (SELECT 1 FROM fixture_ride_itinerary WHERE ride_id=%s)""", (ride,ride))
            if any(cur.fetchone()):
                raise ReservationError("DISPATCH_STALE")
            cur.execute("""INSERT INTO fixture_ride_itinerary(ride_id,ride_version,dropoff_catalog)
                           VALUES (%s,%s,%s)""", (ride,version,dropoff))
            self._event(cur,ride,version,actor,"DROPOFF_SET")
            return {"ride_id":ride,"version":version,"dropoff":dropoff,"synthetic":True}
        return self._command(rider,"set_dropoff",key,[ride,version,dropoff],action)

    def set_readiness(self, rider, key, ride, version, state):
        """Record the passenger's own readiness for the current pre-start assignment."""
        ride, version = identifier(ride), bounded(version, 1, 2**63-1)
        if type(state) is not str or state not in ("COMING_OUT","AT_CAR"):
            raise ReservationError("INVALID_FIELDS")
        def action(cur, actor):
            row = self._ride(cur,ride)
            self._owner(row,actor)
            if row[1] not in ("ASSIGNED_TEST","ARRIVED_TEST") or row[2]!=version:
                raise ReservationError("STALE_RIDE")
            cur.execute("""SELECT h.id FROM reservation h JOIN synthetic_assignment_snapshot a
                             ON a.reservation_id=h.id
                           WHERE h.ride_id=%s AND h.status='HELD_TEST' FOR UPDATE OF h""",(ride,))
            held=cur.fetchone()
            if held is None:
                raise ReservationError("NOT_FOUND")
            cur.execute("""INSERT INTO fixture_passenger_readiness(reservation_id,ride_version,state)
                           VALUES (%s,%s,%s) ON CONFLICT (reservation_id) DO UPDATE
                           SET ride_version=EXCLUDED.ride_version,state=EXCLUDED.state
                           RETURNING updated_at""",(held[0],version,state))
            updated=cur.fetchone()[0]
            self._event(cur,ride,version,actor,"READINESS_SET")
            return {"ride_id":ride,"version":version,"state":state,
                    "updated_at":updated.isoformat(),"synthetic":True}
        return self._command(rider,"set_readiness",key,[ride,version,state],action)

    def reserve(self, rider, key, ride, version, offer):
        ride, offer = identifier(ride), identifier(offer)
        version = bounded(version,1,2**63-1)
        def action(cur, actor):
            row = self._ride(cur,ride)
            self._owner(row,actor)
            self._version(row,version,"REQUESTED")
            cur.execute("""SELECT driver_id,fare_cents,expires_at FROM offer
                WHERE id=%s AND ride_id=%s AND ride_version=%s""", (offer,ride,version))
            selected = cur.fetchone()
            if selected is None:
                raise ReservationError("NOT_FOUND")
            driver, cents, expires = selected
            self._driver(cur,driver,row[3],row[4],row[5])
            cur.execute("""SELECT 1 FROM invitation WHERE ride_id=%s AND ride_version=%s
                           AND driver_id=%s AND expires_at > clock_timestamp() FOR UPDATE""",
                        (ride,version,driver))
            if cur.fetchone() is None:
                raise ReservationError("OFFER_EXPIRED")
            rid = str(uuid4())
            cur.execute("""INSERT INTO reservation(id,ride_id,offer_id,driver_id,ride_version,
                           fare_cents,window_start,window_end,status)
                SELECT %s,%s,%s,%s,%s,%s,%s,%s,'HELD_TEST'
                WHERE clock_timestamp() < LEAST(%s,%s) RETURNING id""",
                        (rid,ride,offer,driver,version,cents,row[3],row[4],expires,row[3]))
            if cur.fetchone() is None:
                raise ReservationError("OFFER_EXPIRED")
            cur.execute("UPDATE ride SET status='RESERVED_TEST',version=version+1 WHERE id=%s", (ride,))
            self._event(cur,ride,version+1,actor,"RESERVED_TEST")
            return {"ride_id":ride,"reservation_id":rid,"version":version+1,
                    "status":"RESERVED_TEST","fare_cents":cents,"synthetic":True}
        return self._command(rider,"reserve",key,[ride,version,offer],action)

    def release(self, driver, key, ride, version):
        ride = identifier(ride)
        version = bounded(version,1,2**63-1)
        def action(cur, actor):
            row = self._ride(cur,ride)
            cur.execute("""SELECT 1 FROM reservation WHERE ride_id=%s AND driver_id=%s
                           AND status='HELD_TEST'""", (ride,actor))
            if cur.fetchone() is None:
                raise ReservationError("NOT_FOUND")
            self._version(row,version,"RESERVED_TEST")
            cur.execute("""UPDATE reservation SET status='RELEASED',closed_at=clock_timestamp()
                WHERE ride_id=%s AND driver_id=%s AND status='HELD_TEST' RETURNING id""",
                        (ride,actor))
            if cur.fetchone() is None:
                raise ReservationError("NOT_FOUND")
            cur.execute("UPDATE ride SET status='REQUESTED',version=version+1 WHERE id=%s", (ride,))
            self._event(cur,ride,version+1,actor,"RELEASED")
            return {"ride_id":ride,"version":version+1,"status":"REQUESTED"}
        return self._command(driver,"release",key,[ride,version],action)

    def cancel(self, rider, key, ride, version):
        ride = identifier(ride)
        version = bounded(version,1,2**63-1)
        def action(cur, actor):
            row = self._ride(cur,ride)
            self._owner(row,actor)
            if row[2]!=version or row[1] not in ("REQUESTED","RESERVED_TEST"):
                raise ReservationError("STALE_RIDE")
            cur.execute("""UPDATE reservation SET status='CANCELED',closed_at=clock_timestamp()
                WHERE ride_id=%s AND status='HELD_TEST'""", (ride,))
            if cur.rowcount != int(row[1]=="RESERVED_TEST"):
                raise RuntimeError("Inconsistent active reservation")
            cur.execute("UPDATE ride SET status='CANCELED',version=version+1 WHERE id=%s", (ride,))
            self._event(cur,ride,version+1,actor,"CANCELED")
            return {"ride_id":ride,"version":version+1,"status":"CANCELED"}
        return self._command(rider,"cancel",key,[ride,version],action)

    def history(self, rider, limit=20, before=None):
        rider, limit = identifier(rider), bounded(limit,1,100)
        with self.transaction() as cur:
            self._authorize_actor(cur, rider, "history")
            cur.execute("SELECT 1 FROM rider WHERE id=%s", (rider,))
            if cur.fetchone() is None:
                raise ReservationError("NOT_FOUND")
            sql = """SELECT id,created_at,status,version FROM ride WHERE rider_id=%s"""
            params = [rider]
            if before is not None:
                if not isinstance(before,(tuple,list)) or len(before)!=2:
                    raise ReservationError("INVALID_CURSOR")
                sql += " AND (created_at,id) < (%s,%s)"
                params.extend([instant(before[0]),identifier(before[1])])
            cur.execute(sql+" ORDER BY created_at DESC,id DESC LIMIT %s", (*params,limit))
            return [{"ride_id":str(r[0]),"created_at":r[1],"status":r[2],"version":r[3]}
                    for r in cur.fetchall()]
