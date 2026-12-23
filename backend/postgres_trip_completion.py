# SPDX-License-Identifier: AGPL-3.0-only
"""Durable completion/capture journal in test PostgreSQL, not a provider.

Only a separately verified sandbox provider adapter may record capture evidence.
Closing a ride, authorization, captured funds and settled/payout funds differ.
No real card data, network calls, payout, live schema or runtime wiring.
"""
from dataclasses import dataclass
from datetime import datetime

from .postgres_pilot_accounts import _digest, _principal
from .postgres_pilot_lifecycle import _LifecycleCommands
from .postgres_reservations import PostgresReservations, ReservationError, bounded, identifier, instant
from .postgres_trip_start import PAYMENT_SERVICE_ACTOR, PostgresTripStart


@dataclass(frozen=True, slots=True)
class TestCaptureEvidence:
    """Trusted internal evidence declaration; not itself proof of provider verification."""
    reservation_id: str
    authorization_reference: str
    capture_reference: str
    amount_cents: int
    currency: str
    captured_at: datetime


class _CompletionCommands(_LifecycleCommands):
    def _authorize_actor(self, cur, actor, command):
        _, role, linked = _principal(cur, self.digest)
        if actor != linked or command != "complete_ride" or role != "driver":
            raise ReservationError("FORBIDDEN")

    def complete_ride(self, actor, key, ride, version):
        ride, version = identifier(ride), bounded(version,1,2**63-1)
        def action(cur, actor):
            row=self._ride(cur,ride)
            held=self._hold(cur,ride)
            if str(held[1]) != actor:
                raise ReservationError("NOT_FOUND")
            self._version(row,version,"IN_PROGRESS_TEST")
            reservation=str(held[0])
            cur.execute("""SELECT s.started_at FROM trip_start s JOIN active_driver_trip a
                        ON a.reservation_id=s.reservation_id AND a.driver_id=s.driver_id
                        WHERE s.reservation_id=%s AND s.driver_id=%s AND s.started_at<=clock_timestamp()
                        FOR UPDATE OF a""", (reservation,actor))
            if cur.fetchone() is None:
                raise ReservationError("START_REQUIRED")
            # A trip which physically ended must be closed even if the driver's
            # eligibility or authorization has subsequently expired. Neither
            # becomes a successful capture merely by completing a trip.
            cur.execute("INSERT INTO trip_completion(reservation_id) VALUES (%s) RETURNING completed_at", (reservation,))
            completed=cur.fetchone()[0]
            cur.execute("""UPDATE test_payment_authorization SET status=CASE
                        WHEN status='AUTHORIZED_TEST' AND valid_until>%s THEN 'CAPTURE_REQUIRED'
                        ELSE 'CAPTURE_EXCEPTION' END
                        WHERE reservation_id=%s RETURNING status""",(completed,reservation))
            payment=cur.fetchone()
            if payment is None:
                raise ReservationError("PAYMENT_EVIDENCE_MISSING")
            cur.execute("""UPDATE reservation SET status='COMPLETED_TEST',closed_at=%s
                        WHERE id=%s AND status='HELD_TEST'""",(completed,reservation))
            if cur.rowcount != 1:
                raise ReservationError("STALE_RIDE")
            self._advance(cur,ride,version,"COMPLETED_TEST")
            self._event(cur,ride,version+1,actor,"COMPLETED_TEST")
            return {"ride_id":ride,"reservation_id":reservation,"status":"COMPLETED_TEST",
                    "version":version+1,"payment_status":payment[0],"fare_cents":held[3],
                    "currency":"USD","completed_at":completed.isoformat(),"synthetic":True}
        return self._command(actor,"complete_ride",key,[ride,version],action)


