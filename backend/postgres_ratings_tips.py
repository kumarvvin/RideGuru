# SPDX-License-Identifier: AGPL-3.0-only
"""#246 post-trip rating and one synthetic tip on the protected PostgreSQL runtime.

Only the passenger who owns a completed ride writes either, once, inside its window; each command
carries an idempotency key, and a replay with the same key and values returns the stored result.
The ride row is locked FOR UPDATE, so concurrent attempts serialize; the table keys and database
guards (migration 017) refuse anything the service would.

Tips are synthetic: a balanced test posting in its own journal (tip_journal_entry), all owed to the
driver, with no fee, payout or real payment. The fare, reservation and capture rows never change.
"""
from .postgres_pilot_accounts import _digest, _principal
from .postgres_reservations import PostgresReservations, ReservationError, identifier

TAGS = ("CLEAN_CAR", "SAFE_DRIVING", "ON_TIME", "HELPFUL_WITH_BAGS", "FRIENDLY", "EASY_PICKUP")
TIP_CHOICES = ("NONE", "AMOUNT", "PERCENT_10", "PERCENT_15", "PERCENT_20")
TIP_MAX_CENTS, TIP_MIN_CENTS = 5000, 100
DRIVER_MIN_RATINGS, OFFER_MIN_RATINGS = 3, 5
TIP_LABEL = "Test tip, no real payment"
RATING_WINDOW_S, TIP_WINDOW_S = 7 * 86400, 72 * 3600


