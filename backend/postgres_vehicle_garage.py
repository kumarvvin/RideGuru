# SPDX-License-Identifier: AGPL-3.0-only
"""Synthetic vehicle garage (#234): driver registrations and renewals, independent staff review.

A driver submits a new vehicle or a renewal; neither changes dispatch until a staff member with
`drivers.verify` decides it, once, with an audited reason. Approval creates (or extends) the real
`synthetic_vehicle` row the canonical dispatch and hold rules already use. Booked history keeps the
label captured at assignment (migration 015).
"""
from datetime import timedelta
import re
from uuid import uuid4

from .postgres_pilot_accounts import _digest, _principal
from .postgres_reservations import PostgresReservations, ReservationError, bounded, identifier
from .postgres_staff_access import PostgresStaffAccess, _reason

# Synthetic review policy: an approval grants one year of verification from the later of now and
# the current expiry. It is test evidence, not a real inspection or insurance check.
VALIDITY = timedelta(days=365)
EXPIRING = timedelta(days=14)
KINDS = ("REGISTRATION", "RENEWAL")
DECISIONS = ("APPROVED", "REJECTED")


MAX_PAGE = 32
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ./&+'()-]*")
_PLATE = re.compile(r"TEST[A-Z0-9]{1,4}")


def _vehicle_name(value, max_length):
    if not isinstance(value, str) or len(value) > max_length:
        raise ReservationError("INVALID_VEHICLE_DETAILS")
    value = value.strip()
    if not _NAME.fullmatch(value):
        raise ReservationError("INVALID_VEHICLE_DETAILS")
    return value


