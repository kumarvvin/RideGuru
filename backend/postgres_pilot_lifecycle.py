# SPDX-License-Identifier: AGPL-3.0-only
"""Synthetic PG pre-start lifecycle on a held reservation; never a live ride.

The pre-payment hold remains the scheduling authority. There is deliberately no
start/completion API until durable pickup verification and test authorization
are implemented. Cache state cannot authorize any of these commands.
"""
from .postgres_pilot_accounts import PostgresPilotAccounts, _SessionReservations, _digest, _principal
from .postgres_reservations import ReservationError, identifier, bounded


_ROLES = {"assign": "driver", "arrive": "driver", "release_assignment": "driver",
          "cancel_assignment": "passenger", "assignment": None}


class _LifecycleCommands(_SessionReservations):
    def _authorize_actor(self, cur, actor, command):
        _, role, linked_actor = _principal(cur, self.digest)
        if actor != linked_actor or command not in _ROLES or (
                command != "assignment" and _ROLES[command] != role):
            raise ReservationError("FORBIDDEN")
        return role

    @staticmethod
    def _hold(cur, ride):
        cur.execute("""SELECT id,driver_id,offer_id,fare_cents FROM reservation
                       WHERE ride_id=%s AND status='HELD_TEST' FOR UPDATE""", (ride,))
        held = cur.fetchone()
        if held is None:
            raise ReservationError("NOT_FOUND")
        return held

    @staticmethod
    def _vehicle(cur, vehicle, driver, row):
        cur.execute("""SELECT seat_capacity,verified_until FROM synthetic_vehicle
                       WHERE id=%s AND driver_id=%s AND ready
                       AND clock_timestamp() < %s AND verified_until >= %s
                       AND seat_capacity >= %s FOR UPDATE""",
                    (vehicle, driver, row[4], row[4], row[5]))
        found = cur.fetchone()
        if found is None:
            raise ReservationError("VEHICLE_INELIGIBLE")
        return found

    @staticmethod
    def _snapshot(cur, hold):
        cur.execute("""SELECT vehicle_id,vehicle_seats,vehicle_verified_until
                    FROM synthetic_assignment_snapshot WHERE reservation_id=%s""", (hold[0],))
        snap = cur.fetchone()
        if snap is None:
            raise ReservationError("NOT_FOUND")
        return snap

    @staticmethod
    def _advance(cur, ride, version, status):
        cur.execute("UPDATE ride SET status=%s,version=version+1 WHERE id=%s AND version=%s",
                    (status, ride, version))
        if cur.rowcount != 1:
            raise ReservationError("STALE_RIDE")

    def assign(self, driver, key, ride, version, vehicle):
        ride, vehicle = identifier(ride), identifier(vehicle)
        version = bounded(version, 1, 2**63-1)
        def action(cur, actor):
            row = self._ride(cur, ride)
            held = self._hold(cur, ride)
            if str(held[1]) != actor:
                raise ReservationError("NOT_FOUND")
            self._version(row, version, "RESERVED_TEST")
            self._driver(cur, actor, row[3], row[4], row[5])
            seats, verified = self._vehicle(cur, vehicle, actor, row)
            cur.execute("""INSERT INTO synthetic_assignment_snapshot
                        (reservation_id,ride_id,driver_id,offer_id,fare_cents,vehicle_id,
                         vehicle_seats,vehicle_verified_until) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
                        (held[0], ride, actor, held[2], held[3], vehicle, seats, verified))
            self._advance(cur, ride, version, "ASSIGNED_TEST")
            self._event(cur, ride, version+1, actor, "ASSIGNED_TEST")
            return {"ride_id": ride, "reservation_id": str(held[0]), "vehicle_id": vehicle,
                    "fare_cents": held[3], "version": version+1, "status": "ASSIGNED_TEST", "synthetic": True}
        return self._command(driver, "assign", key, [ride, version, vehicle], action)

    def arrive(self, driver, key, ride, version):
        ride, version = identifier(ride), bounded(version, 1, 2**63-1)
        def action(cur, actor):
            row = self._ride(cur, ride)
            held = self._hold(cur, ride)
            if str(held[1]) != actor:
                raise ReservationError("NOT_FOUND")
            self._version(row, version, "ASSIGNED_TEST")
            snap = self._snapshot(cur, held)
            self._driver(cur, actor, row[3], row[4], row[5])
            self._vehicle(cur, snap[0], actor, row)
            self._advance(cur, ride, version, "ARRIVED_TEST")
            self._event(cur, ride, version+1, actor, "ARRIVED_TEST")
            return {"ride_id": ride, "version": version+1, "status": "ARRIVED_TEST", "synthetic": True}
        return self._command(driver, "arrive", key, [ride, version], action)

    def _close(self, actor, key, ride, version, release):
        ride, version = identifier(ride), bounded(version, 1, 2**63-1)
        command = "release_assignment" if release else "cancel_assignment"
        def action(cur, actor):
            row = self._ride(cur, ride)
            held = self._hold(cur, ride)
            if release:
                if str(held[1]) != actor:
                    raise ReservationError("NOT_FOUND")
            else:
                self._owner(row, actor)
            if row[1] not in ("ASSIGNED_TEST", "ARRIVED_TEST") or row[2] != version:
                raise ReservationError("STALE_RIDE")
            self._snapshot(cur, held)
            status = "REQUESTED" if release else "CANCELED"
            kind = "RELEASED" if release else "CANCELED"
            cur.execute("UPDATE reservation SET status=%s,closed_at=clock_timestamp() WHERE id=%s AND status='HELD_TEST'",
                        (kind, held[0]))
            if cur.rowcount != 1:
                raise ReservationError("STALE_RIDE")
            self._advance(cur, ride, version, status)
            self._event(cur, ride, version+1, actor, kind)
            return {"ride_id": ride, "version": version+1, "status": status, "synthetic": True}
        return self._command(actor, command, key, [ride, version], action)

    def release_assignment(self, actor, key, ride, version):
        return self._close(actor, key, ride, version, True)

    def cancel_assignment(self, actor, key, ride, version):
        return self._close(actor, key, ride, version, False)

    def assignment(self, actor, ride):
        ride = identifier(ride)
        with self.transaction() as cur:
            role = self._authorize_actor(cur, actor, "assignment")
            row = self._ride(cur, ride)
            held = self._hold(cur, ride)
            if role == "passenger":
                self._owner(row, actor)
            elif str(held[1]) != actor:
                raise ReservationError("NOT_FOUND")
            snap = self._snapshot(cur, held)
            return {"ride_id": ride, "reservation_id": str(held[0]), "vehicle_id": str(snap[0]),
                    "fare_cents": held[3], "vehicle_seats": snap[1], "version": row[2],
                    "status": row[1], "synthetic": True}


class PostgresPilotLifecycle(PostgresPilotAccounts):
    """Trusted synthetic facade; inherits unchanged account and legacy hold APIs."""
    def _lifecycle(self, token, command, *args):
        digest = _digest(token)
        with self._db.transaction() as cur:
            _, role, actor = _principal(cur, digest)
            if command not in _ROLES or (command != "assignment" and _ROLES[command] != role):
                raise ReservationError("FORBIDDEN")
        engine = _LifecycleCommands(self._db.connect, self._db.schema, digest)
        return getattr(engine, command)(actor, *args)

    def assign(self, token, key, ride, version, vehicle):
        return self._lifecycle(token, "assign", key, ride, version, vehicle)

    def arrive(self, token, key, ride, version):
        return self._lifecycle(token, "arrive", key, ride, version)

    def release_assignment(self, token, key, ride, version):
        return self._lifecycle(token, "release_assignment", key, ride, version)

    def cancel_assignment(self, token, key, ride, version):
        return self._lifecycle(token, "cancel_assignment", key, ride, version)

    def assignment(self, token, ride):
        return self._lifecycle(token, "assignment", ride)