def percent_tip(fare_cents, choice):
    pct = int(choice.split("_")[1])
    return min(TIP_MAX_CENTS, (fare_cents * pct + 50) // 100)       # half-up, as the database rounds


def _guarded(fn):
    try:
        return fn()
    except ReservationError:
        raise
    except Exception as exc:
        if getattr(exc, "sqlstate", None) == "RG002":
            raise ReservationError("NOT_ALLOWED") from None
        if getattr(exc, "sqlstate", None) == "23505":           # a concurrent writer won the unique key
            raise ReservationError("ALREADY_RECORDED") from None
        raise


def averages(cur, drivers, minimum):
    """{driver_id: {"average", "count"}} for drivers with at least `minimum` ratings."""
    if not drivers:
        return {}
    cur.execute("""SELECT driver_id, count(*), round(avg(stars), 1) FROM trip_rating
                   WHERE driver_id = ANY(%s::uuid[]) GROUP BY driver_id HAVING count(*) >= %s""",
                ([str(d) for d in drivers], minimum))
    return {str(d): {"average": float(a), "count": n} for d, n, a in cur.fetchall()}


class PostgresRatingsTips:
    def __init__(self, connect, schema):
        self._db = PostgresReservations(connect, schema)

    @staticmethod
    def _passenger(cur, token):
        _, role, actor = _principal(cur, _digest(token))
        if role != "passenger":
            raise ReservationError("FORBIDDEN")
        return actor

    @staticmethod
    def _completed(cur, ride, actor):
        """Lock the owner's completed ride; (reservation, driver, completed_at, now, fare, pay status, captured_at)."""
        cur.execute("SELECT rider_id, status FROM ride WHERE id=%s FOR UPDATE", (ride,))
        row = cur.fetchone()
        if row is None or str(row[0]) != actor:
            raise ReservationError("NOT_FOUND")
        if row[1] != "COMPLETED_TEST":
            raise ReservationError("RIDE_NOT_COMPLETED")
        cur.execute("""SELECT h.id, h.driver_id, c.completed_at, clock_timestamp(), j.amount_cents, a.status,
                              j.captured_at
                       FROM reservation h JOIN trip_completion c ON c.reservation_id = h.id
                       JOIN test_payment_authorization a ON a.reservation_id = h.id
                       LEFT JOIN capture_journal j ON j.reservation_id = h.id
                       WHERE h.ride_id = %s AND h.status = 'COMPLETED_TEST'""", (ride,))
        found = cur.fetchone()
        if found is None:
            raise ReservationError("RIDE_NOT_COMPLETED")
        return found

    def rate(self, token, key, ride_id, stars, tags):
        key, ride = identifier(key), identifier(ride_id)
        if type(stars) is not int or not 1 <= stars <= 5:
            raise ReservationError("INVALID_RATING")
        if type(tags) is not list or len(tags) > 3 or len(set(tags)) != len(tags) or any(t not in TAGS for t in tags):
            raise ReservationError("INVALID_TAGS")
        tags = sorted(tags)

        def write():
            with self._db.transaction() as cur:
                actor = self._passenger(cur, token)
                reservation, driver, completed_at, now, *_ = self._completed(cur, ride, actor)
                cur.execute("SELECT ride_id, stars, tags, rated_at FROM trip_rating WHERE command_key=%s", (key,))
                replay = cur.fetchone()
                if replay is not None:
                    if (str(replay[0]), replay[1], sorted(replay[2])) != (ride, stars, tags):
                        raise ReservationError("IDEMPOTENCY_CONFLICT")
                    return {"ride_id": ride, "stars": stars, "tags": tags, "rated_at": replay[3].isoformat(),
                            "replayed": True, "synthetic": True}
                cur.execute("SELECT 1 FROM trip_rating WHERE ride_id=%s", (ride,))
                if cur.fetchone():
                    raise ReservationError("ALREADY_RATED")
                if (now - completed_at).total_seconds() > RATING_WINDOW_S:
                    raise ReservationError("RATING_WINDOW_CLOSED")
                cur.execute("""INSERT INTO trip_rating (reservation_id, ride_id, rider_id, driver_id, stars, tags,
                               command_key) VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING rated_at""",
                            (reservation, ride, actor, driver, stars, tags, key))
                return {"ride_id": ride, "stars": stars, "tags": tags, "rated_at": cur.fetchone()[0].isoformat(),
                        "replayed": False, "synthetic": True}
        return _guarded(write)

    def tip(self, token, key, ride_id, choice, amount_cents):
        key, ride = identifier(key), identifier(ride_id)
        if choice not in TIP_CHOICES or type(amount_cents) is not int:
            raise ReservationError("INVALID_TIP")
        if choice == "AMOUNT" and not TIP_MIN_CENTS <= amount_cents <= TIP_MAX_CENTS:
            raise ReservationError("INVALID_TIP")
        if choice != "AMOUNT" and amount_cents != 0:
            raise ReservationError("INVALID_TIP")

        def write():
            with self._db.transaction() as cur:
                actor = self._passenger(cur, token)
                reservation, driver, _, now, fare, pay, captured_at = self._completed(cur, ride, actor)
                cur.execute("SELECT ride_id, basis, amount_cents, tipped_at FROM trip_tip WHERE command_key=%s", (key,))
                replay = cur.fetchone()
                amount = 0 if choice == "NONE" else amount_cents if choice == "AMOUNT" else \
                    (percent_tip(fare, choice) if fare else None)
                if replay is not None:
                    if (str(replay[0]), replay[1]) != (ride, choice) or (choice == "AMOUNT" and replay[2] != amount):
                        raise ReservationError("IDEMPOTENCY_CONFLICT")
                    return self._tip_result(ride, replay[1], replay[2], fare, replay[3], True)
                cur.execute("SELECT 1 FROM trip_tip WHERE ride_id=%s", (ride,))
                if cur.fetchone():
                    raise ReservationError("ALREADY_TIPPED")
                if pay != "CAPTURED_TEST" or fare is None:
                    raise ReservationError("TIP_NOT_AVAILABLE")       # failed or unconfirmed capture
                if (now - captured_at).total_seconds() > TIP_WINDOW_S:
                    raise ReservationError("TIP_WINDOW_CLOSED")
                if choice.startswith("PERCENT") and amount < TIP_MIN_CENTS:
                    raise ReservationError("TIP_TOO_SMALL")
                cur.execute("""INSERT INTO trip_tip (reservation_id, ride_id, rider_id, driver_id, basis, amount_cents,
                               command_key) VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING tipped_at""",
                            (reservation, ride, actor, driver, choice, amount, key))
                return self._tip_result(ride, choice, amount, fare, cur.fetchone()[0], False)
        return _guarded(write)

    @staticmethod
    def _tip_result(ride, basis, amount, fare, at, replayed):
        return {"ride_id": ride, "basis": basis, "tip_cents": amount, "fare_cents": fare,
                "total_cents": fare + amount, "currency": "USD", "tipped_at": at.isoformat(),
                "label": TIP_LABEL, "replayed": replayed, "synthetic": True}

    def driver_rating(self, token):
        """The driver's own count and average, only from DRIVER_MIN_RATINGS on; never per ride."""
        with self._db.transaction() as cur:
            _, role, actor = _principal(cur, _digest(token))
            if role != "driver":
                raise ReservationError("FORBIDDEN")
            cur.execute("SELECT count(*), round(avg(stars), 1) FROM trip_rating WHERE driver_id=%s", (actor,))
            count, average = cur.fetchone()
        shown = count >= DRIVER_MIN_RATINGS
        return {"count": count if shown else None, "average": float(average) if shown else None,
                "minimum": DRIVER_MIN_RATINGS, "shown": shown, "synthetic": True}

    @staticmethod
    def receipt_extras(cur, ride, role):
        """Tip (both roles) and the passenger's own rating, for the receipt of one completed ride."""
        cur.execute("SELECT basis, amount_cents, tipped_at FROM trip_tip WHERE ride_id=%s", (ride,))
        tip = cur.fetchone()
        out = {"tip": {"basis": tip[0], "tip_cents": tip[1], "tipped_at": tip[2].isoformat(), "label": TIP_LABEL}
               if tip else None}
        if role == "passenger":
            cur.execute("SELECT stars, tags, rated_at FROM trip_rating WHERE ride_id=%s", (ride,))
            rating = cur.fetchone()
            out["rating"] = {"stars": rating[0], "tags": sorted(rating[1]), "rated_at": rating[2].isoformat()} \
                if rating else None
        return out
