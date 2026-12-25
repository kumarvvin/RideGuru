# SPDX-License-Identifier: AGPL-3.0-only
"""#189: driver businesses (#113, #114, #116) in PostgreSQL.

An owner (a driver) turns on their business with working hours, a buffer between rides, a
daily limit, how far ahead and with how much notice their customers can book, and whether
they also take marketplace rides. Customers join with a single-use code the owner shares
(only its SHA-256 is stored). A customer can ask for their driver ONLY, or FIRST (others
are offered the ride once a short window passes). The owner can also enter a ride for a
customer; it becomes a ride only when that rider confirms it.

Rides, invitations, offers and holds stay Codex's (001-005). A confirmed proposal is an
ordinary REQUESTED ride with an ONLY preference, created in the same transaction as the
confirmation, so two confirmations can't make two rides and a withdrawn proposal makes
none. The business rules are one SQL function, business_conflict(), used here and by the
guard on new holds, so concurrent bookings can't break hours, buffers or daily limits.

Every command takes an idempotency key (business_command_receipt, apart from Codex's ride
receipts) and, where it changes a row, the expected version, and writes a business_event.
Synthetic test schemas only.
"""
from datetime import timedelta
import hashlib
import json
import secrets
from uuid import uuid4

from .postgres_pilot_accounts import _digest, _principal
from .postgres_reservations import PostgresReservations, ReservationError, bounded, fingerprint, identifier, instant

SETTINGS = ("name", "booking_days", "notice_minutes", "buffer_minutes", "max_rides_per_day", "marketplace",
            "workdays", "day_start", "day_end")
LIMITS = {"booking_days": (1, 7), "notice_minutes": (30, 1440), "buffer_minutes": (0, 60), "max_rides_per_day": (1, 20)}
MARKETPLACE = ("OWN_ONLY", "FILL_GAPS")
POLICIES = ("ONLY", "FIRST")
FIRST_WINDOW = timedelta(minutes=5)       # how long a FIRST ride waits for its driver alone
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"   # no 0/O or 1/I
CODE_HOURS = (1, 168)
JOIN_TRIES_PER_HOUR = 10
CUSTOMER_LIMIT = 2000
NOTE_MAX = 200
PAGE_MAX = 50
PROPOSAL_LEAD = timedelta(minutes=30)
PROPOSAL_DAYS = 7
PROPOSAL_WAIT = timedelta(hours=2)
REASONS = ("OUTSIDE_WORKING_HOURS", "BUFFER", "DAILY_LIMIT")


def code_digest(code):
    return hashlib.sha256(("rideguru-business-code:" + code).encode()).hexdigest()


def new_code():
    return "RG-" + "".join(secrets.choice(CODE_ALPHABET) for _ in range(10))


def _iso(value):
    return value.isoformat() if value is not None else None


def _clock(value):
    if not isinstance(value, str) or len(value) != 5 or value[2] != ":" or not (value[:2] + value[3:]).isdigit():
        raise ReservationError("INVALID_SETTINGS")
    h, m = int(value[:2]), int(value[3:])
    if h > 23 or m > 59:
        raise ReservationError("INVALID_SETTINGS")
    return value


def settings(body):
    if not isinstance(body, dict) or set(body) != set(SETTINGS):
        raise ReservationError("INVALID_SETTINGS")
    name = body["name"]
    if not isinstance(name, str) or not 2 <= len(name.strip()) <= 60:
        raise ReservationError("INVALID_SETTINGS")
    out = {"name": name.strip()}
    for k, (lo, hi) in LIMITS.items():
        if type(body[k]) is not int or not lo <= body[k] <= hi:
            raise ReservationError("INVALID_SETTINGS")
        out[k] = body[k]
    if body["marketplace"] not in MARKETPLACE:
        raise ReservationError("INVALID_SETTINGS")
    out["marketplace"] = body["marketplace"]
    days = body["workdays"]
    if (not isinstance(days, list) or not days or len(set(days)) != len(days)
            or any(type(d) is not int or not 0 <= d <= 6 for d in days)):
        raise ReservationError("INVALID_SETTINGS")
    out["workdays"] = sorted(days)
    out["day_start"], out["day_end"] = _clock(body["day_start"]), _clock(body["day_end"])
    if out["day_start"] >= out["day_end"]:
        raise ReservationError("INVALID_SETTINGS")
    return out


