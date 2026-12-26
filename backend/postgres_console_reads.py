# SPDX-License-Identifier: AGPL-3.0-only
"""#188: read-only PostgreSQL views for the driver dashboard and admin operations.

Reads only what Codex's migrations already hold (001-003 and later): riders, drivers,
vehicles, rides, invitations, offers, reservations, assignment snapshots and audit
events. Nothing here writes. Every call is one REPEATABLE READ, READ ONLY transaction,
so a page is one consistent snapshot, and an accidental write fails in the database.

The driver side is authenticated by the existing pilot session. Staff-session
methods resolve capabilities in the same snapshot as the requested read. The
legacy ops methods also accept capability sets from trusted in-process callers.
Synthetic test schemas only (the schema guard is Codex's `schema_name`).
"""
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import re
from uuid import UUID

from . import pilot_accounts as accounts
from .app import Problem
from .finance_reconcile import TZ, period
from .postgres_reservations import PostgresReservations, ReservationError, identifier, bounded
from .postgres_staff_access import PostgresStaffAccess, capabilities

LIST_MAX = 100
DASHBOARD_MAX = 50
TIMELINE_MAX = 200
EXPIRING = timedelta(days=7)
RIDE_FILTERS = {"status", "driver", "rider", "window_from", "window_to"}
DRIVER_FILTERS = {"eligible"}
RIDER_FILTERS = set()
ATTENTION = {
    "REQUESTED_PAST_START": "Still waiting for a driver after the pickup window opened.",
    "HOLD_PAST_END": "A driver hold is still open after the pickup window ended.",
    "VERIFICATION_EXPIRED": "Marked eligible, but the driver's verification has expired.",
    "VEHICLE_EXPIRED": "A vehicle's verification has expired.",
    "VEHICLE_EXPIRING": "A vehicle's verification expires within 7 days.",
}
_CAPTURE_JOINS = """
    LEFT JOIN test_payment_authorization a ON a.reservation_id = h.id
    LEFT JOIN capture_journal j ON j.reservation_id = h.id
"""
_CAPTURED_GROSS = """
    CASE WHEN h.status = 'COMPLETED_TEST' AND a.status = 'CAPTURED_TEST'
              AND a.fare_cents = h.fare_cents AND j.amount_cents = h.fare_cents
              AND a.currency = 'USD' AND j.currency = a.currency
         THEN j.amount_cents ELSE NULL END
"""
_DRIVER_STATEMENT = f"""
    WITH statement AS (
        SELECT h.id, h.ride_id, h.fare_cents,
               COALESCE(c.completed_at, h.closed_at) AS completed_at,
               c.reservation_id IS NOT NULL AS has_completion,
               a.status AS payment_status, a.valid_until,
               j.reservation_id IS NOT NULL AS has_journal, j.captured_at,
               CASE WHEN c.reservation_id IS NOT NULL THEN {_CAPTURED_GROSS} END AS captured_gross_cents,
               COALESCE(tp.amount_cents, 0) AS tip_cents
        FROM reservation h
        LEFT JOIN trip_completion c ON c.reservation_id = h.id
        LEFT JOIN trip_tip tp ON tp.reservation_id = h.id
        {_CAPTURE_JOINS}
        WHERE h.driver_id = %s AND h.status = 'COMPLETED_TEST'
          AND (COALESCE(c.completed_at, h.closed_at) AT TIME ZONE '{TZ}')::date
              BETWEEN %s AND %s
    )
"""


def ride_ref(ride_id):
    """The booking reference staff and drivers already know: RB- and 8 hex digits."""
    return "RB-" + str(ride_id).replace("-", "")[:8].upper()


def iso(value):
    return value.astimezone(timezone.utc).isoformat() if value is not None else None


def _cursor(value):
    """An opaque keyset cursor: '<ISO time>|<uuid>' or '<uuid>'."""
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > 80:
        raise ReservationError("INVALID_CURSOR")
    parts = value.split("|")
    try:
        if len(parts) == 1:
            return (str(UUID(parts[0])),)
        if len(parts) == 2:
            moment = datetime.fromisoformat(parts[0])
            if moment.tzinfo is None:
                raise ValueError
            return (moment, str(UUID(parts[1])))
    except ValueError:
        pass
    raise ReservationError("INVALID_CURSOR")


