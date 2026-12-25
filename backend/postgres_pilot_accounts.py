# SPDX-License-Identifier: AGPL-3.0-only
"""P1b synthetic session-authenticated P1a commands, never a public login service.

This isolated adapter does not replace SQLite or accept provider credentials.
Only the trusted test harness may provision accounts linked to existing
synthetic rider/driver rows. A reservation remains a pre-payment test hold.
"""
from uuid import uuid4

from . import pilot_accounts as accounts
from .app import Problem
from .postgres_reservations import PostgresReservations, ReservationError, identifier

ROLE = {
    "request": "passenger", "reserve": "passenger", "cancel": "passenger",
    "history": "passenger", "offer": "driver", "release": "driver",
    "decline_invitation": "driver", "set_dropoff": "passenger", "set_readiness": "passenger",
}


def _digest(token):
    value = accounts.token_digest(token)
    if value is None:
        raise ReservationError("UNAUTHENTICATED")
    return value


def _principal(cur, digest, *, exclusive=False):
    """Lock principal before session, matching login/disable lock order.

    The first query only locates the row. Recheck digest, expiry and enabled
    status after acquiring locks; rotation/disable cannot race a command.
    """
    cur.execute("SELECT principal_id FROM pilot_session WHERE digest=%s", (digest,))
    located = cur.fetchone()
    if located is None:
        raise ReservationError("UNAUTHENTICATED")
    lock = "UPDATE" if exclusive else "SHARE"
    cur.execute(
        f"""SELECT id,role,rider_id,driver_id,disabled FROM pilot_principal
            WHERE id=%s FOR {lock}""", (located[0],))
    row = cur.fetchone()
    if row is None or row[4]:
        raise ReservationError("UNAUTHENTICATED")
    cur.execute(
        f"""SELECT 1 FROM pilot_session WHERE digest=%s AND principal_id=%s
            AND expires_at > clock_timestamp() FOR {lock}""", (digest, row[0]))
    if cur.fetchone() is None:
        raise ReservationError("UNAUTHENTICATED")
    return str(row[0]), row[1], str(row[2] if row[1] == "passenger" else row[3])


class _SessionReservations(PostgresReservations):
    """Private command engine bound to a single session, not a caller actor."""
    def __init__(self, connect, schema, digest):
        super().__init__(connect, schema)
        self.digest = digest

    def _authorize_actor(self, cur, actor, command):
        _, role, linked_actor = _principal(cur, self.digest)
        if ROLE.get(command) != role or actor != linked_actor:
            raise ReservationError("FORBIDDEN")


class PostgresPilotAccounts:
    """Local synthetic fixture provisioning + login and reservation facade.

    This is not an Internet-facing login service: global abuse throttling,
    verified identity/provider adapters, public HTTP wiring and production
    credential/retention policy remain separately reviewed release gates.
    """
    def __init__(self, connect, schema):
        self._db = PostgresReservations(connect, schema)

    def migrate(self):
        self._db.migrate()

    def provision_test_account(self, username, password, role, actor_id):
        """Trusted fixture caller ONLY; never reachable via a rider endpoint."""
        try:
            username = accounts.username(username)
            credentials = accounts.credentials(password)
        except Problem:
            raise ReservationError("INVALID_CREDENTIALS") from None
        if role not in ("passenger", "driver"):
            raise ReservationError("FORBIDDEN")
        actor_id = identifier(actor_id)
        principal = str(uuid4())
        with self._db.transaction() as cur:
            cur.execute(
                """INSERT INTO pilot_principal
                   (id, username, role, rider_id, driver_id, salt, password_hash)
                   VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING id""",
                (principal, username, role, actor_id if role == "passenger" else None,
                 actor_id if role == "driver" else None, credentials["salt"],
                 credentials["password_hash"]))
            if cur.fetchone() is None:
                raise ReservationError("ACCOUNT_EXISTS")
        return principal

    def login(self, username, password):
        try:
            username = accounts.username(username)
            password = accounts.password(password)
        except Problem:
            raise ReservationError("UNAUTHENTICATED") from None
        with self._db.transaction() as cur:
            # One active session per principal. Lock order principal -> session.
            cur.execute(
                """SELECT id,role,salt,password_hash,disabled FROM pilot_principal
                   WHERE username=%s FOR UPDATE""", (username,))
            row = cur.fetchone()
            previous = {"salt": row[2], "password_hash": row[3]} if row else None
            if not accounts.matches(password, previous) or row is None or row[4]:
                raise ReservationError("UNAUTHENTICATED")
            token = accounts.new_session()
            cur.execute("DELETE FROM pilot_session WHERE principal_id=%s", (row[0],))
            cur.execute(
                """INSERT INTO pilot_session(digest,principal_id,expires_at)
                   VALUES (%s,%s,clock_timestamp()+interval '8 hours')""",
                (_digest(token), row[0]))
            return {"token": token, "principal_id": str(row[0]), "role": row[1],
                    "synthetic": True}

    def logout(self, token):
        digest = _digest(token)
        with self._db.transaction() as cur:
            _principal(cur, digest, exclusive=True)
            cur.execute("DELETE FROM pilot_session WHERE digest=%s", (digest,))

    def disable_test_account(self, principal):
        """Trusted fixture/admin harness only; invalidate current session."""
        principal = identifier(principal)
        with self._db.transaction() as cur:
            cur.execute(
                "UPDATE pilot_principal SET disabled=true WHERE id=%s RETURNING id",
                (principal,))
            if cur.fetchone() is None:
                raise ReservationError("NOT_FOUND")
            cur.execute("DELETE FROM pilot_session WHERE principal_id=%s", (principal,))

    def _execute(self, token, operation, *args):
        digest = _digest(token)
        # Resolve only the server-linked actor. The bound engine checks the
        # same session, actor and role inside each command/read transaction,
        # before consulting receipts, preventing a rotation/replay race.
        with self._db.transaction() as cur:
            _, role, actor = _principal(cur, digest)
            if ROLE.get(operation) != role:
                raise ReservationError("FORBIDDEN")
        engine = _SessionReservations(self._db.connect, self._db.schema, digest)
        return getattr(engine, operation)(actor, *args)

    def request(self, token, key, start, end, seats):
        return self._execute(token, "request", key, start, end, seats)

    def offer(self, token, key, ride, version, fare_cents):
        return self._execute(token, "offer", key, ride, version, fare_cents)

    def decline_invitation(self, token, key, ride, version):
        return self._execute(token, "decline_invitation", key, ride, version)

    def set_dropoff(self, token, key, ride, version, dropoff):
        return self._execute(token,"set_dropoff",key,ride,version,dropoff)

    def set_readiness(self, token, key, ride, version, state):
        return self._execute(token,"set_readiness",key,ride,version,state)

    def reserve(self, token, key, ride, version, offer):
        return self._execute(token, "reserve", key, ride, version, offer)

    def release(self, token, key, ride, version):
        return self._execute(token, "release", key, ride, version)

    def cancel(self, token, key, ride, version):
        return self._execute(token, "cancel", key, ride, version)

    def history(self, token, limit=20, before=None):
        return self._execute(token, "history", limit, before)
