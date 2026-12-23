# SPDX-License-Identifier: AGPL-3.0-only
"""Durable pickup/start policy in isolated PostgreSQL, with trusted test evidence.

Not a payment provider, HTTP API, release approval or live adapter. The trusted
composition root must verify real provider events in a later integration. The
start transaction never calls a provider or trusts a cache/client payment flag.
"""
from dataclasses import dataclass
from datetime import datetime
import hmac
import re

from .postgres_pilot_accounts import _digest, _principal
from .postgres_pilot_lifecycle import PostgresPilotLifecycle, _LifecycleCommands
from .postgres_reservations import PostgresReservations, ReservationError, bounded, identifier, instant


# Distinguishes a trusted internal evidence event from a passenger/driver action.
PAYMENT_SERVICE_ACTOR = "00000000-0000-0000-0000-000000000179"
_START_ROLES = {"issue_pickup_pin": "passenger", "start_ride": "driver"}
_PIN = re.compile(r"[0-9]{6}")


def _key(secret):
    if type(secret) is not bytes or len(secret) < 32:
        raise ValueError("A stable 32+ byte server pickup key is required")
    return secret


def _mac(secret, purpose, *values):
    # Inputs are canonical UUID strings or exactly six ASCII digits.
    return hmac.digest(secret, (purpose + "|" + "|".join(values)).encode("ascii"), "sha256")


def _code(secret, reservation, key):
    return f"{int.from_bytes(_mac(secret, 'issue', reservation, key), 'big') % 1_000_000:06d}"


@dataclass(frozen=True, slots=True)
class TestAuthorizationEvidence:
    """Only a trusted server-side sandbox/test adapter may construct evidence.

    This type itself is NOT proof of provider verification, authorization or
    credential realm. Never accept it from a passenger or driver request.
    """
    reservation_id: str
    provider_reference: str
    fare_cents: int
    currency: str
    valid_until: datetime


class TestPaymentEvidenceStore(PostgresReservations):
    """Internal-only recording of already validated scope-bound evidence."""
    def record(self, ride, evidence):
        if type(evidence) is not TestAuthorizationEvidence:
            raise ReservationError("INVALID_PAYMENT_EVIDENCE")
        ride = identifier(ride)
        reservation = identifier(evidence.reservation_id)
        reference = identifier(evidence.provider_reference)
        fare = bounded(evidence.fare_cents, 1, 1000000)
        expiry = instant(evidence.valid_until)
        if evidence.currency != "USD":
            raise ReservationError("PAYMENT_MISMATCH")
        with self.transaction() as cur:
            row = self._ride(cur, ride)
            if row[1] not in ("RESERVED_TEST", "ASSIGNED_TEST", "ARRIVED_TEST"):
                raise ReservationError("STALE_RIDE")
            held = _LifecycleCommands._hold(cur, ride)
            if reservation != str(held[0]) or fare != held[3]:
                raise ReservationError("PAYMENT_MISMATCH")
            cur.execute("SELECT clock_timestamp() < %s AND %s >= %s", (expiry, expiry, row[4]))
            if not cur.fetchone()[0]:
                raise ReservationError("PAYMENT_EXPIRED")
            cur.execute("""INSERT INTO test_payment_authorization
                        (reservation_id,ride_id,driver_id,offer_id,fare_cents,currency,provider_reference,valid_until)
                        VALUES (%s,%s,%s,%s,%s,'USD',%s,%s) ON CONFLICT DO NOTHING RETURNING reservation_id""",
                        (reservation,ride,held[1],held[2],fare,reference,expiry))
            if cur.fetchone() is not None:
                self._event(cur, ride, row[2], PAYMENT_SERVICE_ACTOR, "PAYMENT_AUTHORIZED_TEST")
            else:
                cur.execute("""SELECT provider_reference,fare_cents,currency,valid_until,status
                            FROM test_payment_authorization WHERE reservation_id=%s""", (reservation,))
                prior = cur.fetchone()
                if prior is None or (str(prior[0]), *prior[1:]) != (reference,fare,"USD",expiry,"AUTHORIZED_TEST"):
                    raise ReservationError("PAYMENT_EVIDENCE_CONFLICT")
            return {"reservation_id":reservation,"status":"AUTHORIZED_TEST","synthetic":True}