def _filters(given, allowed):
    if given is None:
        return {}
    if not isinstance(given, dict) or set(given) - allowed:
        raise ReservationError("INVALID_FILTER")
    return {k: v for k, v in given.items() if v not in (None, "")}


def _need(caps, capability):
    if not isinstance(caps, (set, frozenset)) or not all(isinstance(c, str) for c in caps):
        raise ReservationError("FORBIDDEN")
    if capability not in caps:
        raise ReservationError("FORBIDDEN")


def _when(value):
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise ReservationError("INVALID_FILTER")
    return value


def _statement_item(row, now):
    (reservation, ride, fare, completed, has_completion, status, valid_until,
     has_journal, captured_at, captured, tip) = row
    if not has_completion or (captured is None and (has_journal or status == "CAPTURED_TEST")):
        state = "EVIDENCE_UNAVAILABLE"
    elif captured is not None:
        state = "CAPTURED_TEST"
    elif status == "CAPTURE_REQUIRED" and valid_until <= now:
        state = "AUTHORIZATION_EXPIRED"
    else:
        state = status if status in ("CAPTURE_REQUIRED", "CAPTURE_EXCEPTION") else "NOT_CAPTURED"
    return {"reservation_id": str(reservation), "ride_ref": ride_ref(ride),
            "completed_at": iso(completed), "fare_cents": fare, "payment_state": state,
            "captured_gross_cents": captured, "captured_at": iso(captured_at) if captured is not None else None,
            "tip_cents": tip, "net_cents": None, "settled_cents": None}


@dataclass(frozen=True)
class _StaffSession:
    token: str = field(repr=False)