class PostgresDriverBusiness:
    def __init__(self, connect, schema):
        self._db = PostgresReservations(connect, schema)

    def migrate(self):
        self._db.migrate()

    # ---------- plumbing ----------
    @staticmethod
    def _who(cur, token, role):
        principal, kind, actor = _principal(cur, _digest(token))
        if kind != role:
            raise ReservationError("FORBIDDEN")
        return actor

    @staticmethod
    def _event(cur, driver, actor, kind, subject=None):
        cur.execute("INSERT INTO business_event (id, driver_id, actor_id, kind, subject_id) VALUES (%s,%s,%s,%s,%s)",
                    (str(uuid4()), driver, actor, kind, subject))

    def _run(self, token, role, command, key, payload, action, keep_response=True):
        key = identifier(key)
        digest = fingerprint([command, payload])
        try:
            with self._db.transaction() as cur:
                actor = self._who(cur, token, role)
                cur.execute("""INSERT INTO business_command_receipt (actor_id, command, idempotency_key, payload_sha256)
                               VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING actor_id""",
                            (actor, command, key, digest))
                if cur.fetchone() is None:
                    cur.execute("""SELECT payload_sha256, response FROM business_command_receipt
                                   WHERE actor_id=%s AND command=%s AND idempotency_key=%s""", (actor, command, key))
                    prior, response = cur.fetchone()
                    if prior != digest:
                        raise ReservationError("IDEMPOTENCY_MISMATCH")
                    return {**response, "replayed": True}
                result = action(cur, actor)
                stored = result if keep_response else {k: v for k, v in result.items() if k != "code"}
                cur.execute("""UPDATE business_command_receipt SET response=%s::jsonb
                               WHERE actor_id=%s AND command=%s AND idempotency_key=%s""",
                            (json.dumps(stored), actor, command, key))
                return result
        except ReservationError:
            raise
        except Exception as exc:
            code = getattr(exc, "sqlstate", None)
            if code == "RGB01":
                raise ReservationError(str(getattr(exc.diag, "message_primary", "") or "BUSINESS_RULES")) from None
            if code in ("23P01", "23505"):
                raise ReservationError("CONFLICT") from None
            if code in ("40001", "40P01", "55P03", "57014"):
                raise ReservationError("RETRY_SAME_KEY") from None
            raise

    def _read(self, token, role, fn):
        with self._db.transaction() as cur:
            return fn(cur, self._who(cur, token, role))

    @staticmethod
    def _business(cur, driver, lock=False):
        cur.execute(f"""SELECT name, booking_days, notice_minutes, buffer_minutes, max_rides_per_day, marketplace,
                               workdays, to_char(day_start,'HH24:MI'), to_char(day_end,'HH24:MI'), version
                        FROM driver_business WHERE driver_id=%s {"FOR UPDATE" if lock else ""}""", (driver,))
        row = cur.fetchone()
        return dict(zip(SETTINGS + ("version",), row)) if row else None

    @staticmethod
    def _customer(cur, driver, rider, lock=False):
        cur.execute(f"""SELECT status, version, note, joined_at FROM business_customer
                        WHERE driver_id=%s AND rider_id=%s {"FOR UPDATE" if lock else ""}""", (driver, rider))
        return cur.fetchone()

    @staticmethod
    def _not_held(cur, driver):
        """Refuse while a driver-wide compliance hold is active (#199's predicate, #191's rule).
        Locks the driver row first, the order hold placement and reserve use."""
        cur.execute("SELECT 1 FROM driver WHERE id=%s FOR SHARE", (driver,))
        cur.execute("SELECT driver_dispatch_blocked(%s, NULL::uuid) IS NOT FALSE", (driver,))
        if cur.fetchone()[0]:
            raise ReservationError("DRIVER_INELIGIBLE")

    @staticmethod
    def _now(cur):
        cur.execute("SELECT clock_timestamp()")
        return cur.fetchone()[0]

    @staticmethod
    def _withdraw_open(cur, driver, rider, actor):
        cur.execute("""UPDATE business_proposal SET status='WITHDRAWN', version=version+1, decided_at=clock_timestamp()
                       WHERE driver_id=%s AND rider_id=%s AND status='PROPOSED' RETURNING id""", (driver, rider))
        for (pid,) in cur.fetchall():
            PostgresDriverBusiness._event(cur, driver, actor, "PROPOSAL_WITHDRAWN", str(pid))

    # ---------- the owner's settings ----------
    def configure(self, token, key, expected_version, body):
        """Turn on or change My business. expected_version is 0 the first time."""
        expected = bounded(expected_version, 0, 2**62)
        row = settings(body)

        def action(cur, driver):
            current = self._business(cur, driver, lock=True)
            if (current["version"] if current else 0) != expected:
                raise ReservationError("STALE_VERSION")
            values = [row[k] for k in SETTINGS]
            if current is None:
                cur.execute(f"""INSERT INTO driver_business (driver_id, {", ".join(SETTINGS)})
                                VALUES (%s, {", ".join(["%s"] * len(SETTINGS))})""", [driver] + values)
            else:
                cur.execute(f"""UPDATE driver_business SET {", ".join(k + "=%s" for k in SETTINGS)},
                                version=version+1, updated_at=clock_timestamp() WHERE driver_id=%s""", values + [driver])
            self._event(cur, driver, driver, "BUSINESS_UPDATED")
            return {**self._business(cur, driver), "driver_id": driver}

        return self._run(token, "driver", "configure", key, [expected, row], action)

    def business(self, token):
        def read(cur, driver):
            b = self._business(cur, driver)
            if b is None:
                return {"enabled": False, "driver_id": driver}
            cur.execute("SELECT count(*) FROM business_customer WHERE driver_id=%s AND status='ACTIVE'", (driver,))
            return {**b, "enabled": True, "driver_id": driver, "customers": cur.fetchone()[0]}
        return self._read(token, "driver", read)

    # ---------- customers ----------
    def issue_code(self, token, key, hours=72):
        """A new single-use code. The code is in this answer only; a replay says it was shown."""
        hours = bounded(hours, *CODE_HOURS)

        def action(cur, driver):
            if self._business(cur, driver, lock=True) is None:
                raise ReservationError("BUSINESS_REQUIRED")
            code = new_code()
            cur.execute("""INSERT INTO business_invite_code (digest, driver_id, expires_at)
                           VALUES (%s,%s,clock_timestamp()+make_interval(hours=>%s)) RETURNING expires_at""",
                        (code_digest(code), driver, hours))
            expires = cur.fetchone()[0]
            self._event(cur, driver, driver, "CODE_ISSUED")
            return {"code": code, "expires_at": _iso(expires), "single_use": True}

        return self._run(token, "driver", "issue_code", key, [hours], action, keep_response=False)

    def join(self, token, key, code, consent):
        """A rider joins a driver's business with a code. Needs the rider's explicit consent."""
        if consent is not True:
            raise ReservationError("CONSENT_REQUIRED")
        if not isinstance(code, str) or not 3 <= len(code.strip()) <= 20:
            raise ReservationError("NO_SUCH_CODE")
        digest = code_digest(code.strip().upper())
        miss = []

        def action(cur, rider):
            cur.execute("SELECT count(*) FROM business_join_miss WHERE rider_id=%s AND at > clock_timestamp()-interval '1 hour'",
                        (rider,))
            if cur.fetchone()[0] >= JOIN_TRIES_PER_HOUR:
                raise ReservationError("TOO_MANY_TRIES")
            cur.execute("""SELECT driver_id, expires_at <= clock_timestamp(), used_at IS NOT NULL
                           FROM business_invite_code WHERE digest=%s FOR UPDATE""", (digest,))
            found = cur.fetchone()
            if found is None or found[1] or found[2]:
                miss.append(rider)
                raise ReservationError("NO_SUCH_CODE" if found is None else "CODE_EXPIRED" if found[1] else "CODE_USED")
            driver = str(found[0])
            self._business(cur, driver, lock=True)
            cur.execute("UPDATE business_invite_code SET used_by=%s, used_at=clock_timestamp() WHERE digest=%s",
                        (rider, digest))
            current = self._customer(cur, driver, rider, lock=True)
            if current is None:
                cur.execute("SELECT count(*) FROM business_customer WHERE driver_id=%s AND status='ACTIVE'", (driver,))
                if cur.fetchone()[0] >= CUSTOMER_LIMIT:
                    raise ReservationError("CUSTOMER_LIMIT")
                cur.execute("""INSERT INTO business_customer (driver_id, rider_id, status, consent_at)
                               VALUES (%s,%s,'ACTIVE',clock_timestamp())""", (driver, rider))
            elif current[0] == "REMOVED":
                raise ReservationError("NO_SUCH_CODE")   # the owner removed this rider; don't say so
            elif current[0] == "LEFT":
                cur.execute("""UPDATE business_customer SET status='ACTIVE', consent_at=clock_timestamp(),
                               version=version+1, updated_at=clock_timestamp() WHERE driver_id=%s AND rider_id=%s""",
                            (driver, rider))
            self._event(cur, driver, rider, "CUSTOMER_JOINED", rider)
            return {"driver_id": driver, "status": "ACTIVE"}

        try:
            return self._run(token, "passenger", "join", key, [digest], action)
        except ReservationError as error:
            if miss:   # kept although the join was refused, so the hourly limit counts it
                with self._db.transaction() as cur:
                    cur.execute("INSERT INTO business_join_miss (rider_id) VALUES (%s)", (miss[0],))
            raise error

    def leave(self, token, key, driver):
        driver = identifier(driver)

        def action(cur, rider):
            self._business(cur, driver, lock=True)
            current = self._customer(cur, driver, rider, lock=True)
            if current is None or current[0] != "ACTIVE":
                raise ReservationError("NOT_FOUND")
            cur.execute("""UPDATE business_customer SET status='LEFT', version=version+1, updated_at=clock_timestamp()
                           WHERE driver_id=%s AND rider_id=%s""", (driver, rider))
            # Leaving withdraws consent: proposals waiting for an answer go too.
            self._withdraw_open(cur, driver, rider, rider)
            self._event(cur, driver, rider, "CUSTOMER_LEFT", rider)
            return {"driver_id": driver, "status": "LEFT"}

        return self._run(token, "passenger", "leave", key, [driver], action)

    def remove_customer(self, token, key, rider, expected_version):
        rider, expected = identifier(rider), bounded(expected_version, 1, 2**62)

        def action(cur, driver):
            self._business(cur, driver, lock=True)
            current = self._customer(cur, driver, rider, lock=True)
            if current is None or current[0] != "ACTIVE":
                raise ReservationError("NOT_FOUND")
            if current[1] != expected:
                raise ReservationError("STALE_VERSION")
            cur.execute("""UPDATE business_customer SET status='REMOVED', version=version+1, updated_at=clock_timestamp()
                           WHERE driver_id=%s AND rider_id=%s""", (driver, rider))
            self._withdraw_open(cur, driver, rider, driver)
            self._event(cur, driver, driver, "CUSTOMER_REMOVED", rider)
            return {"rider_id": rider, "status": "REMOVED", "version": expected + 1}

        return self._run(token, "driver", "remove_customer", key, [rider, expected], action)

    def set_note(self, token, key, rider, expected_version, note):
        rider, expected = identifier(rider), bounded(expected_version, 1, 2**62)
        if not isinstance(note, str) or len(note.strip()) > NOTE_MAX:
            raise ReservationError("INVALID_NOTE")

        def action(cur, driver):
            current = self._customer(cur, driver, rider, lock=True)
            if current is None or current[0] != "ACTIVE":
                raise ReservationError("NOT_FOUND")
            if current[1] != expected:
                raise ReservationError("STALE_VERSION")
            cur.execute("""UPDATE business_customer SET note=%s, version=version+1, updated_at=clock_timestamp()
                           WHERE driver_id=%s AND rider_id=%s""", (note.strip(), driver, rider))
            return {"rider_id": rider, "note": note.strip(), "version": expected + 1}

        return self._run(token, "driver", "set_note", key, [rider, expected, note], action)

    # ---------- a rider books one of their drivers ----------
    def prefer(self, token, key, ride, version, driver, policy):
        """ONLY or FIRST for one of the rider's own REQUESTED rides, before it is offered to anyone else."""
        ride, driver = identifier(ride), identifier(driver)
        version = bounded(version, 1, 2**62)
        if policy not in POLICIES:
            raise ReservationError("INVALID_POLICY")

        def action(cur, rider):
            row = PostgresReservations._ride(cur, ride)            # Codex's lock order: the ride first
            PostgresReservations._owner(row, rider)
            PostgresReservations._version(row, version, "REQUESTED")
            b = self._business(cur, driver, lock=True)
            customer = self._customer(cur, driver, rider)
            if b is None or customer is None or customer[0] != "ACTIVE":
                raise ReservationError("NOT_YOUR_DRIVER")
            cur.execute("SELECT window_start, clock_timestamp() FROM ride WHERE id=%s", (ride,))
            start, now = cur.fetchone()
            if start > now + timedelta(days=b["booking_days"]):
                raise ReservationError("TOO_FAR_AHEAD")
            if policy == "ONLY" and start < now + timedelta(minutes=b["notice_minutes"]):
                raise ReservationError("NOTICE_REQUIRED")
            cur.execute("SELECT 1 FROM invitation WHERE ride_id=%s AND driver_id<>%s LIMIT 1", (ride, driver))
            if cur.fetchone() is not None:
                raise ReservationError("ALREADY_OFFERED")
            first_until = min(now + FIRST_WINDOW, start) if policy == "FIRST" else None
            cur.execute("""INSERT INTO ride_driver_preference (ride_id, driver_id, policy, first_until)
                           VALUES (%s,%s,%s,%s)""", (ride, driver, policy, first_until))
            self._event(cur, driver, rider, "PREFERENCE_" + policy, ride)
            return {"ride_id": ride, "driver_id": driver, "policy": policy, "first_until": _iso(first_until)}

        return self._run(token, "passenger", "prefer", key, [ride, version, driver, policy], action)

    # ---------- the owner enters a ride for a customer ----------
    def propose(self, token, key, rider, start, end, seats, fare_cents):
        rider = identifier(rider)
        start, end = instant(start), instant(end)
        seats, fare = bounded(seats, 1, 6), bounded(fare_cents, 1, 1000000)
        if end <= start or (end - start).total_seconds() > 86400:
            raise ReservationError("INVALID_WINDOW")

        def action(cur, driver):
            self._not_held(cur, driver)
            b = self._business(cur, driver, lock=True)
            if b is None:
                raise ReservationError("BUSINESS_REQUIRED")
            customer = self._customer(cur, driver, rider)
            if customer is None or customer[0] != "ACTIVE":
                raise ReservationError("NOT_YOUR_CUSTOMER")
            now = self._now(cur)
            if not now + PROPOSAL_LEAD <= start <= now + timedelta(days=PROPOSAL_DAYS):
                raise ReservationError("INVALID_WINDOW")
            cur.execute("SELECT business_conflict(%s, NULL, %s, %s)", (driver, start, end))
            reason = cur.fetchone()[0]
            if reason:
                raise ReservationError(reason)
            pid = str(uuid4())
            cur.execute("""INSERT INTO business_proposal (id, driver_id, rider_id, window_start, window_end, seats, fare_cents,
                               status, expires_at) VALUES (%s,%s,%s,%s,%s,%s,%s,'PROPOSED',%s)""",
                        (pid, driver, rider, start, end, seats, fare, min(now + PROPOSAL_WAIT, start)))
            self._event(cur, driver, driver, "RIDE_PROPOSED", pid)
            return self._proposal(cur, pid, owner=True)

        return self._run(token, "driver", "propose", key, [rider, start.isoformat(), end.isoformat(), seats, fare], action)

    @staticmethod
    def _proposal(cur, pid, owner, lock=False):
        cur.execute(f"""SELECT id, driver_id, rider_id, window_start, window_end, seats, fare_cents, status,
                               unavailable_reason, expires_at, ride_id, version, expires_at <= clock_timestamp()
                        FROM business_proposal WHERE id=%s {"FOR UPDATE" if lock else ""}""", (pid,))
        r = cur.fetchone()
        if r is None:
            return None
        view = {"proposal_id": str(r[0]), "driver_id": str(r[1]), "window_start": _iso(r[3]), "window_end": _iso(r[4]),
                "seats": r[5], "fare_cents": r[6], "status": "EXPIRED" if r[7] == "PROPOSED" and r[12] else r[7],
                "unavailable_reason": r[8], "expires_at": _iso(r[9]), "ride_id": str(r[10]) if r[10] else None,
                "version": r[11]}
        if owner:
            view["rider_id"] = str(r[2])
        view["_rider"], view["_expired"] = str(r[2]), r[12]
        return view

    @staticmethod
    def _public(view):
        return {k: v for k, v in view.items() if not k.startswith("_")}

    def answer(self, token, key, proposal, version, accept):
        """The rider confirms or declines. Confirming makes the ride, in this transaction."""
        proposal, version = identifier(proposal), bounded(version, 1, 2**62)
        if type(accept) is not bool:
            raise ReservationError("INVALID_CHOICE")

        def action(cur, rider):
            p = self._proposal(cur, proposal, owner=False, lock=True)
            if p is None or p["_rider"] != rider:
                raise ReservationError("NOT_FOUND")
            if p["version"] != version:
                raise ReservationError("STALE_VERSION")
            driver = p["driver_id"]
            if p["status"] == "EXPIRED":
                cur.execute("""UPDATE business_proposal SET status='EXPIRED', version=version+1, decided_at=clock_timestamp()
                               WHERE id=%s AND status='PROPOSED'""", (proposal,))
                return self._public(self._proposal(cur, proposal, owner=False))
            if p["status"] != "PROPOSED":
                raise ReservationError("NOT_OPEN")
            customer = self._customer(cur, driver, rider)
            if customer is None or customer[0] != "ACTIVE":
                raise ReservationError("NOT_FOUND")
            if not accept:
                cur.execute("""UPDATE business_proposal SET status='DECLINED', version=version+1, decided_at=clock_timestamp()
                               WHERE id=%s""", (proposal,))
                self._event(cur, driver, rider, "PROPOSAL_DECLINED", proposal)
                return self._public(self._proposal(cur, proposal, owner=False))
            self._not_held(cur, driver)                 # a driver-wide compliance hold (#191) refuses
            self._business(cur, driver, lock=True)     # serializes every commitment for this owner
            cur.execute("SELECT business_conflict(%s, NULL, %s, %s)", (driver, p["window_start"], p["window_end"]))
            reason = cur.fetchone()[0]
            if reason:
                cur.execute("""UPDATE business_proposal SET status='UNAVAILABLE', unavailable_reason=%s, version=version+1,
                               decided_at=clock_timestamp() WHERE id=%s""", (reason, proposal))
                self._event(cur, driver, rider, "PROPOSAL_UNAVAILABLE", proposal)
                return self._public(self._proposal(cur, proposal, owner=False))
            # Codex's canonical ride creation (#207): the same checks and REQUESTED event as request().
            cur.execute("SELECT window_start, window_end, seats FROM business_proposal WHERE id=%s", (proposal,))
            ride = PostgresReservations._create_ride(cur, rider, *cur.fetchone())["ride_id"]
            cur.execute("INSERT INTO ride_driver_preference (ride_id, driver_id, policy) VALUES (%s,%s,'ONLY')",
                        (ride, driver))
            cur.execute("""UPDATE business_proposal SET status='CONFIRMED', ride_id=%s, version=version+1,
                           decided_at=clock_timestamp() WHERE id=%s""", (ride, proposal))
            self._event(cur, driver, rider, "PROPOSAL_CONFIRMED", proposal)
            return self._public(self._proposal(cur, proposal, owner=False))

        return self._run(token, "passenger", "answer", key, [proposal, version, accept], action)

    def withdraw(self, token, key, proposal, version):
        proposal, version = identifier(proposal), bounded(version, 1, 2**62)

        def action(cur, driver):
            p = self._proposal(cur, proposal, owner=True, lock=True)
            if p is None or p["driver_id"] != driver:
                raise ReservationError("NOT_FOUND")
            if p["version"] != version:
                raise ReservationError("STALE_VERSION")
            if p["status"] != "PROPOSED":
                raise ReservationError("NOT_OPEN")
            cur.execute("""UPDATE business_proposal SET status='WITHDRAWN', version=version+1, decided_at=clock_timestamp()
                           WHERE id=%s""", (proposal,))
            self._event(cur, driver, driver, "PROPOSAL_WITHDRAWN", proposal)
            return self._public(self._proposal(cur, proposal, owner=True))

        return self._run(token, "driver", "withdraw", key, [proposal, version], action)

    # ---------- read models ----------
    def customers(self, token, limit=25, after=None):
        """One page of the owner's customers: rider reference, note, rides done and upcoming with them."""
        limit = bounded(limit, 1, PAGE_MAX)
        after = identifier(after) if after is not None else None

        def read(cur, driver):
            cur.execute("""SELECT c.rider_id, c.status, c.note, c.joined_at, c.version,
                              (SELECT count(*) FROM reservation r JOIN ride x ON x.id = r.ride_id
                               WHERE r.driver_id = c.driver_id AND x.rider_id = c.rider_id AND r.status = 'COMPLETED_TEST'),
                              (SELECT count(*) FROM reservation r JOIN ride x ON x.id = r.ride_id
                               WHERE r.driver_id = c.driver_id AND x.rider_id = c.rider_id AND r.status = 'HELD_TEST')
                           FROM business_customer c WHERE c.driver_id=%s AND c.status='ACTIVE'
                             AND (%s::uuid IS NULL OR c.rider_id > %s::uuid)
                           ORDER BY c.rider_id LIMIT %s""", (driver, after, after, limit + 1))
            rows = cur.fetchall()
            items = [{"rider_id": str(r[0]), "status": r[1], "note": r[2], "joined_at": _iso(r[3]), "version": r[4],
                      "rides": r[5], "upcoming": r[6]} for r in rows[:limit]]
            return {"customers": items, "next_after": items[-1]["rider_id"] if len(rows) > limit else None}
        return self._read(token, "driver", read)

    def upcoming(self, token, limit=PAGE_MAX):
        """The owner's business rides ahead: their holds for customers, and confirmed proposals waiting."""
        limit = bounded(limit, 1, PAGE_MAX)

        def read(cur, driver):
            cur.execute("""SELECT x.id, x.window_start, x.window_end, x.status, p.policy,
                                  'RB-' || upper(left(x.id::text, 8)), r.id IS NOT NULL
                           FROM ride_driver_preference p JOIN ride x ON x.id = p.ride_id
                           LEFT JOIN reservation r ON r.ride_id = x.id AND r.driver_id = p.driver_id AND r.status = 'HELD_TEST'
                           WHERE p.driver_id = %s AND x.window_end > clock_timestamp()
                             AND x.status NOT IN ('CANCELED', 'COMPLETED_TEST')
                           ORDER BY x.window_start, x.id LIMIT %s""", (driver, limit))
            # Riders appear only as a ride reference.
            return [{"ride_id": str(r[0]), "booking_ref": r[5], "window_start": _iso(r[1]), "window_end": _iso(r[2]),
                     "status": r[3], "policy": r[4], "held_by_you": r[6]} for r in cur.fetchall()]
        return self._read(token, "driver", read)

    def my_drivers(self, token):
        def read(cur, rider):
            cur.execute("""SELECT b.driver_id, b.name, b.booking_days, b.notice_minutes, c.joined_at
                           FROM business_customer c JOIN driver_business b ON b.driver_id = c.driver_id
                           WHERE c.rider_id=%s AND c.status='ACTIVE' ORDER BY b.name, b.driver_id""", (rider,))
            return [{"driver_id": str(r[0]), "business_name": r[1], "booking_days": r[2], "notice_minutes": r[3],
                     "joined_at": _iso(r[4])} for r in cur.fetchall()]
        return self._read(token, "passenger", read)

    def proposals(self, token, role):
        if role not in ("driver", "passenger"):
            raise ReservationError("FORBIDDEN")

        def read(cur, actor):
            column = "driver_id" if role == "driver" else "rider_id"
            cur.execute(f"SELECT id FROM business_proposal WHERE {column}=%s ORDER BY window_start, id LIMIT 200", (actor,))
            return [self._public(self._proposal(cur, str(pid), owner=role == "driver")) for (pid,) in cur.fetchall()]
        return self._read(token, role, read)
