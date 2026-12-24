# SPDX-License-Identifier: AGPL-3.0-only
"""Internal command boundary for the protected, synthetic PostgreSQL core preview.

Not an HTTP server, startup/profile selector, public login, or payment adapter.
The transport must independently enforce protected-mode, Host/Origin, CSRF,
request size and session transport before invoking this module. No SQLite path.
"""
from datetime import datetime, timedelta
from types import MappingProxyType
from uuid import NAMESPACE_URL, uuid5
import re

from .h3_candidates import Observation
from .local_routing import POINTS
from .postgres_dispatch_presence import MAX_INVITATIONS, PostgresDispatchPresence
from .postgres_pilot_accounts import _digest, _principal
from .postgres_reservations import PostgresReservations, ReservationError, bounded, identifier, instant
from .postgres_trip_completion import PostgresTripCompletion, TestCaptureEvidence, TestCaptureEvidenceStore
from .postgres_trip_start import TestAuthorizationEvidence, TestPaymentEvidenceStore
from .redis_geo_presence import MAX_VERSION


def _id(value):
    if type(value) is not str or len(value) != 36:
        raise ReservationError("INVALID_ID")
    return identifier(value)


def _when(value):
    if type(value) is not str or not 1 <= len(value) <= 48:
        raise ReservationError("INVALID_TIME")
    try:
        return instant(datetime.fromisoformat(value))
    except (ValueError, OverflowError):
        raise ReservationError("INVALID_TIME") from None


def _text(value, low, high):
    if type(value) is not str or not low <= len(value) <= high:
        raise ReservationError("INVALID_FIELDS")
    return value


def _number(low, high):
    return lambda value: bounded(value, low, high)


def _choice(choices):
    def validate(value):
        if type(value) is not str or value not in choices:
            raise ReservationError("INVALID_FIELDS")
        return value
    return validate


def _pin(value):
    if type(value) is not str or not re.fullmatch(r"[0-9]{6}", value):
        raise ReservationError("INVALID_PIN")
    return value


_version = _number(1, 2**63 - 1)
_ride = (("ride_id", _id), ("version", _version))
_mutate = (("key", _id),) + _ride
_catalog = _choice(POINTS)

# All public fields are explicitly enumerated. Neither a caller-supplied actor
# nor a provider/payment evidence flag nor arbitrary coordinates can enter.
_FIELDS = MappingProxyType({
    "login": (("username", lambda v: _text(v, 3, 32)),
              ("password", lambda v: _text(v, 12, 128))),
    "logout": (),
    "request": (("key", _id), ("start", _when), ("end", _when), ("seats", _number(1, 6))),
    "set_pickup": _ride + (("pickup", _catalog), ("mode", _choice(("NEARBY", "SCHEDULED")))),
    "enable": (("consent_seconds", _number(1, 300)), ("online_seconds", _number(1, 60))),
    "publish_catalog": (("location", _catalog), ("epoch", _number(1, MAX_VERSION))),
    "revoke": (),
    "discover": _ride + (("limit", _number(1, MAX_INVITATIONS)),),
    "offer": _mutate + (("fare_cents", _number(1, 1000000)),),
    "reserve": _mutate + (("offer_id", _id),),
    "cancel": _mutate,
    "release": _mutate,
    "assign": _mutate + (("vehicle_id", _id),),
    "arrive": _mutate,
    "release_assignment": _mutate,
    "cancel_assignment": _mutate,
    "assignment": (("ride_id", _id),),
    "issue_pickup_pin": _mutate,
    "start_ride": _mutate + (("pin", _pin),),
    "complete_ride": _mutate,
    "completion_status": (("ride_id", _id),),
    "history": (("limit", _number(1, 100)),),
    "passenger_ride": (("ride_id", _id),),
    "driver_invitations": (),
    "driver_vehicles": (),
})


def parse_preview_command(action, body):
    """Return canonical positional values; reject unknown actions and keys."""
    if type(action) is not str or action not in _FIELDS:
        raise ReservationError("UNKNOWN_ACTION")
    fields = _FIELDS[action]
    if type(body) is not dict or set(body) != {name for name, _ in fields}:
        raise ReservationError("INVALID_FIELDS")
    return tuple(validator(body[name]) for name, validator in fields)


def _json_safe(value):
    if isinstance(value, datetime):
        return instant(value).isoformat()
    if isinstance(value, list):
        return [_json_safe(item) for item in value]
    if isinstance(value, dict):
        return {k: _json_safe(v) for k, v in value.items()}
    return value