class TestCaptureEvidenceStore(PostgresReservations):
    """Persist an already verified capture; never send a provider request."""
    def record(self, ride, evidence):
        if type(evidence) is not TestCaptureEvidence:
            raise ReservationError("INVALID_CAPTURE_EVIDENCE")
        ride=identifier(ride)
        reservation=identifier(evidence.reservation_id)
        authorization=identifier(evidence.authorization_reference)
        capture=identifier(evidence.capture_reference)
        amount=bounded(evidence.amount_cents,1,1000000)
        captured_at=instant(evidence.captured_at)
        if evidence.currency != "USD":
            raise ReservationError("CAPTURE_MISMATCH")
        with self.transaction() as cur:
            row=self._ride(cur,ride)
            if row[1]!="COMPLETED_TEST":
                raise ReservationError("COMPLETION_REQUIRED")
            cur.execute("""SELECT c.completed_at,a.provider_reference,a.fare_cents,a.currency,
                        a.valid_until,a.status FROM trip_completion c JOIN trip_start s USING(reservation_id)
                        JOIN test_payment_authorization a USING(reservation_id)
                        WHERE s.ride_id=%s AND c.reservation_id=%s FOR UPDATE OF a""", (ride,reservation))
            paid=cur.fetchone()
            if paid is None or (str(paid[1]),paid[2],paid[3])!=(authorization,amount,"USD"):
                raise ReservationError("CAPTURE_MISMATCH")
            cur.execute("""SELECT capture_reference,authorization_reference,amount_cents,currency,captured_at
                        FROM capture_journal WHERE reservation_id=%s""", (reservation,))
            prior=cur.fetchone()
            if prior is not None:
                if (str(prior[0]),str(prior[1]),*prior[2:])!=(capture,authorization,amount,"USD",captured_at) or paid[5]!="CAPTURED_TEST":
                    raise ReservationError("CAPTURE_EVIDENCE_CONFLICT")
                return {"reservation_id":reservation,"payment_status":"CAPTURED_TEST","amount_cents":amount,
                        "currency":"USD","synthetic":True}
            if paid[5]!="CAPTURE_REQUIRED":
                raise ReservationError("CAPTURE_NOT_ALLOWED")
            cur.execute("SELECT %s >= %s AND %s < %s AND %s <= clock_timestamp()",
                        (captured_at,paid[0],captured_at,paid[4],captured_at))
            if not cur.fetchone()[0]:
                raise ReservationError("CAPTURE_TIME_INVALID")
            # One journal row yields one balanced debit/credit pair. Exact
            # cents/reference are also bound to the authorization by a FK.
            cur.execute("""INSERT INTO capture_journal
                        (reservation_id,authorization_reference,capture_reference,amount_cents,currency,captured_at)
                        VALUES (%s,%s,%s,%s,'USD',%s) ON CONFLICT DO NOTHING RETURNING reservation_id""",
                        (reservation,authorization,capture,amount,captured_at))
            if cur.fetchone() is None:
                raise ReservationError("CAPTURE_EVIDENCE_CONFLICT")
            cur.execute("UPDATE test_payment_authorization SET status='CAPTURED_TEST' WHERE reservation_id=%s",(reservation,))
            self._event(cur,ride,row[2],PAYMENT_SERVICE_ACTOR,"CAPTURE_RECORDED_TEST")
            return {"reservation_id":reservation,"payment_status":"CAPTURED_TEST","amount_cents":amount,
                    "currency":"USD","synthetic":True}


class PostgresTripCompletion(PostgresTripStart):
    """Session-bound completion and redacted completion status; no payment command."""
    def complete_ride(self,token,key,ride,version):
        digest=_digest(token)
        with self._db.transaction() as cur:
            _,role,actor=_principal(cur,digest)
            if role!="driver":
                raise ReservationError("FORBIDDEN")
        engine=_CompletionCommands(self._db.connect,self._db.schema,digest)
        return engine.complete_ride(actor,key,ride,version)

    def completion_status(self,token,ride):
        digest,ride=_digest(token),identifier(ride)
        with self._db.transaction() as cur:
            _,role,actor=_principal(cur,digest)
            cur.execute("""SELECT r.rider_id,r.status,r.version,s.driver_id,s.reservation_id,
                        c.completed_at,a.fare_cents,a.currency,a.status
                        FROM ride r JOIN trip_start s ON s.ride_id=r.id
                        JOIN trip_completion c USING(reservation_id)
                        JOIN test_payment_authorization a USING(reservation_id)
                        WHERE r.id=%s""",(ride,))
            row=cur.fetchone()
            if row is None or (role=="passenger" and str(row[0])!=actor) or (role=="driver" and str(row[3])!=actor):
                raise ReservationError("NOT_FOUND")
            if role not in ("passenger","driver"):
                raise ReservationError("FORBIDDEN")
            return {"ride_id":ride,"status":row[1],"version":row[2],"reservation_id":str(row[4]),
                    "completed_at":row[5].isoformat(),"fare_cents":row[6],"currency":row[7],
                    "payment_status":row[8],"synthetic":True}