class PostgresConsoleReads:
    def __init__(self, connect, schema):
        self._db = PostgresReservations(connect, schema)

    @contextmanager
    def _snapshot(self):
        try:
            with self._db.transaction() as cur:
                # Nothing has read yet, so the transaction can still become one snapshot.
                cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
                cur.execute("SET TRANSACTION READ ONLY")
                cur.execute("SELECT clock_timestamp()")
                yield cur, cur.fetchone()[0]
        except ReservationError:
            raise
        except Exception as exc:
            if getattr(exc, "sqlstate", None) in ("57014", "55P03", "40001") or \
                    type(exc).__name__ in ("OperationalError", "ConnectionTimeout"):
                raise ReservationError("UNAVAILABLE") from None
            raise

    # ---------- driver dashboard ----------
    @staticmethod
    def _driver_session(cur, token):
        """Non-locking session check (FOR SHARE is not allowed in a read-only
        transaction). The same conditions as Codex's `_principal`; a session revoked
        after this snapshot is refused on the next call."""
        digest = accounts.token_digest(token)
        if digest is None:
            raise ReservationError("UNAUTHENTICATED")
        cur.execute("""SELECT p.role, p.driver_id FROM pilot_session s
                       JOIN pilot_principal p ON p.id = s.principal_id
                       WHERE s.digest = %s AND s.expires_at > clock_timestamp() AND NOT p.disabled""",
                    (digest,))
        row = cur.fetchone()
        if row is None:
            raise ReservationError("UNAUTHENTICATED")
        if row[0] != "driver" or row[1] is None:
            raise ReservationError("FORBIDDEN")
        return str(row[1])

    def driver_dashboard(self, token, closed_limit=10, closed_before=None, *, include_payments=False, include_declines=False):
        closed_limit = bounded(closed_limit, 1, DASHBOARD_MAX)
        before = _cursor(closed_before)
        if before is not None and len(before) != 2:
            raise ReservationError("INVALID_CURSOR")
        with self._snapshot() as (cur, now):
            driver = self._driver_session(cur, token)
            cur.execute("""SELECT eligible, verified_until, available_from, available_until, seat_capacity
                           FROM driver WHERE id = %s""", (driver,))
            d = cur.fetchone()
            if d is None:
                raise ReservationError("NOT_FOUND")
            cur.execute("""SELECT id, seat_capacity, ready, verified_until FROM synthetic_vehicle
                           WHERE driver_id = %s ORDER BY id LIMIT %s""", (driver, DASHBOARD_MAX))
            vehicles = [{"vehicle_id": str(v[0]), "seats": v[1], "ready": v[2], "verified_until": iso(v[3]),
                         "verification_expired": v[3] <= now,
                         "expiring_soon": now < v[3] <= now + EXPIRING} for v in cur.fetchall()]
            decline_filter = (""" AND NOT EXISTS (SELECT 1 FROM invitation_decline x
                           WHERE x.ride_id=i.ride_id AND x.ride_version=i.ride_version
                             AND x.driver_id=i.driver_id)""" if include_declines else "")
            cur.execute("""SELECT i.ride_id, i.ride_version, i.expires_at, r.window_start, r.window_end, r.seats
                           FROM invitation i JOIN ride r ON r.id = i.ride_id
                           WHERE i.driver_id = %s AND i.expires_at > %s AND r.status = 'REQUESTED'
                             AND r.version = i.ride_version AND r.window_start > %s
                             AND NOT EXISTS (SELECT 1 FROM offer o WHERE o.ride_id = i.ride_id
                                 AND o.ride_version = i.ride_version AND o.driver_id = i.driver_id)
                           """ + decline_filter + """ ORDER BY i.expires_at, i.ride_id LIMIT %s""", (driver, now, now, DASHBOARD_MAX))
            invitations = [{"ride_id": str(r[0]), "ride_ref": ride_ref(r[0]), "ride_version": r[1],
                            "expires_at": iso(r[2]), "window_start": iso(r[3]), "window_end": iso(r[4]),
                            "seats": r[5]} for r in cur.fetchall()]
            cur.execute("""SELECT o.id, o.ride_id, o.ride_version, o.fare_cents, o.expires_at, r.window_start, r.seats
                           FROM offer o JOIN ride r ON r.id = o.ride_id
                           WHERE o.driver_id = %s AND o.expires_at > %s AND r.status = 'REQUESTED'
                             AND r.version = o.ride_version
                           ORDER BY o.expires_at, o.id LIMIT %s""", (driver, now, DASHBOARD_MAX))
            offers = [{"offer_id": str(r[0]), "ride_id": str(r[1]), "ride_ref": ride_ref(r[1]), "ride_version": r[2],
                       "fare_cents": r[3], "currency": "USD", "expires_at": iso(r[4]),
                       "window_start": iso(r[5]), "seats": r[6], "state": "WAITING_FOR_RIDER"}
                      for r in cur.fetchall()]
            cur.execute("""SELECT h.id, h.ride_id, h.fare_cents, h.window_start, h.window_end, r.status, r.version,
                                  r.seats, a.vehicle_id, a.vehicle_seats
                           FROM reservation h JOIN ride r ON r.id = h.ride_id
                           LEFT JOIN synthetic_assignment_snapshot a ON a.reservation_id = h.id
                           WHERE h.driver_id = %s AND h.status = 'HELD_TEST'
                           ORDER BY h.window_start, h.id LIMIT %s""", (driver, DASHBOARD_MAX))
            schedule = [{"reservation_id": str(r[0]), "ride_id": str(r[1]), "ride_ref": ride_ref(r[1]),
                         "fare_cents": r[2], "currency": "USD", "window_start": iso(r[3]), "window_end": iso(r[4]),
                         "phase": r[5], "ride_version": r[6], "seats": r[7],
                         "vehicle_id": str(r[8]) if r[8] else None, "vehicle_seats": r[9]} for r in cur.fetchall()]
            # Default callers retain the original migration-001–003 contract.
            # The fully migrated protected profile opts into journal enrichment.
            # Join by reservation, not ride: a released hold can share a ride
            # with a later completed hold, even for the same driver.
            sql = """SELECT h.id, h.ride_id, h.status, h.fare_cents, h.window_start, h.closed_at"""
            if include_payments:
                sql += f", a.status, {_CAPTURED_GROSS}, a.currency FROM reservation h {_CAPTURE_JOINS}"
            else:
                sql += " FROM reservation h"
            sql += " WHERE h.driver_id = %s AND h.status <> 'HELD_TEST'"
            params = [driver]
            if before:
                sql += " AND (h.closed_at, h.id) < (%s, %s)"
                params += list(before)
            cur.execute(sql + " ORDER BY h.closed_at DESC, h.id DESC LIMIT %s", (*params, closed_limit + 1))
            rows = cur.fetchall()
            closed = [{"reservation_id": str(r[0]), "ride_id": str(r[1]), "ride_ref": ride_ref(r[1]),
                       "status": r[2], "fare_cents": r[3], "window_start": iso(r[4]), "closed_at": iso(r[5])}
                      for r in rows[:closed_limit]]
            if include_payments:
                for item, row in zip(closed, rows):
                    item.update(payment_status=row[6], captured_gross_cents=row[7], currency=row[8])
            cur.execute("SELECT count(*) FROM reservation WHERE driver_id = %s AND status <> 'HELD_TEST'", (driver,))
            closed_total = cur.fetchone()[0]
            return {
                "driver_id": driver, "as_of": iso(now), "synthetic": True,
                "profile": {"eligible": d[0], "verified_until": iso(d[1]), "verification_expired": d[1] <= now,
                            "eligible_now": bool(d[0]) and d[1] > now, "available_from": iso(d[2]),
                            "available_until": iso(d[3]), "seat_capacity": d[4]},
                "vehicles": vehicles, "invitations": invitations, "offers": offers, "schedule": schedule,
                "closed": closed,
                "closed_next": f"{iso(rows[closed_limit - 1][5])}|{rows[closed_limit - 1][0]}"
                               if len(rows) > closed_limit else None,
                "counts": {"vehicles_ready": sum(v["ready"] and not v["verification_expired"] for v in vehicles),
                           "invitations": len(invitations), "offers": len(offers), "scheduled": len(schedule),
                           "closed": closed_total},
            }

    def driver_statement(self, token, *, date_from=None, date_to=None, limit=20, before=None):
        """Read scoped test capture evidence and whole-period Houston-day totals."""
        limit = bounded(limit, 1, DASHBOARD_MAX)
        cursor = _cursor(before)
        if cursor is not None and len(cursor) != 2:
            raise ReservationError("INVALID_CURSOR")
        for value in (date_from, date_to):
            if value is not None and (not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value)):
                raise ReservationError("INVALID_PERIOD")
        with self._snapshot() as (cur, now):
            driver = self._driver_session(cur, token)
            try:
                start, end = period({"from": date_from, "to": date_to}, now)
            except (Problem, OverflowError):
                raise ReservationError("INVALID_PERIOD") from None
            params = (driver, start, end)
            cur.execute(_DRIVER_STATEMENT + """
                SELECT count(*), COALESCE(sum(fare_cents), 0), COALESCE(sum(captured_gross_cents), 0),
                       COALESCE(sum(tip_cents), 0)
                FROM statement""", params)
            count, fare, captured, tips = cur.fetchone()
            page_sql = _DRIVER_STATEMENT + """SELECT id, ride_id, fare_cents, completed_at, has_completion,
                     payment_status, valid_until, has_journal, captured_at, captured_gross_cents, tip_cents FROM statement"""
            if cursor is not None:
                page_sql += " WHERE (completed_at, id) < (%s,%s)"
                params += cursor
            cur.execute(page_sql + " ORDER BY completed_at DESC, id DESC LIMIT %s", (*params, limit + 1))
            rows = cur.fetchall()
        return {
            "currency": "USD", "synthetic": True, "as_of": iso(now),
            "period": {"from": start.isoformat(), "to": end.isoformat(), "timezone": TZ},
            "totals": {"completed_rides": count, "fare_cents": int(fare), "captured_gross_cents": int(captured),
                       # #246 synthetic tips, apart from fares: all to the driver, never a payout claim.
                       "tips_cents": int(tips),
                       "net_cents": None, "settled_cents": None},
            "items": [_statement_item(row, now) for row in rows[:limit]],
            "next": f"{iso(rows[limit - 1][3])}|{rows[limit - 1][0]}" if len(rows) > limit else None,
        }

    # ---------- admin operations ----------
    @contextmanager
    def _staff_ops_snapshot(self, token, capability):
        digest = accounts.token_digest(token)
        if digest is None:
            raise ReservationError("UNAUTHENTICATED")
        with self._snapshot() as (cur, now):
            cur.execute("""SELECT p.id, p.role FROM pilot_session s
                           JOIN pilot_principal p ON p.id = s.principal_id
                           WHERE s.digest = %s AND s.expires_at > clock_timestamp() AND NOT p.disabled""",
                        (digest,))
            session = cur.fetchone()
            if session is None:
                raise ReservationError("UNAUTHENTICATED")
            principal, kind = session
            if kind != "staff":
                raise ReservationError("FORBIDDEN")
            member = PostgresStaffAccess._member(cur, principal)
            if member is None:
                raise ReservationError("FORBIDDEN")
            status, _, role, _, expired = member
            if status != "ACTIVE" or not role or expired:
                raise ReservationError("FORBIDDEN")
            _need(capabilities(role), capability)
            yield cur, now

    def _ops_snapshot(self, authority, capability):
        if isinstance(authority, _StaffSession):
            return self._staff_ops_snapshot(authority.token, capability)
        _need(authority, capability)
        return self._snapshot()

    def staff_ops_overview(self, token):
        return self.ops_overview(_StaffSession(token))

    def staff_ops_attention(self, token, limit=LIST_MAX):
        return self.ops_attention(_StaffSession(token), limit=limit)

    def staff_ops_rides(self, token, filters=None, limit=25, before=None):
        return self.ops_rides(_StaffSession(token), filters=filters, limit=limit, before=before)

    def staff_ops_ride(self, token, ride_id):
        return self.ops_ride(_StaffSession(token), ride_id)

    def staff_ops_drivers(self, token, filters=None, limit=25, after=None):
        return self.ops_drivers(_StaffSession(token), filters=filters, limit=limit, after=after)

    def staff_ops_riders(self, token, filters=None, limit=25, after=None):
        return self.ops_riders(_StaffSession(token), filters=filters, limit=limit, after=after)

    @staticmethod
    def _ride_phases(cur):
        """The phases the schema allows now, read from the ride CHECK constraint, so
        a later migration (e.g. Codex's 004) is filterable without a code change."""
        cur.execute("""SELECT pg_get_constraintdef(oid) FROM pg_constraint
                       WHERE conrelid = 'ride'::regclass AND contype = 'c'""")
        for (definition,) in cur.fetchall():
            if "status" in definition:
                return set(re.findall(r"'([A-Z_]+)'", definition))
        return set()

    # A driver is dispatchable now only with a verified profile and at least one ready, verified vehicle
    # that the canonical dispatch predicate (migration 009 driver_dispatch_blocked) doesn't block: a
    # driver-wide compliance hold blocks every vehicle, a vehicle hold blocks only that vehicle.
    DISPATCHABLE = """EXISTS (SELECT 1 FROM synthetic_vehicle dv WHERE dv.driver_id = d.id AND dv.ready
                              AND dv.verified_until > %s AND NOT driver_dispatch_blocked(d.id, dv.id))"""
    ELIGIBLE_NOW = "(d.eligible AND d.verified_until > %s AND " + DISPATCHABLE + ")"

    def ops_overview(self, caps):
        with self._ops_snapshot(caps, "rides.read") as (cur, now):
            phases = {p: 0 for p in sorted(self._ride_phases(cur))}
            cur.execute("SELECT status, count(*) FROM ride GROUP BY status")
            for status, n in cur.fetchall():
                phases[status] = n
            cur.execute("SELECT count(*) FROM invitation WHERE expires_at > %s", (now,))
            invitations = cur.fetchone()[0]
            cur.execute("SELECT count(*) FROM reservation WHERE status = 'HELD_TEST'")
            holds = cur.fetchone()[0]
            cur.execute("SELECT count(*), count(*) FILTER (WHERE " + self.ELIGIBLE_NOW + ") FROM driver d", (now, now))
            drivers, eligible = cur.fetchone()
            cur.execute("SELECT count(*), count(DISTINCT driver_id) FROM active_compliance_hold")
            compliance_holds, drivers_on_hold = cur.fetchone()
            cur.execute("SELECT count(*) FROM rider")
            riders = cur.fetchone()[0]
            attention = self._attention(cur, now, DASHBOARD_MAX)
            return {"as_of": iso(now), "synthetic": True, "rides_by_phase": phases, "rides": sum(phases.values()),
                    "open_invitations": invitations, "active_holds": holds, "held_reservations": holds,
                    "compliance_holds": compliance_holds, "drivers_on_hold": drivers_on_hold, "drivers": drivers,
                    "drivers_eligible_now": eligible, "riders": riders,
                    "attention": {k: sum(1 for a in attention if a["kind"] == k) for k in ATTENTION}}

    @staticmethod
    def _attention(cur, now, limit):
        items = []
        cur.execute("""SELECT id, window_start FROM ride WHERE status = 'REQUESTED' AND window_start < %s
                       ORDER BY window_start, id LIMIT %s""", (now, limit))
        items += [{"kind": "REQUESTED_PAST_START", "ride_id": str(r[0]), "ride_ref": ride_ref(r[0]),
                   "since": iso(r[1])} for r in cur.fetchall()]
        cur.execute("""SELECT ride_id, driver_id, window_end FROM reservation
                       WHERE status = 'HELD_TEST' AND window_end < %s ORDER BY window_end, id LIMIT %s""", (now, limit))
        items += [{"kind": "HOLD_PAST_END", "ride_id": str(r[0]), "ride_ref": ride_ref(r[0]), "driver_id": str(r[1]),
                   "since": iso(r[2])} for r in cur.fetchall()]
        cur.execute("""SELECT id, verified_until FROM driver WHERE eligible AND verified_until <= %s
                       ORDER BY verified_until, id LIMIT %s""", (now, limit))
        items += [{"kind": "VERIFICATION_EXPIRED", "driver_id": str(r[0]), "since": iso(r[1])} for r in cur.fetchall()]
        cur.execute("""SELECT id, driver_id, verified_until, verified_until <= %s FROM synthetic_vehicle
                       WHERE verified_until <= %s ORDER BY verified_until, id LIMIT %s""", (now, now + EXPIRING, limit))
        items += [{"kind": "VEHICLE_EXPIRED" if r[3] else "VEHICLE_EXPIRING", "vehicle_id": str(r[0]),
                   "driver_id": str(r[1]), "since": iso(r[2])} for r in cur.fetchall()]
        for item in items:
            item["about"] = ATTENTION[item["kind"]]
        return items

    def ops_attention(self, caps, limit=LIST_MAX):
        snapshot = self._ops_snapshot(caps, "rides.read")
        limit = bounded(limit, 1, LIST_MAX)
        with snapshot as (cur, now):
            items = self._attention(cur, now, limit)
            return {"as_of": iso(now), "items": items, "kinds": ATTENTION}

    def ops_rides(self, caps, filters=None, limit=25, before=None):
        snapshot = self._ops_snapshot(caps, "rides.read")
        f = _filters(filters, RIDE_FILTERS)
        limit = bounded(limit, 1, LIST_MAX)
        cursor = _cursor(before)
        if cursor is not None and len(cursor) != 2:
            raise ReservationError("INVALID_CURSOR")
        with snapshot as (cur, now):
            where, params = [], []
            if "status" in f:
                if f["status"] not in self._ride_phases(cur):
                    raise ReservationError("INVALID_FILTER")
                where.append("r.status = %s"); params.append(f["status"])
            if "rider" in f:
                where.append("r.rider_id = %s"); params.append(identifier(f["rider"]))
            if "driver" in f:
                where.append("h.driver_id = %s"); params.append(identifier(f["driver"]))
            if "window_from" in f:
                where.append("r.window_start >= %s"); params.append(_when(f["window_from"]))
            if "window_to" in f:
                where.append("r.window_start < %s"); params.append(_when(f["window_to"]))
            base = """FROM ride r LEFT JOIN reservation h ON h.ride_id = r.id AND h.status = 'HELD_TEST'"""
            clause = (" WHERE " + " AND ".join(where)) if where else ""
            cur.execute(f"SELECT count(*) {base}{clause}", params)
            total = cur.fetchone()[0]
            page_where = list(where)
            page_params = list(params)
            if cursor:
                page_where.append("(r.created_at, r.id) < (%s, %s)"); page_params += list(cursor)
            page_clause = (" WHERE " + " AND ".join(page_where)) if page_where else ""
            cur.execute(f"""SELECT r.id, r.rider_id, r.status, r.version, r.window_start, r.window_end, r.seats,
                                   r.created_at, h.driver_id, h.fare_cents, h.window_end
                            {base}{page_clause} ORDER BY r.created_at DESC, r.id DESC LIMIT %s""",
                        (*page_params, limit + 1))
            rows = cur.fetchall()
            items = []
            for r in rows[:limit]:
                flags = []
                if r[2] == "REQUESTED" and r[4] < now:
                    flags.append("REQUESTED_PAST_START")
                if r[10] is not None and r[10] < now:
                    flags.append("HOLD_PAST_END")
                items.append({"ride_id": str(r[0]), "ride_ref": ride_ref(r[0]), "rider_id": str(r[1]),
                              "status": r[2], "version": r[3], "window_start": iso(r[4]), "window_end": iso(r[5]),
                              "seats": r[6], "created_at": iso(r[7]),
                              "driver_id": str(r[8]) if r[8] else None, "fare_cents": r[9], "flags": flags})
            last = rows[limit - 1] if len(rows) > limit else None
            return {"as_of": iso(now), "total": total, "items": items,
                    "next": f"{iso(last[7])}|{last[0]}" if last else None}

    def ops_ride(self, caps, ride_id):
        snapshot = self._ops_snapshot(caps, "rides.read")
        ride_id = identifier(ride_id)
        staff = isinstance(caps, _StaffSession)
        history_limit = f" LIMIT {TIMELINE_MAX + 1}" if staff else ""
        with snapshot as (cur, now):
            cur.execute("""SELECT rider_id, status, version, window_start, window_end, seats, created_at, service_type
                           FROM ride WHERE id = %s""", (ride_id,))
            r = cur.fetchone()
            if r is None:
                raise ReservationError("NOT_FOUND")
            cur.execute("""SELECT id, driver_id, offer_id, ride_version, fare_cents, status, created_at, closed_at
                           FROM reservation WHERE ride_id = %s ORDER BY created_at, id""" + history_limit, (ride_id,))
            hold_rows = cur.fetchall()
            holds = [{"reservation_id": str(h[0]), "driver_id": str(h[1]), "offer_id": str(h[2]),
                      "ride_version": h[3], "fare_cents": h[4], "status": h[5], "created_at": iso(h[6]),
                      "closed_at": iso(h[7])} for h in (hold_rows[:TIMELINE_MAX] if staff else hold_rows)]
            cur.execute("""SELECT count(*), count(*) FILTER (WHERE expires_at > %s) FROM offer WHERE ride_id = %s""",
                        (now, ride_id))
            offers, live_offers = cur.fetchone()
            cur.execute("""SELECT count(*), count(*) FILTER (WHERE expires_at > %s) FROM invitation WHERE ride_id = %s""",
                        (now, ride_id))
            invites, live_invites = cur.fetchone()
            cur.execute("""SELECT reservation_id, driver_id, vehicle_id, vehicle_seats, fare_cents, assigned_at
                           FROM synthetic_assignment_snapshot WHERE ride_id = %s ORDER BY assigned_at, reservation_id"""
                        + history_limit, (ride_id,))
            assignment_rows = cur.fetchall()
            assignments = [{"reservation_id": str(a[0]), "driver_id": str(a[1]), "vehicle_id": str(a[2]),
                            "vehicle_seats": a[3], "fare_cents": a[4], "assigned_at": iso(a[5])}
                           for a in (assignment_rows[:TIMELINE_MAX] if staff else assignment_rows)]
            cur.execute("""SELECT kind, ride_version, actor_id, occurred_at FROM audit_event WHERE ride_id = %s
                           ORDER BY occurred_at, id LIMIT %s""", (ride_id, TIMELINE_MAX + 1))
            events = cur.fetchall()
            cur.execute("SELECT stars, tags FROM trip_rating WHERE ride_id = %s", (ride_id,))
            rating = cur.fetchone()
            cur.execute("SELECT basis, amount_cents FROM trip_tip WHERE ride_id = %s", (ride_id,))
            tip = cur.fetchone()
            detail = {"as_of": iso(now), "ride_id": ride_id,
                    "rating": {"stars": rating[0], "tags": sorted(rating[1])} if rating else None,
                    "tip": {"basis": tip[0], "tip_cents": tip[1], "label": "Test tip, no real payment"} if tip else None, "ride_ref": ride_ref(ride_id), "rider_id": str(r[0]),
                    "status": r[1], "version": r[2], "window_start": iso(r[3]), "window_end": iso(r[4]),
                    "seats": r[5], "created_at": iso(r[6]), "service_type": r[7], "reservations": holds,
                    "offers": {"total": offers, "unexpired": live_offers},
                    "invitations": {"total": invites, "unexpired": live_invites},
                    "assignments": assignments,
                    "timeline": [{"kind": e[0], "ride_version": e[1], "actor_id": str(e[2]), "at": iso(e[3])}
                                 for e in events[:TIMELINE_MAX]],
                    "timeline_truncated": len(events) > TIMELINE_MAX}
            if staff:
                detail.update(reservations_truncated=len(hold_rows) > TIMELINE_MAX,
                              assignments_truncated=len(assignment_rows) > TIMELINE_MAX)
            return detail

    def ops_drivers(self, caps, filters=None, limit=25, after=None):
        snapshot = self._ops_snapshot(caps, "people.read")
        f = _filters(filters, DRIVER_FILTERS)
        limit = bounded(limit, 1, LIST_MAX)
        cursor = _cursor(after)
        if cursor is not None and len(cursor) != 1:
            raise ReservationError("INVALID_CURSOR")
        if "eligible" in f and type(f["eligible"]) is not bool:
            raise ReservationError("INVALID_FILTER")
        with snapshot as (cur, now):
            where, params = [], []
            if "eligible" in f:
                where.append("(d.eligible AND d.verified_until > %s) = %s"); params += [now, f["eligible"]]
            if cursor:
                where.append("d.id > %s"); params.append(cursor[0])
            clause = (" WHERE " + " AND ".join(where)) if where else ""
            cur.execute(f"""SELECT d.id, d.eligible, d.verified_until, d.available_from, d.available_until, d.seat_capacity,
                    (SELECT count(*) FROM synthetic_vehicle v WHERE v.driver_id = d.id),
                    (SELECT count(*) FROM synthetic_vehicle v WHERE v.driver_id = d.id AND v.ready AND v.verified_until > %s),
                    (SELECT count(*) FROM synthetic_vehicle v WHERE v.driver_id = d.id AND v.verified_until <= %s),
                    (SELECT count(*) FROM reservation h WHERE h.driver_id = d.id AND h.status = 'HELD_TEST'),
                    (SELECT CASE WHEN p.disabled THEN 'DISABLED' ELSE 'ACTIVE' END FROM pilot_principal p
                       WHERE p.driver_id = d.id),
                    {self.ELIGIBLE_NOW},
                    (SELECT count(*) FROM active_compliance_hold ch WHERE ch.driver_id = d.id),
                    (SELECT count(*) FROM synthetic_vehicle v WHERE v.driver_id = d.id AND v.ready AND v.verified_until > %s
                       AND NOT driver_dispatch_blocked(d.id, v.id))
                FROM driver d{clause} ORDER BY d.id LIMIT %s""", (now, now + EXPIRING, now, now, now, *params, limit + 1))
            rows = cur.fetchall()
            items = []
            for d in rows[:limit]:
                flags = ((["VERIFICATION_EXPIRED"] if d[1] and d[2] <= now else []) + (["VEHICLE_EXPIRING"] if d[8] else [])
                         + (["COMPLIANCE_HOLD"] if d[12] else []))
                items.append({"driver_id": str(d[0]), "eligible": d[1], "eligible_now": bool(d[11]),
                              "compliance_holds": d[12], "vehicles_dispatchable": d[13], "held_reservations": d[9],
                              "verified_until": iso(d[2]), "available_from": iso(d[3]), "available_until": iso(d[4]),
                              "seat_capacity": d[5], "vehicles": d[6], "vehicles_ready": d[7],
                              "active_holds": d[9], "account": d[10] or "NONE", "flags": flags})
            return {"as_of": iso(now), "items": items, "next": str(rows[limit - 1][0]) if len(rows) > limit else None}

    def ops_riders(self, caps, filters=None, limit=25, after=None):
        snapshot = self._ops_snapshot(caps, "people.read")
        _filters(filters, RIDER_FILTERS)
        limit = bounded(limit, 1, LIST_MAX)
        cursor = _cursor(after)
        if cursor is not None and len(cursor) != 1:
            raise ReservationError("INVALID_CURSOR")
        with snapshot as (cur, now):
            clause, params = ("WHERE x.id > %s", [cursor[0]]) if cursor else ("", [])
            cur.execute(f"""SELECT x.id, count(r.id),
                    count(r.id) FILTER (WHERE r.status <> 'CANCELED' AND r.status NOT LIKE 'COMPLETED%%'),
                    count(r.id) FILTER (WHERE r.status = 'CANCELED'),
                    (SELECT CASE WHEN p.disabled THEN 'DISABLED' ELSE 'ACTIVE' END FROM pilot_principal p
                       WHERE p.rider_id = x.id)
                FROM rider x LEFT JOIN ride r ON r.rider_id = x.id {clause}
                GROUP BY x.id ORDER BY x.id LIMIT %s""", (*params, limit + 1))
            rows = cur.fetchall()
            items = [{"rider_id": str(x[0]), "rides": x[1], "open_rides": x[2], "canceled_rides": x[3],
                      "account": x[4] or "NONE"} for x in rows[:limit]]
            return {"as_of": iso(now), "items": items, "next": str(rows[limit - 1][0]) if len(rows) > limit else None}