class _StartCommands(_LifecycleCommands):
    def __init__(self, connect, schema, digest, secret):
        super().__init__(connect, schema, digest)
        self.secret = _key(secret)

    def _authorize_actor(self, cur, actor, command):
        _, role, linked = _principal(cur, self.digest)
        if actor != linked or _START_ROLES.get(command) != role:
            raise ReservationError("FORBIDDEN")
        return role

    def issue_pickup_pin(self, actor, key, ride, version):
        key, ride, version = identifier(key), identifier(ride), bounded(version,1,2**63-1)
        def action(cur, actor):
            row = self._ride(cur, ride)
            self._owner(row, actor)
            self._version(row, version, "ARRIVED_TEST")
            held = self._hold(cur, ride)
            self._snapshot(cur, held)
            reservation = str(held[0])
            # Avoid issuing too early to use the code; no automatic reissue on
            # expiry or lockout. The test ride must be recovered/reassigned.
            cur.execute("SELECT clock_timestamp() >= %s - interval '2 minutes' AND clock_timestamp() < %s",
                        (row[3],row[4]))
            if not cur.fetchone()[0]:
                raise ReservationError("PICKUP_WINDOW")
            pin = _code(self.secret, reservation, key)
            verifier = _mac(self.secret, 'verify', reservation, pin).hex()
            cur.execute("""INSERT INTO pickup_pin(reservation_id,issue_key,verifier,expires_at)
                        VALUES (%s,%s,%s,LEAST(%s,clock_timestamp()+interval '10 minutes'))
                        ON CONFLICT DO NOTHING RETURNING expires_at""", (reservation,key,verifier,row[4]))
            inserted = cur.fetchone()
            if inserted is None:
                raise ReservationError("PIN_ALREADY_ISSUED")
            self._event(cur,ride,version,actor,"PICKUP_PIN_ISSUED")
            return {"reservation_id":reservation,"ride_id":ride,"expires_at":inserted[0].isoformat(),
                    "status":"PIN_ISSUED","synthetic":True}
        result = self._command(actor,"issue_pickup_pin",key,[ride,version],action)
        # A stable server key permits the owning passenger to receive an
        # idempotent response without storing the six-digit PIN in receipts.
        # An old receipt is historical; its code may already be invalid.
        return {**result,"pin":_code(self.secret,result["reservation_id"],key)}

    def start_ride(self, actor, key, ride, version, pin):
        ride, version = identifier(ride), bounded(version,1,2**63-1)
        if type(pin) is not str or not _PIN.fullmatch(pin):
            raise ReservationError("INVALID_PIN_FORMAT")
        # A low-entropy PIN must not appear even in a brute-forceable plain
        # payload hash in command_receipt. Keyed digest is domain-separated.
        payload_pin = _mac(self.secret, 'receipt', ride, pin).hex()
        def action(cur, actor):
            row = self._ride(cur, ride)
            held = self._hold(cur, ride)
            if str(held[1]) != actor:
                raise ReservationError("NOT_FOUND")
            self._version(row, version, "ARRIVED_TEST")
            snap = self._snapshot(cur, held)
            reservation = str(held[0])
            cur.execute("SELECT clock_timestamp() >= %s AND clock_timestamp() < %s", (row[3],row[4]))
            if not cur.fetchone()[0]:
                raise ReservationError("PICKUP_WINDOW")
            self._driver(cur, actor, row[3], row[4], row[5])
            self._vehicle(cur, snap[0], actor, row)
            cur.execute("SELECT 1 FROM active_driver_trip WHERE driver_id=%s", (actor,))
            if cur.fetchone() is not None:
                raise ReservationError("DRIVER_ALREADY_STARTED")
            cur.execute("""SELECT 1 FROM test_payment_authorization WHERE reservation_id=%s
                        AND status='AUTHORIZED_TEST' AND valid_until > clock_timestamp() AND valid_until >= %s
                        FOR UPDATE""", (reservation,row[4]))
            if cur.fetchone() is None:
                raise ReservationError("PAYMENT_REQUIRED")
            cur.execute("""SELECT verifier,attempts,expires_at > clock_timestamp(),consumed_at,revoked_at
                        FROM pickup_pin WHERE reservation_id=%s FOR UPDATE""", (reservation,))
            gate = cur.fetchone()
            if gate is None or not gate[2] or gate[3] is not None or gate[4] is not None:
                raise ReservationError("PIN_UNAVAILABLE")
            if gate[1] >= 5:
                raise ReservationError("PIN_LOCKED")
            if not hmac.compare_digest(gate[0], _mac(self.secret,'verify',reservation,pin).hex()):
                cur.execute("UPDATE pickup_pin SET attempts=attempts+1 WHERE reservation_id=%s", (reservation,))
                # Commit failed attempt and safe receipt; throwing here would
                # roll back the brute-force counter. Same key replays once.
                return {"ride_id":ride,"version":version,"status":"PIN_DENIED","synthetic":True}
            # Recheck time-sensitive conditions after all locks and before writes.
            cur.execute("""SELECT clock_timestamp() < %s AND EXISTS(SELECT 1 FROM pickup_pin
                        WHERE reservation_id=%s AND expires_at > clock_timestamp()) AND EXISTS(
                        SELECT 1 FROM test_payment_authorization WHERE reservation_id=%s
                        AND status='AUTHORIZED_TEST' AND valid_until > clock_timestamp())""", (row[4],reservation,reservation))
            if not cur.fetchone()[0]:
                raise ReservationError("START_GATE_EXPIRED")
            cur.execute("UPDATE pickup_pin SET consumed_at=clock_timestamp() WHERE reservation_id=%s",(reservation,))
            cur.execute("""INSERT INTO trip_start(reservation_id,ride_id,driver_id,offer_id,fare_cents)
                        VALUES (%s,%s,%s,%s,%s)""", (reservation,ride,actor,held[2],held[3]))
            self._advance(cur,ride,version,"IN_PROGRESS_TEST")
            self._event(cur,ride,version+1,actor,"IN_PROGRESS_TEST")
            return {"ride_id":ride,"reservation_id":reservation,"version":version+1,
                    "status":"IN_PROGRESS_TEST","synthetic":True}
        return self._command(actor,"start_ride",key,[ride,version,payload_pin],action)


class PostgresTripStart(PostgresPilotLifecycle):
    """Isolated session facade; pre-start commands inherited unchanged."""
    def __init__(self, connect, schema, *, pickup_key):
        super().__init__(connect, schema)
        self._pickup_key = _key(pickup_key)

    def _pickup(self, token, command, *args):
        digest = _digest(token)
        with self._db.transaction() as cur:
            _, role, actor = _principal(cur, digest)
            if _START_ROLES.get(command) != role:
                raise ReservationError("FORBIDDEN")
        engine = _StartCommands(self._db.connect,self._db.schema,digest,self._pickup_key)
        return getattr(engine,command)(actor,*args)

    def issue_pickup_pin(self, token, key, ride, version):
        return self._pickup(token,"issue_pickup_pin",key,ride,version)

    def start_ride(self, token, key, ride, version, pin):
        return self._pickup(token,"start_ride",key,ride,version,pin)