class PostgresProtectedPreview:
    """Internal composition; accepts only already-isolated trusted services.

    No migration, bootstrap, connection creation, network listener, or provider
    call is performed here. The existing command engines recheck session,
    ownership, versions, idempotency and durable eligibility.
    """
    def __init__(self, connect, schema, presence, *, pickup_key):
        self._db = PostgresReservations(connect, schema)
        self._rides = PostgresTripCompletion(connect, schema, pickup_key=pickup_key)
        self._dispatch = PostgresDispatchPresence(connect, schema, presence)
        self._authorization = TestPaymentEvidenceStore(connect, schema)
        self._capture = TestCaptureEvidenceStore(connect, schema)
        # Static bound method map, never dispatch by arbitrary caller attribute.
        self._commands = MappingProxyType({
            "request": self._rides.request, "offer": self._rides.offer,
            "reserve": self._reserve, "cancel": self._rides.cancel,
            "release": self._rides.release, "assign": self._rides.assign,
            "arrive": self._rides.arrive, "release_assignment": self._rides.release_assignment,
            "cancel_assignment": self._rides.cancel_assignment, "assignment": self._rides.assignment,
            "issue_pickup_pin": self._rides.issue_pickup_pin, "start_ride": self._rides.start_ride,
            "complete_ride": self._complete, "completion_status": self._rides.completion_status,
            "history": self._rides.history, "set_pickup": self._dispatch.set_pickup,
            "revoke": self._dispatch.revoke, "passenger_ride": self._passenger_ride,
            "driver_invitations": self._driver_invitations, "driver_vehicles": self._driver_vehicles,
            "publish_catalog": self._publish_catalog,
        })

    def execute(self, action, body, *, token=None):
        args = parse_preview_command(action, body)
        if action == "login":
            if token is not None:
                raise ReservationError("INVALID_SESSION_CONTEXT")
            # Internal session token for the future protected transport only.
            return self._rides.login(*args)
        _digest(token)
        if action == "logout":
            self._rides.logout(token)
            return {"logged_out": True, "synthetic": True}
        if action == "enable":
            result = self._dispatch.enable(token, consent_seconds=args[0], online_seconds=args[1])
        elif action == "discover":
            result = self._dispatch.discover(token, args[0], args[1], limit=args[2])
        else:
            result = self._commands[action](token, *args)
        return _json_safe(result)

    def _test_reference(self, kind, reservation):
        # Stable across process restarts and retries, separate from actual
        # provider references. Never accept these values from a browser.
        return str(uuid5(NAMESPACE_URL, f"rideguru:protected-preview:{self._db.schema}:{kind}:{reservation}"))

    def _reserve(self, token, key, ride, version, offer):
        result = self._rides.reserve(token, key, ride, version, offer)
        reservation = result["reservation_id"]
        reference = self._test_reference("authorization", reservation)
        # The canonical reservation command committed already. Read only its
        # immutable held terms, not client fields or a newer reservation.
        with self._db.transaction() as cur:
            cur.execute("""SELECT r.window_end, r.fare_cents, r.status,
                        a.provider_reference, a.fare_cents, a.currency, a.valid_until, a.status
                        FROM reservation r LEFT JOIN test_payment_authorization a
                        ON a.reservation_id=r.id WHERE r.id=%s AND r.ride_id=%s""",
                        (reservation, ride))
            row = cur.fetchone()
        if row is None or row[1] != result["fare_cents"]:
            return {**result, "payment_status": "UNCONFIRMED_TEST"}
        expiry = row[0] + timedelta(hours=1)
        if row[7] is not None:
            # Historical receipt: report the current evidence state instead
            # of reauthorizing an expired, voided or completed reservation.
            if (str(row[3]), row[4], row[5], row[6]) != (reference, row[1], "USD", expiry):
                return {**result, "payment_status": "UNCONFIRMED_TEST"}
            return {**result, "payment_status": row[7]}
        if row[2] != "HELD_TEST":
            return {**result, "payment_status": "UNCONFIRMED_TEST"}
        try:
            pay = self._authorization.record(ride, TestAuthorizationEvidence(
                reservation, reference, row[1], "USD", expiry))
        except ReservationError:
            # The ride remains reserved. No invented authorization; replay
            # the same reservation key to retry the isolated evidence step.
            return {**result, "payment_status": "UNCONFIRMED_TEST"}
        return {**result, "payment_status": pay["status"]}

    def _complete(self, token, key, ride, version):
        result = self._rides.complete_ride(token, key, ride, version)
        if result["payment_status"] != "CAPTURE_REQUIRED":
            return result  # Never turn an expired authorization into capture.
        reservation = result["reservation_id"]
        # The committed completion timestamp is a stable *simulated* capture
        # instant. The canonical store validates the authorization/amount,
        # completion time and exact replay, and writes the balanced journal.
        try:
            captured = self._capture.record(ride, TestCaptureEvidence(
                reservation, self._test_reference("authorization", reservation),
                self._test_reference("capture", reservation), result["fare_cents"],
                result["currency"], _when(result["completed_at"])))
        except ReservationError:
            # Completion is durable independently of payment. Retry the same
            # completion key; completion_status reads the actual SQL status.
            return {**result, "payment_status": "UNCONFIRMED_TEST"}
        return {**result, "payment_status": captured["payment_status"]}

    def _publish_catalog(self, token, location, epoch):
        # Only server catalog coordinates and a server-derived driver/lease.
        # Rechecked by publish() in a fresh transaction before touching Redis.
        with self._db.transaction() as cur:
            _, role, driver = _principal(cur, _digest(token))
            if role != "driver":
                raise ReservationError("FORBIDDEN")
            cur.execute("""SELECT clock_timestamp(), LEAST(consent_until, online_until)
                        FROM driver_discovery WHERE driver_id=%s AND epoch=%s
                        AND consent_until>clock_timestamp() AND online_until>clock_timestamp()""",
                        (driver, epoch))
            row = cur.fetchone()
        if row is None:
            return {"cache_status": "NOT_AUTHORIZED", "synthetic": True}
        now, until = row
        lat, lon = POINTS[location]
        observation = Observation(driver, self._db.schema, lat, lon,
                                  now - timedelta(milliseconds=250), until, True)
        return {"cache_status": self._dispatch.publish(token, observation, epoch=epoch),
                "synthetic": True}

    def _passenger_ride(self, token, ride):
        with self._db.transaction() as cur:
            _, role, actor = _principal(cur, _digest(token))
            if role != "passenger":
                raise ReservationError("FORBIDDEN")
            cur.execute("""SELECT r.status,r.version,r.window_start,r.window_end,r.seats,
                            c.pickup_catalog,c.mode FROM ride r
                       LEFT JOIN synthetic_dispatch_context c ON c.ride_id=r.id
                       WHERE r.id=%s AND r.rider_id=%s FOR SHARE OF r""", (ride, actor))
            row = cur.fetchone()
            if row is None:
                raise ReservationError("NOT_FOUND")
            cur.execute("""SELECT id,fare_cents,currency,expires_at FROM offer
                           WHERE ride_id=%s AND ride_version=%s AND expires_at>clock_timestamp()
                           ORDER BY fare_cents,id LIMIT 32""", (ride, row[1]))
            offers = [{"offer_id": str(o), "fare_cents": fare, "currency": currency, "expires_at": exp}
                      for o, fare, currency, exp in cur.fetchall()] if row[0]=="REQUESTED" else []
        return {"ride_id": ride, "status": row[0], "version": row[1], "start": row[2],
                "end": row[3], "seats": row[4], "pickup": row[5], "mode": row[6],
                "offers": offers, "synthetic": True}

    def _driver_invitations(self, token):
        with self._db.transaction() as cur:
            _, role, actor = _principal(cur, _digest(token))
            if role != "driver":
                raise ReservationError("FORBIDDEN")
            cur.execute("""SELECT r.id,r.version,r.window_start,r.window_end,r.seats,
                                  i.expires_at,c.pickup_catalog
                           FROM invitation i JOIN ride r ON r.id=i.ride_id
                           JOIN synthetic_dispatch_context c ON c.ride_id=r.id
                           WHERE i.driver_id=%s AND i.ride_version=r.version
                             AND r.status='REQUESTED' AND i.expires_at>clock_timestamp()
                           ORDER BY i.expires_at,r.id LIMIT 32""", (actor,))
            result = [{"ride_id": str(r), "version": v, "start": start, "end": end,
                       "seats": seats, "expires_at": exp, "pickup": pickup}
                      for r,v,start,end,seats,exp,pickup in cur.fetchall()]
        return {"invitations": result, "synthetic": True}

    def _driver_vehicles(self, token):
        with self._db.transaction() as cur:
            _, role, actor = _principal(cur, _digest(token))
            if role != "driver":
                raise ReservationError("FORBIDDEN")
            cur.execute("""SELECT id,seat_capacity FROM synthetic_vehicle
                           WHERE driver_id=%s AND ready AND verified_until>clock_timestamp()
                             AND driver_dispatch_blocked(driver_id,id) IS FALSE
                           ORDER BY id LIMIT 32""", (actor,))
            result = [{"vehicle_id": str(v), "seats": s} for v,s in cur.fetchall()]
        return {"vehicles": result, "synthetic": True}