class PostgresVehicleGarage:
    """Store pending registrations without creating or changing an eligible vehicle."""

    def __init__(self, connect, schema):
        self._db = PostgresReservations(connect, schema)
        self._staff = PostgresStaffAccess(connect, schema)

    @staticmethod
    def _driver(cur, token):
        _, role, driver = _principal(cur, _digest(token))
        if role != "driver":
            raise ReservationError("FORBIDDEN")
        return driver

    def submit_registration(self, token, key, *, make, model, plate, seats):
        key = identifier(key)
        make = _vehicle_name(make, 30).upper()
        model = _vehicle_name(model, 40)
        if not isinstance(plate, str) or len(plate) > 8 or not plate.isascii():
            raise ReservationError("INVALID_FIXTURE_PLATE")
        plate = plate.strip().upper()
        if not _PLATE.fullmatch(plate):
            raise ReservationError("INVALID_FIXTURE_PLATE")
        seats = bounded(seats, 1, 6)
        fields = (make, model, plate, seats)

        with self._db.transaction() as cur:
            driver = self._driver(cur, token)
            # Serialize retries by owner. The plate uniqueness constraint also
            # handles overlapping submissions by different drivers.
            cur.execute("SELECT id FROM driver WHERE id=%s FOR UPDATE", (driver,))
            cur.execute("""SELECT id, make, model, plate, seats
                           FROM fixture_vehicle_registration
                           WHERE driver_id=%s AND idempotency_key=%s""", (driver, key))
            recorded = cur.fetchone()
            if recorded is not None:
                if recorded[1:] != fields:
                    raise ReservationError("IDEMPOTENCY_MISMATCH")
                registration_id = recorded[0]
            else:
                cur.execute("""INSERT INTO fixture_vehicle_registration
                               (id, driver_id, idempotency_key, make, model, plate, seats)
                               VALUES (%s,%s,%s,%s,%s,%s,%s)
                               ON CONFLICT (plate) DO NOTHING RETURNING id""",
                            (uuid4(), driver, key, *fields))
                inserted = cur.fetchone()
                if inserted is None:
                    raise ReservationError("FIXTURE_PLATE_IN_USE")
                registration_id = inserted[0]

        return {"registration_id": str(registration_id), "status": "PENDING_REVIEW", "synthetic": True}

    def list_registrations(self, token, *, limit=20):
        limit = bounded(limit, 1, MAX_PAGE)
        with self._db.transaction() as cur:
            driver = self._driver(cur, token)
            rows = self._registrations(cur, driver, limit + 1)
        return {
            "registrations": rows[:limit],
            "truncated": len(rows) > limit,
            "synthetic": True,
        }

    # ---------- reads ----------
    @staticmethod
    def _registrations(cur, driver, limit):
        cur.execute("""SELECT g.id, g.make, g.model, g.plate, g.seats, g.submitted_at,
                              r.decision, r.reason, r.vehicle_id, r.decided_at
                       FROM fixture_vehicle_registration g
                       LEFT JOIN fixture_vehicle_review r ON r.registration_id = g.id
                       WHERE g.driver_id=%s ORDER BY g.submitted_at DESC, g.id DESC LIMIT %s""", (driver, limit))
        return [{"registration_id": str(r[0]), "make": r[1], "model": r[2], "plate": r[3], "seats": r[4],
                 "submitted_at": r[5].isoformat(), "status": r[6] or "PENDING_REVIEW",
                 "decision_reason": r[7], "vehicle_id": str(r[8]) if r[8] else None,
                 "decided_at": r[9].isoformat() if r[9] else None} for r in cur.fetchall()]

    def garage(self, token):
        """The driver's own vehicles (readiness, expiry, holds, renewal state) and registrations."""
        with self._db.transaction() as cur:
            driver = self._driver(cur, token)
            cur.execute("SELECT clock_timestamp()")
            now = cur.fetchone()[0]
            cur.execute("""SELECT v.id, v.seat_capacity, v.ready, v.verified_until,
                                  driver_dispatch_blocked(v.driver_id, v.id),
                                  p.make, p.model, p.plate,
                                  n.evidence_version, n.submitted_at, rv.decision, rv.reason, rv.decided_at
                           FROM synthetic_vehicle v
                           LEFT JOIN fixture_vehicle_profile p ON p.vehicle_id = v.id
                           LEFT JOIN LATERAL (SELECT * FROM fixture_vehicle_renewal n WHERE n.vehicle_id = v.id
                                              ORDER BY n.evidence_version DESC LIMIT 1) n ON true
                           LEFT JOIN fixture_vehicle_review rv ON rv.renewal_id = n.id
                           WHERE v.driver_id=%s ORDER BY v.id LIMIT %s""", (driver, MAX_PAGE))
            vehicles = []
            for v in cur.fetchall():
                expired = v[3] <= now
                renewal = None if v[8] is None else {
                    "evidence_version": v[8], "submitted_at": v[9].isoformat(),
                    "status": v[10] or "PENDING_REVIEW", "decision_reason": v[11],
                    "decided_at": v[12].isoformat() if v[12] else None}
                vehicles.append({
                    "vehicle_id": str(v[0]), "seats": v[1], "ready": v[2], "verified_until": v[3].isoformat(),
                    "verification_expired": expired, "expiring_soon": not expired and v[3] <= now + EXPIRING,
                    "on_hold": v[4], "dispatchable": bool(v[2] and not expired and not v[4]),
                    "details_available": v[5] is not None, "make": v[5], "model": v[6], "plate": v[7],
                    "renewal": renewal,
                    "can_renew": renewal is None or renewal["status"] != "PENDING_REVIEW"})
            registrations = self._registrations(cur, driver, MAX_PAGE)
        return {"vehicles": vehicles, "registrations": registrations, "as_of": now.isoformat(), "synthetic": True}

    # ---------- renewal ----------
    def request_renewal(self, token, key, vehicle):
        key, vehicle = identifier(key), identifier(vehicle)
        with self._db.transaction() as cur:
            driver = self._driver(cur, token)
            cur.execute("SELECT id FROM driver WHERE id=%s FOR UPDATE", (driver,))
            cur.execute("""SELECT vehicle_id, evidence_version, id FROM fixture_vehicle_renewal
                           WHERE driver_id=%s AND idempotency_key=%s""", (driver, key))
            prior = cur.fetchone()
            if prior is not None:
                if str(prior[0]) != vehicle:
                    raise ReservationError("IDEMPOTENCY_MISMATCH")
                return {"renewal_id": str(prior[2]), "vehicle_id": vehicle, "evidence_version": prior[1],
                        "status": "PENDING_REVIEW", "synthetic": True}
            cur.execute("SELECT 1 FROM synthetic_vehicle WHERE id=%s AND driver_id=%s FOR UPDATE", (vehicle, driver))
            if cur.fetchone() is None:
                raise ReservationError("NOT_FOUND")           # a foreign vehicle looks like a missing one
            cur.execute("""SELECT n.evidence_version, rv.id FROM fixture_vehicle_renewal n
                           LEFT JOIN fixture_vehicle_review rv ON rv.renewal_id = n.id
                           WHERE n.vehicle_id=%s ORDER BY n.evidence_version DESC LIMIT 1""", (vehicle,))
            latest = cur.fetchone()
            if latest is not None and latest[1] is None:
                raise ReservationError("RENEWAL_PENDING")
            version = (latest[0] if latest else 0) + 1
            renewal = uuid4()
            cur.execute("""INSERT INTO fixture_vehicle_renewal (id, driver_id, vehicle_id, idempotency_key, evidence_version)
                           VALUES (%s,%s,%s,%s,%s)""", (renewal, driver, vehicle, key, version))
        # The vehicle keeps its current validity until a decision or its original expiry.
        return {"renewal_id": str(renewal), "vehicle_id": vehicle, "evidence_version": version,
                "status": "PENDING_REVIEW", "synthetic": True}

    # ---------- staff review ----------
    def review_queue(self, token, limit=20):
        limit = bounded(limit, 1, MAX_PAGE)
        with self._db.transaction() as cur:
            _, _, caps, _ = self._staff._caller(cur, token)
            if "drivers.verify" not in caps:
                raise ReservationError("FORBIDDEN")
            cur.execute("""SELECT 'REGISTRATION', g.id, g.driver_id, 1, g.make, g.model, g.plate, g.seats,
                                  NULL::uuid, NULL::timestamptz, g.submitted_at
                           FROM fixture_vehicle_registration g
                           WHERE NOT EXISTS (SELECT 1 FROM fixture_vehicle_review r WHERE r.registration_id = g.id)
                           UNION ALL
                           SELECT 'RENEWAL', n.id, n.driver_id, n.evidence_version, p.make, p.model, p.plate,
                                  v.seat_capacity, v.id, v.verified_until, n.submitted_at
                           FROM fixture_vehicle_renewal n JOIN synthetic_vehicle v ON v.id = n.vehicle_id
                           LEFT JOIN fixture_vehicle_profile p ON p.vehicle_id = v.id
                           WHERE NOT EXISTS (SELECT 1 FROM fixture_vehicle_review r WHERE r.renewal_id = n.id)
                             AND n.evidence_version = (SELECT max(m.evidence_version) FROM fixture_vehicle_renewal m
                                                       WHERE m.vehicle_id = n.vehicle_id)
                           ORDER BY 11, 2 LIMIT %s""", (limit + 1,))
            rows = cur.fetchall()
        return {"items": [{"kind": r[0], "subject_id": str(r[1]), "driver_id": str(r[2]), "evidence_version": r[3],
                           "make": r[4], "model": r[5], "plate": r[6], "seats": r[7],
                           "vehicle_id": str(r[8]) if r[8] else None,
                           "current_verified_until": r[9].isoformat() if r[9] else None,
                           "submitted_at": r[10].isoformat()} for r in rows[:limit]],
                "truncated": len(rows) > limit, "synthetic": True}

    def review(self, token, key, kind, subject, evidence_version, decision, reason):
        if kind not in KINDS or decision not in DECISIONS:
            raise ReservationError("INVALID_REVIEW")
        subject = identifier(subject)
        evidence_version = bounded(evidence_version, 1, 100000)
        reason = _reason(reason)
        payload = {"kind": kind, "subject": subject, "evidence_version": evidence_version,
                   "decision": decision, "reason": reason}

        def act(cur, actor):
            if kind == "REGISTRATION":
                cur.execute("SELECT driver_id, make, model, plate, seats FROM fixture_vehicle_registration WHERE id=%s",
                            (subject,))
                reg = cur.fetchone()
                if reg is None:
                    raise ReservationError("NOT_FOUND")
                driver = reg[0]
                cur.execute("SELECT id FROM driver WHERE id=%s FOR UPDATE", (driver,))
                cur.execute("SELECT 1 FROM fixture_vehicle_review WHERE registration_id=%s", (subject,))
                if cur.fetchone() is not None:
                    raise ReservationError("ALREADY_DECIDED")
                if evidence_version != 1:
                    raise ReservationError("STALE_EVIDENCE")
                vehicle, until = None, None
                if decision == "APPROVED":
                    cur.execute("SELECT 1 FROM fixture_vehicle_profile WHERE plate=%s", (reg[3],))
                    if cur.fetchone() is not None:
                        raise ReservationError("FIXTURE_PLATE_IN_USE")
                    vehicle = uuid4()
                    cur.execute("""INSERT INTO synthetic_vehicle (id, driver_id, seat_capacity, ready, verified_until)
                                   VALUES (%s,%s,%s,true,clock_timestamp()+%s) RETURNING verified_until""",
                                (vehicle, driver, reg[4], VALIDITY))
                    until = cur.fetchone()[0]
                    cur.execute("""INSERT INTO fixture_vehicle_profile (vehicle_id, registration_id, make, model, plate)
                                   VALUES (%s,%s,%s,%s,%s)""", (vehicle, subject, reg[1], reg[2], reg[3]))
                cur.execute("""INSERT INTO fixture_vehicle_review (id, registration_id, decision, reason, reviewer_id,
                               vehicle_id, verified_until) VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                            (uuid4(), subject, decision, reason, actor, vehicle, until))
                before = None
            else:
                cur.execute("SELECT driver_id, vehicle_id, evidence_version FROM fixture_vehicle_renewal WHERE id=%s",
                            (subject,))
                ren = cur.fetchone()
                if ren is None:
                    raise ReservationError("NOT_FOUND")
                driver, vehicle = ren[0], ren[1]
                cur.execute("SELECT verified_until FROM synthetic_vehicle WHERE id=%s FOR UPDATE", (vehicle,))
                current = cur.fetchone()[0]
                cur.execute("SELECT 1 FROM fixture_vehicle_review WHERE renewal_id=%s", (subject,))
                if cur.fetchone() is not None:
                    raise ReservationError("ALREADY_DECIDED")
                cur.execute("SELECT max(evidence_version) FROM fixture_vehicle_renewal WHERE vehicle_id=%s", (vehicle,))
                if evidence_version != ren[2] or ren[2] != cur.fetchone()[0]:
                    raise ReservationError("STALE_EVIDENCE")
                until = None
                if decision == "APPROVED":
                    cur.execute("""UPDATE synthetic_vehicle SET verified_until = GREATEST(verified_until, clock_timestamp()) + %s
                                   WHERE id=%s RETURNING verified_until""", (VALIDITY, vehicle))
                    until = cur.fetchone()[0]
                cur.execute("""INSERT INTO fixture_vehicle_review (id, renewal_id, decision, reason, reviewer_id,
                               vehicle_id, verified_until) VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                            (uuid4(), subject, decision, reason, actor, vehicle if until else None, until))
                before = {"verified_until": current.isoformat()}
            result = {"kind": kind, "subject_id": subject, "decision": decision,
                      "vehicle_id": str(vehicle) if vehicle and (until or kind == "RENEWAL") else None,
                      "verified_until": until.isoformat() if until else None, "synthetic": True}
            self._staff._audit(cur, actor, "staff.vehicle_review", driver, before,
                               {"kind": kind, "subject_id": subject, "decision": decision,
                                "verified_until": result["verified_until"]}, reason)
            return result

        return self._staff._command(token, "vehicle_review", key, payload, act, need="drivers.verify")
