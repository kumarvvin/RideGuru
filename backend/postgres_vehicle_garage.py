# SPDX-License-Identifier: AGPL-3.0-only
"""Internal driver-session registration storage for the synthetic garage."""
import re
from uuid import uuid4

from .postgres_pilot_accounts import _digest, _principal
from .postgres_reservations import PostgresReservations, ReservationError, bounded, identifier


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
            cur.execute("""SELECT id, make, model, plate, seats, submitted_at
                           FROM fixture_vehicle_registration WHERE driver_id=%s
                           ORDER BY submitted_at DESC, id DESC LIMIT %s""", (driver, limit + 1))
            rows = cur.fetchall()
        return {
            "registrations": [
                {"registration_id": str(rid), "make": make, "model": model, "plate": plate,
                 "seats": seats, "submitted_at": submitted_at.isoformat(), "status": "PENDING_REVIEW"}
                for rid, make, model, plate, seats, submitted_at in rows[:limit]
            ],
            "truncated": len(rows) > limit,
            "synthetic": True,
        }
